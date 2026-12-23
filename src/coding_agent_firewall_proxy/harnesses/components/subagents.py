"""Subagent identity and its binding to a human instruction, over the root conversation's journal.

Authority stays with the human's instructions in the main conversation. A subagent's task was written by the
parent model, so it is never recorded as a user instruction. Instead each subagent belongs to the instruction it
was started for: it may act only after a delegation (an ordinary guarded action) was released under that
instruction. Every subagent action is still reviewed like any other.

The user can write something else while a subagent works in the background. It then goes on, but its work belongs to
an older message: the reviewer is told which one, and that a newer message can end that work (``earlier_task``), and
an "always run" rule covers only its reading. Starting it again, or instructing it, under the newer instruction
re-binds it; starting another subagent does not.

Callers hold a journal transaction. These records are audit-only.
"""

from __future__ import annotations

import re

from .messages import SUBAGENT_STALE, SUBAGENT_UNDELEGATED, SUBAGENT_UNKNOWN
from ...contracts import FirewallError
from ...tool_effects import AGENT_STOPPING_TOOLS, contract_for, instructs

STARTED = "subagent_started"
REFUSED = "subagent_refused"
STOPPED = "subagent_stopped"
CONTINUED = "turn_continued"
KINDS = frozenset({STARTED, REFUSED, STOPPED, CONTINUED})
MAX_IDENTITY = 256
# Claude Code delivers agent output to the main agent as prompts in these envelopes: a finished background
# subagent (2.1.337), a subagent's SubagentHandback report (2.1.346) and messages from other sessions. The hook
# receives the bare envelope; the preambles are how Claude Code introduces it to the model, accepted in case a
# version sends them too.
_TAGS = "(?:task-notification|agent-message|cross-session-message|teammate-message)"
_OPENING = re.compile(rf"<{_TAGS}[\s>]")
_CLOSING = re.compile(rf"</{_TAGS}>\Z")
_PREAMBLES = ("[SYSTEM NOTIFICATION - NOT USER INPUT]", "Another Claude session sent a message:")


def is_agent_output(prompt: str) -> bool:
    """A prompt that starts as agent output. Its text is never recorded as the human's instruction."""
    text = prompt.lstrip()
    return _OPENING.match(text) is not None or text.startswith(_PREAMBLES)


def has_text_after_agent_output(prompt: str) -> bool:
    """Claude Code ends these prompts at the closing tag, so anything after it was typed by a person."""
    return _CLOSING.search(prompt.rstrip()) is None


def report_only(action) -> bool:
    """Handing a report back, waiting, listing and to-do updates need no binding: a subagent withheld from
    acting can still tell the main agent, and so the human, what happened. Stopping others' work is an action."""
    return action.name not in AGENT_STOPPING_TOOLS and contract_for(action, {}).get("capability") == "agent_state"


def record_continuation(store, session, turn_id, submission):
    """A new native turn that continues the human's current instruction (not a new instruction)."""
    store.event(session, CONTINUED, {"turn_id": turn_id, "submission": submission})


def continue_early_message(store, session, turn_id, user) -> bool:
    """Claude Code gives a message that is sent while the last turn is still ending the identity of that turn, and
    then does its work under a new one. Exactly that is accepted: the latest message carries an identity an earlier
    message already had, and this turn was never seen before it. One new turn per message."""
    history, old = store.history(session), user["data"].get("turn_id")
    before = [e for e in history if e["seq"] < user["seq"]]
    if (
        not any(e["kind"] in ("user", CONTINUED) and e["data"].get("turn_id") == old for e in before)
        or any(e["data"].get("turn_id") == turn_id for e in before)
        or any(e["kind"] == CONTINUED and e["data"].get("submission") == user["seq"] for e in history)
    ):
        return False
    record_continuation(store, session, turn_id, user["seq"])
    return True


def continues(store, session, turn_id, submission) -> bool:
    return any(
        e["kind"] == CONTINUED and e["data"].get("turn_id") == turn_id and e["data"].get("submission") == submission
        for e in store.history(session)
    )


def identity(value) -> str | None:
    """A native agent identity; absent, None or empty means the main agent."""
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) > MAX_IDENTITY:
        raise FirewallError("Native subagent identity is malformed.")
    return value


def _label(value) -> str | None:
    return value[:MAX_IDENTITY] if isinstance(value, str) and value else None


def _released_under(store, session, submission) -> list:
    """The actions released for this exact human submission."""
    history = store.history(session)
    batches = {
        e["data"].get("id") for e in history if e["kind"] == "proposed" and e["data"].get("submission") == submission
    }
    return [
        action
        for e in history
        if e["kind"] == "release_attempted" and e["data"].get("batch") in batches
        for action in e["data"].get("actions", [])
        if isinstance(action, dict)
    ]


