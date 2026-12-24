"""Read-only catalog and resume selection for existing native-hook journals."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import re
import sqlite3
import sys

from ...contracts import FirewallError, dumps, loads
from ...rules import read_small
from ...state import Store


def native_binding(directory, session, harness="codex-hooks"):
    state = Store.inspect_session(directory / "sessions.sqlite3", session)
    binding = state["binding"]
    if (
        not binding
        or binding.get("harness") != harness
        or not isinstance(binding.get("native_session"), str)
        or not binding["native_session"]
        or len(binding["native_session"]) > 256
    ):
        raise FirewallError("No recorded native hook conversation exists in this journal.")
    return binding["native_session"]


def belongs_to(directory, harness):
    """Whether this agent wrote the record. Claude Code and Codex can share one folder of records."""
    directory = Path(directory)
    try:
        bound = Store.inspect_session(directory / "sessions.sqlite3", directory.name)["binding"]
        if bound:
            return bound.get("harness") == harness
    except (FirewallError, OSError, sqlite3.Error):
        pass  # Not begun, or being written.
    try:
        config = loads(read_small(directory / "hook-config.json", label="Hook configuration"))
        return config.get("harness", "codex") == harness.removesuffix("-hooks")
    except (FirewallError, AttributeError):
        return True  # Nothing says otherwise; the journal itself is checked below.


def list_sessions(root, *, resumable_only=True, harness="codex-hooks"):
    """Exclude retired, incomplete or inconsistent sessions; never repair files."""
    rows = []
    for path in root.glob("*/launch.json"):
        try:
            manifest = loads(read_small(path, label="Launch manifest"))
            if not isinstance(manifest, dict) or manifest.get("integration") != "hooks":
                continue
            if not belongs_to(path.parent, harness):
                continue
            session, workspace = manifest.get("session"), manifest.get("workspace")
            if (
                not isinstance(session, str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", session)
                or session != path.parent.name
                or not isinstance(workspace, str)
                or not Path(workspace).is_absolute()
            ):
                continue
            try:
                native = native_binding(path.parent, session, harness)
                if manifest.get("native_session") not in (None, native):
                    raise FirewallError("Manifest and journal native identities differ.")
            except (FirewallError, OSError, sqlite3.Error):
                if resumable_only:
                    continue
                native = None
            rows.append(
                {
                    "session": session,
                    "native_session": native,
                    "workspace": workspace,
                    "config": str(path.parent / "hook-config.json"),
                    "last_used": path.stat().st_mtime,
                    "resumable": native is not None,
                }
            )
        except (FirewallError, OSError, sqlite3.Error, ValueError):
            continue
    return sorted(rows, key=lambda row: (-row["last_used"], row["session"]))


def with_work(rows):
    """The same rows with the user's first words and the time of the last work, the latest work first. The time a
    window was closed says little: after /clear several conversations were closed at the same moment."""
    found = []
    for row in rows:
        try:
            first, worked = Store.inspect_work(Path(row["config"]).parent / "sessions.sqlite3", row["session"])
        except (FirewallError, OSError, sqlite3.Error, AttributeError):
            first, worked = "", None
        found.append({**row, "first": first, "worked": worked or row["last_used"]})
    return sorted(found, key=lambda row: (-row["worked"], row["session"]))


def described(row):
    """One line for a list: when it was last used for work, the project, and how it began."""
    from .approval_text import clip, printable

    folder = printable(clip(Path(row["workspace"]).name, 24))
    words = printable(clip(row["first"], 60))
    return f"{datetime.fromtimestamp(row['worked']):%Y-%m-%d %H:%M}  {folder:<16}  " + (
        f'"{words}"' if words else "no message yet"
    )


def select_session(rows, native_id=None, firewall_id=None):
    if native_id is not None or firewall_id is not None:
        matches = [
            row
            for row in rows
            if (native_id is None or row["native_session"] == native_id)
            and (firewall_id is None or row["session"] == firewall_id)
        ]
        if len(matches) != 1:
            raise FirewallError(
                "No unique saved native-hook session matches these IDs. Use `hooks list` for this harness; "
                "retired or unguarded sessions cannot be imported."
            )
        return matches[0]
    if not rows:
        raise FirewallError(
            "No resumable native-hook sessions found in this state directory. Start a new firewall conversation."
        )
    if not sys.stdin.isatty():
        raise FirewallError(
            "The session picker needs an interactive terminal. Supply resume NATIVE_SESSION_ID instead."
        )
    rows = with_work(rows)
    rows = [row for row in rows if row["first"]] or rows  # The agents cannot continue an empty conversation.
    print("Your conversations with the firewall, by the time of the last work:", file=sys.stderr)
    for index, row in enumerate(rows, 1):
        print(f"{index:>3}. {described(row)}\n     {dumps(row['native_session'])}", file=sys.stderr)
    while True:
        try:
            choice = input("Select session number (q to cancel): ").strip()
        except EOFError:
            return None
        if choice.lower() == "q":
            return None
        if choice.isascii() and choice.isdecimal() and 1 <= int(choice) <= len(rows):
            return rows[int(choice) - 1]
        print("Enter one of the displayed numbers, or q to cancel.", file=sys.stderr)
