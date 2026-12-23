"""Where the session records of every agent are, also those in a folder the user chose with --state-dir."""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
import sqlite3
import sys
import time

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
            if saved and (saved["deadline"] is None or time.time() < saved["deadline"]):
                yield client, {"workspace": workspace, **saved}


def pending_main(argv):
    from .hook_cli import readable

    if argv:
        print("usage: coding-agent-firewall pending\n\nShow everything the open question is about.", file=sys.stderr)
        return 0 if argv[0] in ("-h", "--help") else 2
    found = [readable(saved, client) for client, saved in waiting()]
    print("\n".join(found) or "Nothing is waiting for your answer.")
    return 0
