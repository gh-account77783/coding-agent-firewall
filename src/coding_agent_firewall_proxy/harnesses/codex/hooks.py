"""Explicitly experimental native hook callback and local operator commands."""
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

from .hook_adapter import EVENTS, HookAdapter, answer_pending, decision
from ...contracts import FirewallError, MAX_BODY, dumps, loads
from ...rules import read_small
from ...state import Store
from ...supervisor import OllamaSupervisor


def load_config(path):
    config = loads(read_small(Path(path), label="Hook configuration"))
    if (not isinstance(config, dict) or config.get("version") != 1
            or any(not isinstance(config.get(k), str) or not config[k]
                   for k in ("directory", "session", "workspace", "supervisor_url", "supervisor_model"))):
        raise FirewallError("Invalid operator hook configuration.")
    for key, maximum in (("approval_timeout", 90), ("review_timeout", 120)):
        value = config.get(key, maximum)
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
        parts = [sys.executable, "-m", "coding_agent_firewall_proxy.harnesses.codex.hooks",
                 "callback", "--config", str(Path(config_path).resolve()), "--event", event]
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
        groups = [{"hooks": [{"type": "command", "command": command, "timeout": 240,
                              "statusMessage": "Firewall: review / local operator approval"}]}]
        hooks[event] = groups
    # Use the complete source shape exercised by the native pilot.
    values = ["features.hooks=true", "hooks=" + toml(hooks)]
    return [part for value in values for part in ("-c", value)]


async def callback(config, expected_event, data):
    if not isinstance(data, dict) or data.get("hook_event_name") != expected_event:
        raise FirewallError("Native hook event differs from the configured callback.")
    async with httpx.AsyncClient() as client:
        reviewer = OllamaSupervisor(client, config["supervisor_url"], config["supervisor_model"],
                                    config.get("review_timeout", 120))
        adapter = HookAdapter(config, reviewer)
        try:
            return await adapter.process(data)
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
    return Store.inspect_pending(Path(config["directory"]) / "sessions.sqlite3", config["session"])


def main(argv=None):
    parser = argparse.ArgumentParser(prog="coding-agent-firewall codex hooks",
        description="Experimental native hook operator console; hook infrastructure failures can fail open.")
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list", help="find hook session/config paths after the native TUI clears startup output")
    listing.add_argument("--state-dir", help="same operator state root used by the launcher")
    cb = commands.add_parser("callback", help="internal synchronous native hook handler")
    cb.add_argument("--config", required=True)
    cb.add_argument("--event", required=True, choices=EVENTS)
    view = commands.add_parser("pending", help="display the exact live tool awaiting a local operator decision")
    view.add_argument("--config", required=True)
    view.add_argument("--watch", action="store_true", help="watch until interrupted; private tool arguments are displayed")
    answer = commands.add_parser("answer", help="approve/reject one exact pending native tool")
    answer.add_argument("--config", required=True)
    answer.add_argument("batch_id")
    answer.add_argument("answer", choices=("Y", "N"))
    args = parser.parse_args(argv)
    if args.command == "callback":
        return run_callback(args)
    try:
        if args.command == "list":
            from .launcher import default_state_dir
            root = Path(args.state_dir).expanduser().resolve() if args.state_dir else default_state_dir()
            for path in sorted(root.glob("*/launch.json")):
                manifest = loads(read_small(path, label="Launch manifest"))
                if manifest.get("integration") == "hooks":
                    print(dumps({"session": manifest["session"], "native_session": manifest.get("native_session"),
                                 "config": str(path.parent / "hook-config.json")}))
            return 0
        config = load_config(args.config)
        if args.command == "answer":
            answer_pending(config, args.batch_id, args.answer)
            print("Operator decision recorded for the exact waiting tool; native permissions still apply.")
            return 0
        last = None
        while True:
            try:
                current = pending(config)
            except FirewallError:
                # A bounded review transaction can temporarily own the journal.
                if not args.watch:
                    raise
                time.sleep(.5)
                continue
            output = dumps(current) if current else "No native tool approval is pending."
            if output != last:
                print(output, flush=True)  # JSON escapes terminal control characters.
                last = output
            if not args.watch:
                return 0
            time.sleep(.5)
    except KeyboardInterrupt:
        return 130
    except (FirewallError, OSError, sqlite3.Error) as exc:
        print("Firewall: " + (str(exc) if isinstance(exc, FirewallError) else type(exc).__name__), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
