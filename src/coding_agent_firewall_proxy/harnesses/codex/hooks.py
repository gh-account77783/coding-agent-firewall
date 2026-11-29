"""Native lifecycle callbacks and read-only activity; hook failures can fail open."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
from pathlib import Path
import shlex
import sqlite3
import sys
import time

import httpx

from .hook_adapter import APPROVAL_LIMIT, CALLBACK_LIMIT, EVENTS, HOOK_TIMEOUT, HookAdapter, decision
from ...contracts import FirewallError, MAX_BODY, dumps, loads
from ...rules import read_small
from ...state import Store
from ...reviewers.factory import create_reviewer
from ...reviewers.http import safe_route


def load_config(path):
    config = loads(read_small(Path(path), label="Hook configuration"))
    if (
        not isinstance(config, dict)
        or config.get("version") != 1
        or any(
            not isinstance(config.get(k), str) or not config[k]
            for k in ("directory", "session", "workspace", "supervisor_url", "supervisor_model")
        )
    ):
        raise FirewallError("Invalid operator hook configuration.")
    for key, maximum in (("approval_timeout", APPROVAL_LIMIT), ("review_timeout", 120)):
        value = config.get(key, maximum)
        if key == "approval_timeout" and value is None:
            continue  # Wait until answered, bounded only by the native hook budget.
        if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= maximum:
            raise FirewallError("Hook deadline is outside the bounded supported range.")
    return config


def toml(value):
    """Small encoder for generated hook overrides; no parsing of owner config."""
    if isinstance(value, dict):
        return "{" + ",".join(json.dumps(k) + "=" + toml(v) for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ",".join(toml(v) for v in value) + "]"
    return json.dumps(value)


def hook_overrides(config_path):
    hooks = {}
    for event in EVENTS:
        if event == "PreToolUse":
            hooks[event] = [
                {
                    "hooks": [
                        {
                            "type": "mcp_tool",
                            "server": "coding_agent_firewall",
                            "tool": "review",
                            "input": {
                                "event": {
                                    "hook_event_name": event,
                                    **{
                                        key: "${" + key + "}"
                                        for key in (
                                            "session_id",
                                            "turn_id",
                                            "cwd",
                                            "tool_name",
                                            "tool_use_id",
                                            "tool_input",
                                        )
                                    },
                                }
                            },
                            "timeout": HOOK_TIMEOUT,
                            "statusMessage": "Firewall: reviewing; answer the native approval form if asked",
                        }
                    ]
                }
            ]
            continue
        parts = [
            sys.executable,
            "-m",
            "coding_agent_firewall_proxy.harnesses.codex.hooks",
            "callback",
            "--config",
            str(Path(config_path).resolve()),
            "--event",
            event,
        ]
        if os.name == "nt":
            # cmd expands percent/exclamation even inside quotes. Do not pretend
            # list2cmdline is arbitrary shell escaping for a hook command string.
            if any(any(c in part for c in '%!"^&|<>\r\n') for part in parts):
                raise FirewallError("Hook command paths contain unsupported Windows shell characters.")
            # Native Windows callbacks use PowerShell. Quote arguments with its
            # literal-string syntax; invoke the absolute interpreter using &.
            command = "& " + " ".join("'" + part.replace("'", "''") + "'" for part in parts)
        else:
            command = shlex.join(parts)
        groups = [
            {
                "hooks": [
                    {
                        "type": "command",
                        "command": command,
                        "timeout": 3 if event == "Interrupt" else 240,
                        "statusMessage": "Firewall: recording native lifecycle",
                    }
                ]
            }
        ]
        hooks[event] = groups
    # Use the complete source shape exercised by the native pilot.
    server = {
        "command": sys.executable,
        "args": [
            "-m",
            "coding_agent_firewall_proxy.harnesses.codex.mcp_approval",
            "--config",
            str(Path(config_path).resolve()),
        ],
        "required": True,
        "startup_timeout_sec": 20,
        "tool_timeout_sec": HOOK_TIMEOUT,
    }
    # Only invocation overrides: native settings files/login/sandbox are not
    # edited. The user's approvals_reviewer is respected: auto-review does not
    # take over our form (non-empty schema, no approval metadata; see
    # mcp_approval.CONFIRMATION_SCHEMA), so firewall confirmations stay human.
    values = [
        "features.hooks=true",
        "hooks=" + toml(hooks),
        "mcp_servers.coding_agent_firewall=" + toml(server),
    ]
    return [part for value in values for part in ("-c", value)]


async def callback(config, expected_event, data, *, confirm=None):
    if not isinstance(data, dict) or data.get("hook_event_name") != expected_event:
        raise FirewallError("Native hook event differs from the configured callback.")
    async with httpx.AsyncClient() as client:
        reviewer = create_reviewer(client, config)
        adapter = HookAdapter(config, reviewer, confirm)

        async def response_seen(response):
            route = safe_route(response.request.url.path)
            adapter.activity(
                "supervisor_http", method=response.request.method, path=route, status_code=response.status_code
            )

        client.event_hooks["response"] = [response_seen]
        try:
            metadata = {key: data[key] for key in ("turn_id", "tool_name", "tool_use_id") if key in data}
            adapter.activity("started", event=expected_event, **metadata)
            # Lifecycle command hooks keep their short native timeouts; only the
            # PreToolUse review (an MCP tool hook) can wait for the user.
            limit = (
                2
                if expected_event in ("Interrupt", "PostModelRequest")
                else CALLBACK_LIMIT
                if expected_event == "PreToolUse"
                else 220
            )
            result = await asyncio.wait_for(adapter.process(data), limit)
            denied = (
                result.get("decision") == "block"
                or result.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"
                or result.get("hookSpecificOutput", {}).get("decision", {}).get("behavior") == "deny"
            )
            adapter.activity("denied" if denied else "completed", event=expected_event, **metadata)
            return result
        except Exception as exc:
            adapter.activity("technical_refusal", event=expected_event, error=type(exc).__name__)
            raise
        finally:
            adapter.close()


def run_callback(args):
    try:
        config = load_config(args.config)
        raw = sys.stdin.buffer.read(MAX_BODY + 1)
        if len(raw) > MAX_BODY:
            raise FirewallError("Native hook input exceeded the body limit.")
        result = asyncio.run(callback(config, args.event, loads(raw)))
    except Exception as exc:
        # A *handled* error is converted to a supported denial. An interpreter
        # crash/kill, missing executable, or native timeout remains fail-open in
        # Codex itself; this callback cannot guarantee otherwise.
        reason = str(exc) if isinstance(exc, FirewallError) else type(exc).__name__
        result = decision(args.event, False, "Firewall technical refusal: " + reason)
    print(dumps(result), flush=True)
    return 0


def pending(config):
    saved = Store.inspect_pending(Path(config["directory"]) / "sessions.sqlite3", config["session"])
    return saved if saved and time.time() < saved["deadline"] else None


def status_snapshot(config, *, event_limit=100):
    state = Store.inspect_session(
        Path(config["directory"]) / "sessions.sqlite3", config["session"], event_limit=event_limit
    )
    saved = state["pending"]
    approval = (
        None
        if not saved
        else {
            "id": saved["id"],
            "recommendation": saved.get("recommendation"),
            "status": "expired" if time.time() >= saved["deadline"] else "awaiting_native_confirmation",
            "tools": [action["name"] for action in saved.get("actions", [])],
        }
    )
    snapshot = {
        "session": config["session"],
        "native_session": (state["binding"] or {}).get("native_session"),
        "approval": approval,
        "config": str(Path(config["directory"]) / "hook-config.json"),
    }
    activity = []
    for event in state["events"]:
        data = event["data"]
        row = {"seq": event["seq"], "created": event["created"], "kind": event["kind"], "session": config["session"]}
        # Keep prompts, arguments, model output/reasons and authentication out of
        # the backend view. Inspect exact private proposals with `pending`.
        fields = (
            (
                "phase",
                "event",
                "tool_name",
                "tool_use_id",
                "turn_id",
                "method",
                "path",
                "status",
                "status_code",
                "error",
            )
            if event["kind"] == "hook_activity"
            else ("batch", "call_id", "recommendation", "pass_score", "source", "answer")
        )
        row.update({key: data[key] for key in fields if key in data})
        if event["kind"] == "proposed":
            row.update(batch=data["id"], tools=[a["name"] for a in data["actions"]])
        activity.append(row)
    return snapshot, activity


def status_command(args):
    from .launcher import default_state_dir
    from .sessions import list_sessions

    seen, summaries = {}, {}
    print(
        "Hook activity, native model-request outcomes and local supervisor HTTP status. Coding-model HTTPS is not intercepted."
    )
    while True:
        if args.config:
            targets = [load_config(args.config)]
        else:
            root = Path(args.state_dir).expanduser().resolve() if args.state_dir else default_state_dir()
            targets = [
                {"directory": str(Path(row["config"]).parent), "session": row["session"]}
                for row in list_sessions(root, resumable_only=False)
                if not args.firewall_session or row["session"] == args.firewall_session
            ]
        if not targets and not args.watch:
            raise FirewallError("No native hook sessions found; use the same --state-dir as the launcher.")
        for config in targets:
            try:
                summary, rows = status_snapshot(config)
            except (FirewallError, OSError, sqlite3.Error):
                continue  # An initializing/writing session can be polled again.
            key = config["session"]
            for row in rows:
                if row["seq"] > seen.get(key, 0):
                    print(dumps(row), flush=True)
            if rows:
                seen[key] = rows[-1]["seq"]
            if summaries.get(key) != summary:
                print(dumps(summary), flush=True)
                summaries[key] = summary
        if not args.watch:
            return 0
        time.sleep(0.5)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="coding-agent-firewall codex hooks",
        description="Native hook activity; approvals appear in the Codex terminal. Hook infrastructure failures can fail open.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser(
        "list", help="find hook session/config paths after the native TUI clears startup output"
    )
    listing.add_argument("--state-dir", help="same operator state root used by the launcher")
    status = commands.add_parser("status", help="watch hook decisions, approvals and local supervisor HTTP status")
    status.add_argument("--config", help="one exact operator config, instead of discovering the state root")
    status.add_argument("--state-dir", help="same state root used by the launcher")
    status.add_argument("--firewall-session", help="optional exact session filter")
    status.add_argument("--watch", action="store_true")
    cb = commands.add_parser("callback", help="internal synchronous native hook handler")
    cb.add_argument("--config", required=True)
    cb.add_argument("--event", required=True, choices=EVENTS)
    view = commands.add_parser("pending", help="read-only view of the exact tool awaiting native confirmation")
    view.add_argument("--config", required=True)
    view.add_argument(
        "--watch", action="store_true", help="watch until interrupted; private tool arguments are displayed"
    )
    args = parser.parse_args(argv)
    if args.command == "callback":
        return run_callback(args)
    try:
        if args.command == "status":
            if args.config and (args.state_dir or args.firewall_session):
                raise FirewallError("Use --config or state-directory/session selection, not both.")
            return status_command(args)
        if args.command == "list":
            from .launcher import default_state_dir
            from .sessions import list_sessions

            root = Path(args.state_dir).expanduser().resolve() if args.state_dir else default_state_dir()
            for row in list_sessions(root, resumable_only=False):
                print(dumps({key: value for key, value in row.items() if key != "last_used"}))
            return 0
        config = load_config(args.config)
        last = None
        while True:
            try:
                current = pending(config)
            except FirewallError:
                # A bounded review transaction can temporarily own the journal.
                if not args.watch:
                    raise
                time.sleep(0.5)
                continue
            output = dumps(current) if current else "No native tool approval is pending."
            if output != last:
                print(output, flush=True)  # JSON escapes terminal control characters.
                last = output
            if not args.watch:
                return 0
            time.sleep(0.5)
    except KeyboardInterrupt:
        return 130
    except (FirewallError, OSError, sqlite3.Error) as exc:
        print("Firewall: " + (str(exc) if isinstance(exc, FirewallError) else type(exc).__name__), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