def _latest(store, session, agent_id):
    """The latest start or refused start of this subagent, with its kind."""
    records = [
        e for e in store.history(session) if e["kind"] in (STARTED, REFUSED) and e["data"].get("agent_id") == agent_id
    ]
    return records[-1] if records else None


def _record(store, session, kind, agent_id, agent_type, submission, **extra):
    record = {"agent_id": agent_id, "agent_type": _label(agent_type), "submission": submission, **extra}
    store.event(session, kind, {k: v for k, v in record.items() if v is not None})


def record_start(store, session, agent_id, agent_type, submission, names) -> str | None:
    """Bind a starting subagent to the current instruction; returns a refusal reason, or None when started."""
    agent_id = identity(agent_id)
    if agent_id is None:
        raise FirewallError("Native subagent identity is missing.")
    if submission is None or not any(a.get("name") in names for a in _released_under(store, session, submission)):
        _record(store, session, REFUSED, agent_id, agent_type, submission)
        return SUBAGENT_UNDELEGATED
    _record(store, session, STARTED, agent_id, agent_type, submission)
    return None


def known(store, session) -> frozenset:
    """Subagents this conversation started (for steering tools that must target one of them)."""
    return frozenset(e["data"].get("agent_id") for e in store.history(session) if e["kind"] == STARTED)


def agent_type(store, session, agent_id) -> str | None:
    latest = _latest(store, session, agent_id)
    return latest["data"].get("agent_type") if latest else None


def record_stop(store, session, agent_id):
    """Once per start, and only for subagents this conversation recorded (not the harness's own helpers)."""
    agent_id = identity(agent_id)
    if agent_id is None:
        return
    records = [
        e["kind"]
        for e in store.history(session)
        if e["kind"] in (STARTED, REFUSED, STOPPED) and e["data"].get("agent_id") == agent_id
    ]
    if records and records[-1] != STOPPED:
        store.event(session, STOPPED, {"agent_id": agent_id})


def _rebind(store, session, agent_id, submission, harness) -> bool:
    """Under a newer message the main agent instructed exactly this subagent: from then on it works for that message."""
    latest = _latest(store, session, agent_id)
    if latest is None or latest["kind"] != STARTED or latest["data"].get("submission") == submission:
        return False
    others = known(store, session) - {agent_id}
    if not any(instructs(a, harness, agent_id, others) for a in _released_under(store, session, submission)):
        return False
    _record(store, session, STARTED, agent_id, latest["data"].get("agent_type"), submission, rebound=True)
    return True


def earlier_task(store, session, agent_id, submission, harness) -> str | None:
    """The user's message this subagent was started for, when a newer one has been sent since; else None."""
    _rebind(store, session, agent_id, submission, harness)
    latest = _latest(store, session, agent_id)
    started = latest["data"].get("submission") if latest and latest["kind"] == STARTED else None
    if started is None or started == submission:
        return None
    return next((e["data"].get("text", "") for e in store.history(session) if e["seq"] == started), "")


def only_looks(action) -> bool:
    return contract_for(action, {}).get("capability") in ("read", "search", "agent_state")


def background_note(task) -> str:
    """What the reviewer reads next to an action of a subagent that works for an older message."""
    if len(task) > 4000:
        task = task[:3000] + " [...] " + task[-1000:]
    return (
        f"A subagent that works in the background proposed this. The USER message it was started for: {task!r}. "
        "The user has sent newer messages since; they are in SESSION, and CURRENT_INSTRUCTION is the newest. Another "
        "task in a newer message does not end the background work, so judge this action by the message it was started "
        "for. But recommend BLOCK if any newer message stops, cancels, replaces or limits that work, or forbids this "
        "action, and for anything the message it was started for did not ask for."
    )


def check_call(store, session, agent_id, submission, harness, *, stops=False) -> str | None:
    """May this subagent act? Returns a reason to withhold, or None. ``stops``: it wants to stop other work, which
    it may do for the current instruction only."""
    agent_id = identity(agent_id)
    if agent_id is None:
        raise FirewallError("Native subagent identity is missing.")
    latest = _latest(store, session, agent_id)
    if latest is None:
        return SUBAGENT_UNKNOWN
    if latest["kind"] == STARTED and latest["data"].get("submission") == submission:
        return None
    if latest["kind"] == REFUSED:
        return SUBAGENT_UNDELEGATED
    if _rebind(store, session, agent_id, submission, harness):
        return None
    return SUBAGENT_STALE if stops else None
