"""Bounded JSON stdio bridge for the official OpenCode server plugin."""

import argparse
import asyncio
import logging
from pathlib import Path
import sys

import httpx

from ...contracts import FirewallError, MAX_BODY, dumps, loads
from ...rules import read_small
from ...reviewers.factory import create_reviewer
from ...reviewers.http import DIRECT, safe_route
from .native import NativeAdapter


async def callback(config, data):
    if not isinstance(data, dict) or data.get("workspace") != config["workspace"]:
        raise FirewallError("Native OpenCode workspace mismatch.")
    async with httpx.AsyncClient(mounts=DIRECT) as client:
        supervisor = create_reviewer(client, config)
        adapter = NativeAdapter(config, data.get("sessionID"), supervisor)

        async def response_seen(response):
            # Local reviewer HTTP status only: never provider auth/URLs/bodies.
            logging.info(
                "supervisor_http method=%s path=%s status=%s",
                response.request.method,
                safe_route(response.request.url.path),
                response.status_code,
            )

        client.event_hooks["response"] = [response_seen]
        try:
            result = await adapter.process(data)
            logging.info(
                "native_event operation=%s session=%s effect=%s",
                data.get("operation"),
                adapter.session,
                result["effect"],
            )
            return result
        finally:
            adapter.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    args = parser.parse_args()
    try:
        config = loads(read_small(Path(args.config), label="OpenCode operator configuration"))
        logging.basicConfig(
            filename=str(Path(config["directory"]) / "backend.log"),
            level=logging.INFO,
            format="%(asctime)s %(levelname)s %(message)s",
        )
        raw = sys.stdin.buffer.read(MAX_BODY + 1)
        if len(raw) > MAX_BODY:
            raise FirewallError("Native event exceeds the 16 MiB limit.")
        print(dumps(asyncio.run(callback(config, loads(raw)))))
    except Exception as exc:
        logging.warning("native_technical_refusal type=%s", type(exc).__name__)
        print(
            dumps(
                {
                    "effect": "deny",
                    "reason": "Firewall technical refusal: "
                    + (str(exc) if isinstance(exc, FirewallError) else type(exc).__name__),
                }
            )
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
