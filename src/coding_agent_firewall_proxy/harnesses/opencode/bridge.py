"""Bounded JSON bridge for the official OpenCode server plugin.

With ``--serve`` one process answers every event of an OpenCode server, one JSON object per line in each direction, so
the model's vocabulary and the connection to it are prepared once. Without it, one event is read and answered.
"""

import argparse
import contextlib
import logging
from pathlib import Path
import sqlite3
import sys

from ...contracts import FirewallError, MAX_BODY, dumps, loads
from ...rules import read_small
from .native import NativeAdapter


def connect(config):
    """(HTTP client, reviewer). Only an action the rules leave open needs them, and they are slow to load."""
    if config.get("supervisor_provider") == "none":
        from ...reviewers.rules_only import RulesOnly

        return None, RulesOnly()
    import httpx

    from ...reviewers.factory import create_reviewer
    from ...reviewers.http import DIRECT, safe_route

    async def response_seen(response):
        # Local reviewer HTTP status only: never provider auth/URLs/bodies.
        logging.info(
            "supervisor_http method=%s path=%s status=%s",
            response.request.method,
            safe_route(response.request.url.path),
            response.status_code,
        )

    client = httpx.AsyncClient(mounts=DIRECT, limits=httpx.Limits(keepalive_expiry=60))
    client.event_hooks["response"] = [response_seen]
    return client, create_reviewer(client, config)


async def judged(adapter, config, data, proposal):
    client, adapter.supervisor = connect(config)
    try:
        return await adapter.judge(data, proposal)
    finally:
        if client is not None:
            await client.aclose()


def opened(config, data):
    if not isinstance(data, dict) or data.get("workspace") != config["workspace"]:
        raise FirewallError("Native OpenCode workspace mismatch.")
    return NativeAdapter(config, data.get("sessionID"))


def answered(adapter, data, result):
    logging.info(
        "native_event operation=%s session=%s effect=%s", data.get("operation"), adapter.session, result["effect"]
    )
    return result


def callback(config, data):
    adapter = opened(config, data)
    try:
        if data.get("operation") == "review":
            result, proposal = adapter.propose(data)
            if proposal is not None:
                import asyncio

                result = asyncio.run(judged(adapter, config, data, proposal))
        else:
            result = adapter.record(data)
        return answered(adapter, data, result)
    except Exception as exc:
        noted(adapter, data, exc)
        raise
    finally:
        adapter.close()


def noted(adapter, data, exc):
    if data.get("operation") == "review":
        with contextlib.suppress(sqlite3.Error, FirewallError):
            adapter.refused(data, exc)


def refusal(exc):
    logging.warning("native_technical_refusal type=%s", type(exc).__name__)
    reason = str(exc) if isinstance(exc, FirewallError) else type(exc).__name__
    return {"effect": "deny", "reason": "Firewall technical refusal: " + reason}


class Helper:
    """Answers the events of one OpenCode server. Conversations share the reviewer, never a journal or a decision."""

    def __init__(self, config):
        self.config, self.client, self.reviewer = config, None, None

    async def handle(self, data):
        adapter = opened(self.config, data)
        try:
            if data.get("operation") != "review":
                return answered(adapter, data, adapter.record(data))
            result, proposal = adapter.propose(data)
            if proposal is not None:
                if self.reviewer is None:  # What it knows about the model is confirmed again before every review.
                    self.client, self.reviewer = connect(self.config)
                adapter.supervisor = self.reviewer
                result = await adapter.judge(data, proposal)
            return answered(adapter, data, result)
        except Exception as exc:
            noted(adapter, data, exc)
            raise
        finally:
            adapter.close()

    async def reply(self, line, sink):
        """One request line, one response line. A failure refuses this event and leaves the others alone."""
        request = None
        try:
            message = loads(line)
            if not isinstance(message, dict) or type(message.get("request")) is not int:
                raise FirewallError("Native event is malformed.")
            request = message["request"]
            result = await self.handle(message.get("event"))
        except Exception as exc:
            result = refusal(exc)
        sink.write(dumps({"request": request, "result": result}).encode() + b"\n")
        sink.flush()

    async def serve(self, source, sink):
        """Until OpenCode closes the pipe. Events are taken in order; only a review lets later ones pass it."""
        import asyncio

        loop, running = asyncio.get_running_loop(), set()
        try:
            while line := await loop.run_in_executor(None, source.readline, MAX_BODY + 1024):
                if not line.endswith(b"\n"):
                    raise FirewallError("Native event exceeds the 16 MiB limit.")
                task = asyncio.create_task(self.reply(line, sink))
                running.add(task)
                task.add_done_callback(running.discard)
        finally:
            for task in running:
                task.cancel()  # Nobody is left to receive an answer, so nothing may be released any more.
            await asyncio.gather(*running, return_exceptions=True)
            if self.client is not None:
                await self.client.aclose()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--serve", action="store_true")
    args = parser.parse_args()
    try:
        config = loads(read_small(Path(args.config), label="OpenCode operator configuration"))
        logging.basicConfig(
            filename=str(Path(config["directory"]) / "backend.log"),
            level=logging.INFO,
            format="%(asctime)s %(levelname)s %(message)s",
        )
        if args.serve:
            import asyncio

            asyncio.run(Helper(config).serve(sys.stdin.buffer, sys.stdout.buffer))
            return 0
        raw = sys.stdin.buffer.read(MAX_BODY + 1)
        if len(raw) > MAX_BODY:
            raise FirewallError("Native event exceeds the 16 MiB limit.")
        print(dumps(callback(config, loads(raw))))
    except Exception as exc:
        result = refusal(exc)
        if not args.serve:  # The plugin withholds everything it is still waiting for when a serving process ends.
            print(dumps(result))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
