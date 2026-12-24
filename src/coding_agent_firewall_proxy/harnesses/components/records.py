"""Where the session records of every agent are, also those in a folder the user chose with --state-dir."""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
import sqlite3
import sys
import time

from .hook_sessions import belongs_to
from .launching import state_root
from ...contracts import FirewallError, loads
from ...rules import read_small
from ...settings import atomic_write, config_directory
from ...state import Store

CLIENTS = {"claude": "Claude Code", "codex": "Codex", "opencode": "OpenCode"}
CHOSEN = "state-folders.json"
NEWEST = 40  # records looked at; an open question is always in a recent one


def _chosen():
    try:
        found = loads(read_small(config_directory() / CHOSEN, label="list of record folders"))
    except FirewallError:
        return {}
    return found if isinstance(found, dict) else {}


def remember_root(root, harness):
    """So that ``pending`` needs no option. Losing this list only means that the option is needed again."""
    root = str(Path(root).expanduser().resolve())
    if root == str((state_root() / harness).resolve()):
        return
    found = _chosen()
    earlier = [path for path in found.get(harness, []) if isinstance(path, str) and path != root]
    with contextlib.suppress(OSError):
        atomic_write(
            config_directory() / CHOSEN, json.dumps({**found, harness: [root, *earlier][:20]}, indent=2) + "\n"
        )


def _is_open(path, harness):
    """Whether somebody can still answer a question of this record: its agent is running."""
    from .launching import is_open
    from .locking import in_use

    return in_use(path.parents[2]) if harness == "opencode" else is_open(path.parent)


def _workspace(path, harness):
    source = path.parents[2] / "native-config.json" if harness == "opencode" else path.parent / "launch.json"
    data = loads(source.read_bytes())
    return data["workspace"]


def journals(harness):
    """(journal, session name, project folder) of the newest sessions of one agent."""
    pattern = "workspaces/*/sessions/*/sessions.sqlite3" if harness == "opencode" else "*/sessions.sqlite3"
    chosen = [path for path in _chosen().get(harness, []) if isinstance(path, str)]
    found = []
    for root in dict.fromkeys([state_root() / harness, *map(Path, chosen)]):
        for path in root.glob(pattern):
            with contextlib.suppress(OSError):
                found.append((path.stat().st_mtime, path))
    for _, path in sorted(found, key=lambda item: item[0], reverse=True)[:NEWEST]:
        with contextlib.suppress(OSError, FirewallError, KeyError, TypeError):
            if harness != "opencode" and not belongs_to(path.parent, harness + "-hooks"):
                continue
            name = ("oc_" if harness == "opencode" else "") + path.parent.name
            yield path, name, _workspace(path, harness)


def waiting():
    """(agent, saved question) of everything that waits for the user's answer now."""
    for harness, client in CLIENTS.items():
        for path, name, workspace in journals(harness):
            try:
                saved = Store.inspect_pending(path, name)
            except (OSError, sqlite3.Error, FirewallError):
                continue  # Being written; it is not the one that waits.
            if saved and (saved["deadline"] is None or time.time() < saved["deadline"]) and _is_open(path, harness):
                yield client, {"workspace": workspace, **saved}


def last_action():
    """The newest action of any session in full, with what became of it and what the model said."""
    from .approval_text import full_action, printable
    from .live_view import Session

    newest = None
    for harness in CLIENTS:
        for path, name, workspace in journals(harness):
            try:
                events = Store.inspect_session(path, name, event_limit=400)["events"]
            except (OSError, sqlite3.Error, FirewallError):
                continue
            proposed = [event for event in events if event["kind"] == "proposed"]
            if proposed and (newest is None or proposed[-1]["created"] > newest[0]["created"]):
                newest = proposed[-1], events, workspace
    if newest is None:
        return []
    action, events, workspace = newest
    batch, session = action["data"]["id"], Session(workspace)
    own = [event for event in events if event is action or event["data"].get("batch") == batch]
    rows = list(session.rows(own))
    outcome, why = (rows[-1][1], rows[-1][3]) if rows else ("not decided", "")
    outcome = "you were asked, and nobody answered" if outcome == "asks you" else outcome
    review = next((event["data"] for event in own if event["kind"] == "review"), {})
    said = review.get("recommendation") is not None  # Otherwise a rule or the firewall itself gave the reason.
    reason = str(review.get("reason") or "") if said else ""
    clock = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(action["created"]))
    actions = [{key: value for key, value in one.items() if key != "original"} for one in action["data"]["actions"]]
    return [
        "",
        f"The last action was at {clock}: {outcome}" + (f" ({why})" if why else ""),
        *([f"The model wrote: {printable(' '.join(reason.split()))}"] if reason else []),
        "",
        f"Tool: {printable(str(actions[0].get('name', 'tool')))}",
        *full_action(actions),
        "",
        f"Project folder: {printable(str(workspace))}",
        "",
    ]


def pending_main(argv):
    from .hook_cli import readable

    if argv:
        print(
            "usage: coding-agent-firewall pending\n\nShow everything the open question is about. When no question is "
            "open, show the last action in full.",
            file=sys.stderr,
        )
        return 0 if argv[0] in ("-h", "--help") else 2
    found = [readable(saved, client) for client, saved in waiting()]
    print("\n".join(found) or "\n".join(["Nothing is waiting for your answer.", *last_action()]))
    return 0
