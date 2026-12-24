"""Read-only operator views and the command-hook entry point for native hooks."""

from __future__ import annotations

import argparse
from pathlib import Path
import sqlite3
import sys
import time

from .approval_text import full_action, headline, printable, verdict_lines
from .hook_sessions import described, list_sessions, with_work
from .native_hooks import follow, load_config, run_callback
from ...contracts import FirewallError, dumps
from ...state import Store


def pending(config):
    saved = Store.inspect_pending(Path(config["directory"]) / "sessions.sqlite3", config["session"])
    return saved if saved and time.time() < saved["deadline"] else None


def readable(saved, client):
    """The waiting action in full, as text a person can read; control characters are escaped."""
    # The original wire envelope repeats the same arguments.
    actions = [{key: value for key, value in action.items() if key != "original"} for action in saved["actions"]]
    folder = printable(Path(saved["workspace"]).name) if saved.get("workspace") else "Waiting for your answer"
    body = [
        folder,
        headline(saved, actions)[0],
        *verdict_lines(saved, 4000),
        "",
        "Everything this action contains:",
        *full_action(actions),
        "",
        f"Project folder: {printable(str(saved.get('workspace') or 'unknown'))}",
        *([] if client is None else [f"Answer in the {client} terminal. This view cannot approve anything."]),
    ]
    return "\n".join(["", *body, ""])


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
                "agent_id",
                "method",
                "path",
                "status",
                "status_code",
                "error",
            )
            if event["kind"] == "hook_activity"
            else ("batch", "call_id", "recommendation", "pass_score", "source", "answer", "agent_id", "agent_type")
        )
        row.update({key: data[key] for key in fields if key in data})
        if event["kind"] == "proposed":
            row.update(batch=data["id"], tools=[a["name"] for a in data["actions"]])
        activity.append(row)
    return snapshot, activity


def status_command(args, *, default_root, harness="codex-hooks"):
    if not args.json:

        def targets():
            if args.config:
                config = follow(load_config(args.config))
                found = [(config["directory"], config["session"], config["workspace"])]
            else:
                root = Path(args.state_dir).expanduser().resolve() if args.state_dir else default_root
                found = [
                    (Path(row["config"]).parent, row["session"], row["workspace"])
                    for row in list_sessions(root, resumable_only=False, harness=harness)
                    if not args.firewall_session or row["session"] == args.firewall_session
                ]
            return [(Path(directory) / "sessions.sqlite3", name, folder) for directory, name, folder in found]

        from .live_view import follow  # The terminal library is slow to load, and hooks never draw anything.

        return follow(targets, watch=args.watch)
    seen, summaries = {}, {}
    while True:
        if args.config:
            targets = [follow(load_config(args.config))]
        else:
            root = Path(args.state_dir).expanduser().resolve() if args.state_dir else default_root
            targets = [
                {"directory": str(Path(row["config"]).parent), "session": row["session"]}
                for row in list_sessions(root, resumable_only=False, harness=harness)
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


def main(argv, *, prog, client, events, default_root, harness):
    parser = argparse.ArgumentParser(
        prog=prog,
        description=f"See what the firewall decided. Approvals are answered in the {client} terminal.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list", help="list recorded sessions and where they are stored")
    listing.add_argument("--state-dir", help="folder of the session records, if you chose another")
    listing.add_argument("--json", action="store_true", help="one JSON object per session")
    status = commands.add_parser("status", help="show every decision, one line each")
    status.add_argument("--config", help="one exact operator config, instead of discovering the state root")
    status.add_argument("--state-dir", help="folder of the session records, if you chose another")
    status.add_argument("--firewall-session", help="optional exact session filter")
    status.add_argument("--watch", action="store_true", help="keep showing new decisions until Ctrl+C")
    status.add_argument("--json", action="store_true", help="raw events without commands or prompts, for bug reports")
    cb = commands.add_parser("callback", help="internal synchronous native hook handler")
    cb.add_argument("--config", help="operator config; default: the one this launch named in its environment")
    cb.add_argument("--event", required=True, choices=events)
    view = commands.add_parser("pending", help="show the complete action that is waiting for your answer")
    view.add_argument("--config", help="one exact operator config; default: every session in the state root")
    view.add_argument("--state-dir", help="folder of the session records, if you chose another")
    view.add_argument("--json", action="store_true", help="the exact saved record, one JSON object per action")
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
            return status_command(args, default_root=default_root, harness=harness)
        if args.command == "list":
            root = Path(args.state_dir).expanduser().resolve() if args.state_dir else default_root
            rows = list_sessions(root, resumable_only=False, harness=harness)
            for row in rows if args.json else with_work(rows):
                if args.json:
                    print(dumps({key: value for key, value in row.items() if key != "last_used"}))
                else:
                    print(
                        f"  {described(row)}\n      {row['native_session'] or 'cannot be resumed'}  {row['workspace']}"
                    )
            if not rows and not args.json:
                print("  No sessions yet.")
            return 0
        if args.config and args.state_dir:
            raise FirewallError("Use --config or --state-dir, not both.")
        last = None
        while True:
            if args.config:
                configs = [follow(load_config(args.config))]
            else:
                root = Path(args.state_dir).expanduser().resolve() if args.state_dir else default_root
                configs = [
                    {"directory": str(Path(row["config"]).parent), "session": row["session"]}
                    for row in list_sessions(root, resumable_only=False, harness=harness)
                ]
            found = []
            try:
                for config in configs:
                    try:
                        current = pending(config)
                    except (OSError, sqlite3.Error, FirewallError):
                        if args.config:
                            raise
                        continue  # Another session's journal is busy or incomplete.
                    if current:
                        found.append(current)
            except FirewallError:
                # A bounded review transaction can temporarily own the journal.
                if not args.watch:
                    raise
                time.sleep(0.5)
                continue
            # Both forms escape terminal control characters.
            output = (
                "\n".join(dumps(item) if args.json else readable(item, client) for item in found)
                or "Nothing is waiting for your answer."
            )
            if output != last:
                print(output, flush=True)
                last = output
            if not args.watch:
                return 0
            time.sleep(0.5)
    except KeyboardInterrupt:
        return 130
    except (FirewallError, OSError, sqlite3.Error) as exc:
        print("Firewall: " + (str(exc) if isinstance(exc, FirewallError) else type(exc).__name__), file=sys.stderr)
        return 1
