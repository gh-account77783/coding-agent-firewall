"""What the firewall did while an agent was open: counts, and the commands the user allowed for the whole session."""

from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from .approval_text import clip, printable
from .session_rules import KIND
from ...contracts import Action
from ...tool_effects import action_command

# Outcome of an action -> how the sentence at the end of a session says it, in this order.
WORDS = (
    ("rules", "{} ran by your rules"),
    ("supervisor", "{} because the model said yes"),
    ("human", "{} after you approved"),
    ("session", "{} more that you had allowed for the session"),
    ("denied", "{} blocked by your rules or the firewall"),
    ("refused", "{} you did not approve"),
    ("unchecked", "{} did not run because the firewall could not check it"),
    ("unfinished", "{} not decided"),
)
BROKEN = (sqlite3.Error, ValueError, KeyError, TypeError, AttributeError, OSError)


def _events(path, since):
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        for kind, text in db.execute("SELECT kind, data FROM events WHERE created >= ? ORDER BY seq", (since,)):
            yield kind, json.loads(text)


def outcomes(path, since):
    """Outcome counts of the actions one journal has recorded since a moment (time.time())."""
    found, calls = {}, {}  # calls: the agent's name for a call -> the latest action recorded for it
    for kind, data in _events(path, since):
        if kind == "proposed":
            found[data["id"]] = "unfinished"
            calls[data["actions"][0]["call_id"]] = data["id"]
        elif kind == "hook_activity":
            # A failure before or after the action was recorded: either way it did not run.
            if data.get("phase") == "technical_refusal" and data.get("event") == "PreToolUse":
                call = calls.get(data.get("tool_use_id"))
                found[call if found.get(call) == "unfinished" else ("refusal", len(found))] = "unchecked"
        elif data.get("batch") not in found:
            continue
        elif kind == "authorized":
            found[data["batch"]] = "rules" if data["source"] == "script" else data["source"]
        elif kind == "denied":
            found[data["batch"]] = "denied"
        elif kind == "canceled":
            found[data["batch"]] = "refused"
    return Counter(found.values())


def summary(paths, since):
    """One sentence for the end of a launch, or None when the agent proposed nothing. It never stops a launcher."""
    total = Counter()
    for path in paths:
        try:
            total += outcomes(path, since)
        except BROKEN:
            continue
    count = sum(total.values())
    if not count:
        return None
    parts = [words.format(total[outcome]) for outcome, words in WORDS if total[outcome]]
    return f"It checked {count} action{'s' if count != 1 else ''}: " + ", ".join(parts) + "."


def session_commands(path, since=0):
    """The shell commands the user allowed for a whole session, newest first."""
    actions, found = {}, []
    try:
        for kind, data in _events(path, since):
            if kind == "proposed":
                actions[data["id"]] = data["actions"][0]
            elif kind == KIND and data["batch"] in actions:
                command = action_command(Action(**actions[data["batch"]]))
                if command is not None and command[1] is None:
                    found.append(command[0])
    except BROKEN:
        return []
    return list(dict.fromkeys(reversed(found)))


def closing_lines(paths, since):
    """What a launcher says about the session that has just ended, line by line."""
    paths = list(paths)
    counts = summary(paths, since)
    commands = [printable(clip(command, 60)) for path in paths for command in session_commands(path, since)]
    if not commands:
        return [counts] if counts else []
    more = f" and {len(commands) - 3} more" if len(commands) > 3 else ""
    return [
        *([counts] if counts else []),
        "",
        f"You allowed for this session only: {'; '.join(commands[:3])}{more}. To run a command without a question in "
        "every session, make it a rule: run coding-agent-firewall configure, choose to change what always runs, then "
        '"Keep a command I allowed in a session".',
        "",
    ]
