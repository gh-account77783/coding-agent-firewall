"""The user's answer "every time in this session": one exact action that then runs without a question.

It is as narrow as the question was: the same tool with the same input, in the same folder, under the same rules and
policy, until this agent is closed. It takes the place of the model's check only. A rule that blocks the action or
always asks about it is stronger, and so are the checks on who proposes it.

Callers hold a journal transaction. The record is for the audit; the reviewer's input format is unchanged.
"""

from __future__ import annotations

from ...contracts import Action, digest
from ...tool_effects import action_command, action_write_paths, is_delegation, is_patch

KIND = "session_rule"
# The agent words these anew for the same command, and they do not change what it does.
WORDING = ("description", "timeout")


def key(action, folder):
    arguments = action.arguments
    if action_command(action) is not None:
        arguments = {name: value for name, value in arguments.items() if name not in WORDING}
    return digest({"tool": action.name, "kind": action.kind, "arguments": arguments, "folder": folder})


def offered(action, outcome, launch) -> bool:
    """Whether the question may offer it. A file change or a task for a subagent is never the same one again, and an
    always-ask rule means what it says."""
    return (
        bool(launch)
        and outcome == "REVIEW"
        and not is_patch(action.name)
        and not is_delegation(action.name)
        and action_write_paths(action) is None
    )


def remember(store, session, pending, action, folder, launch):
    record = {"batch": pending["id"], "key": key(action, folder), "policy": pending["policy"], "launch": launch}
    store.event(session, KIND, record)


def approved_before(store, session, action, folder) -> bool:
    """Whether the user has said yes to exactly this action in this conversation."""
    wanted, proposed = key(action, folder), {}
    for event in store.history(session):
        if event["kind"] == "proposed" and len(event["data"]["actions"]) == 1:
            proposed[event["data"]["id"]] = event["data"]["actions"][0]
        elif event["kind"] == "human_answer" and event["data"].get("answer") == "Y":
            one = proposed.get(event["data"].get("batch"))
            if one is not None and key(Action(**one), folder) == wanted:
                return True
    return False


def allows(store, session, action, folder, policy_version, launch) -> bool:
    if not launch:
        return False
    wanted = {"key": key(action, folder), "policy": policy_version, "launch": launch}
    return any(
        event["kind"] == KIND and all(event["data"].get(name) == value for name, value in wanted.items())
        for event in store.history(session)
    )
