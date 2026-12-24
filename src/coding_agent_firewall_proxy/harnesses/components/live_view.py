"""The readable view of decisions: one line per decision, from the journals, for every agent.

Reads the journals only. It shows the same short text of an action as the approval form, on the
user's own terminal; ``--json`` on the hook status command keeps commands and prompts out.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import sqlite3
import sys
import time

from prompt_toolkit import print_formatted_text
from prompt_toolkit.formatted_text import FormattedText

from .approval_text import action_summary, clip, middle, printable
from .messages import SUBAGENT_STALE, SUBAGENT_UNDELEGATED, SUBAGENT_UNKNOWN, UNGUARDED_AGENT_DENIAL
from ...contracts import NO_MODEL_NOTE, RULE_CONFIRMATION_NOTE, FirewallError
from ...state import Store
from ...ui import STYLE

RECENT = 10  # decisions of the newest session shown from before the view was opened
OUTCOMES = {
    "you": "class:muted",
    "allowed": "",  # The agent's own checks, or the command itself, can still fail.
    "asks you": "class:pointed",
    "blocked": "class:warning",
    "refused": "class:warning",
}
# Who allowed an action, unless the model did; then its answer is shown.
SOURCES = {
    "rules": "your rules",
    "human": "you approved it",
    "session": "you allowed it for this session",
    "script": "every tool it calls is checked",
}
# The journal keeps the full explanation the agent received; a line has room for the point of it.
REASONS = {
    "deterministic DENY": "your rules",
    "Deterministic DENY": "your rules",
    SUBAGENT_STALE: "it belongs to an earlier message",
    SUBAGENT_UNDELEGATED: "not started through the firewall",
    SUBAGENT_UNKNOWN: "not started through the firewall",
    UNGUARDED_AGENT_DENIAL: "the firewall cannot follow it",
}


def verdict(review):
    answer = {"PASS": "model: yes", "BLOCK": "model: no"}.get(review.get("recommendation"))
    if answer is not None and review.get("approval_note") == RULE_CONFIRMATION_NOTE:
        return f"your rules, {answer}"
    if answer is None:
        note = review.get("approval_note") or ""
        return (
            "your rules"
            if "rules require" in note or note == RULE_CONFIRMATION_NOTE  # Until 0.3.2 it had other words.
            else "no rule"
            if note == NO_MODEL_NOTE
            else "not checked by the model"
        )
    score = review.get("approval_score")
    return answer + (f", score {score:.2f}" if isinstance(score, (int, float)) else ", no score")


class Session:
    """Turns one journal's events into (time, outcome, action, reason) rows, each event once."""

    def __init__(self, workspace):
        self.workspace, self.last, self.actions, self.reviews = workspace, 0, {}, {}

    def rows(self, events):
        for event in events:
            if event["seq"] <= self.last:
                continue
            self.last = event["seq"]
            found = self.row(event["kind"], event["data"])
            if found:
                yield (event["created"], *found)

    def row(self, kind, data):
        batch = data.get("batch")
        if kind == "user":
            return "you", printable(" ".join(str(data.get("text", "")).split())), ""
        if kind == "proposed":
            who = "[subagent] " if data.get("agent_id") else ""
            names = [action_summary(action, self.workspace, 400)[0] for action in data.get("actions", [])]
            self.actions[data.get("id")] = who + "; ".join(names)
        elif kind == "review":
            self.reviews[batch] = verdict(data)
        elif kind == "denied":
            reason = str(data.get("reason", ""))
            rule = data.get("rule")
            return "blocked", self.action(batch), f"your rule {rule}" if rule else REASONS.get(reason, reason)
        elif kind == "waiting_for_user":
            return "asks you", self.action(batch), self.reviews.get(batch, "")
        elif kind == "authorized":
            source = data.get("source")
            reason = SOURCES.get(source)
            return "allowed", self.action(batch), reason or self.reviews.get(batch, "")
        elif kind == "canceled" and batch in self.actions:
            declined = "declined" in str(data.get("reason")) or "denied" in str(data.get("reason"))
            dismissed = "dismissed" in str(data.get("reason"))
            return (
                "blocked",
                self.action(batch),
                "you said no" if declined or dismissed else str(data.get("reason", "")),
            )
        elif kind == "hook_activity" and data.get("phase") == "technical_refusal" and data.get("event") == "PreToolUse":
            full = data.get("error") == "ContextFull"
            why = str(data.get("reason") or "the firewall could not check it")
            return "refused", str(data.get("tool_name") or "an action"), "this session is full" if full else why
        return None

    def action(self, batch):
        return self.actions.get(batch, "an earlier action")


def show(row):
    created, outcome, action, reason = row
    clock = time.strftime("%H:%M:%S", time.localtime(created))
    space = max(30, shutil.get_terminal_size((100, 24)).columns - 24)
    reason = clip(printable(reason), max(20, space // 2))
    action = middle(action, max(20, space - len(reason) - 3))
    if not sys.stdout.isatty():
        print(f"  {clock}  {outcome:<9} {action}" + (f"   {reason}" if reason else ""), flush=True)
        return
    style = OUTCOMES[outcome]
    parts = [
        ("class:muted", f"  {clock}  "),
        (style, f"{outcome:<9} "),
        ("class:muted" if outcome == "you" else "", action),
    ]
    print_formatted_text(FormattedText([*parts, ("class:muted", f"   {reason}" if reason else "")]), style=STYLE)
    sys.stdout.flush()


def follow(targets, *, watch):
    """``targets()`` lists (journal path, session name, project folder), most recent first."""
    sessions, current, first = {}, None, True
    if watch:
        print("\n  Every decision as it happens. Ctrl+C stops this view, not your agent.\n", flush=True)
    while True:
        known = targets()
        if not known and not watch:
            raise FirewallError("No session was found yet. Start an agent with the firewall first.")
        fresh = []
        for path, name, workspace in known:
            session = sessions.get(path)
            try:
                events = Store.inspect_session(Path(path), name, event_limit=400)["events"]
            except (FirewallError, OSError, sqlite3.Error):
                continue  # Being created or written; read again in a moment.
            session = sessions.setdefault(path, Session(workspace))
            fresh += [(path, row) for row in session.rows(events)]
        if first and watch:
            # Only the newest session's past: the view may be opened where others can see it. New decisions of every
            # session follow as they happen.
            fresh = [item for item in fresh if item[0] == known[0][0]]
        fresh.sort(key=lambda item: item[1][0])
        for path, row in fresh[-RECENT:] if first and watch else fresh:
            if path != current:
                current = path
                print(f"  {Path(sessions[path].workspace).name}", flush=True)
            show(row)
        first = False
        if not watch:
            if not fresh:
                print("  No decisions yet.")
            return 0
        time.sleep(0.5)
