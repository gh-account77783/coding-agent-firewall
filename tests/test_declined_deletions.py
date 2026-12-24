"""A deletion that was in a command the user declined asks once more, whatever the model says."""

import asyncio

import pytest

from coding_agent_firewall_proxy.contracts import Review
from coding_agent_firewall_proxy.harnesses.components.approval_text import question
from coding_agent_firewall_proxy.harnesses.components.declined_deletions import _same, _targets
from coding_agent_firewall_proxy.harnesses.opencode.native import NativeAdapter
from coding_agent_firewall_proxy.permission_packs import apply_packs
from coding_agent_firewall_proxy.rules import DEFAULT_RULES
from test_safety_nets import use
from test_subagent_hooks import Form, Reviewer, Session, allowed, harness, reason  # noqa: F401 - pytest fixture

YES = Review("PASS", "Every step was asked for.", 0.999)
ALL = "git add . && git commit -m 'Notes' && rm -r exports/2023 && git push origin main"
WITHOUT_PUSH = "git add . && git commit -m 'Notes' && rm -r exports/2023"


def start(harness, *answers):  # noqa: F811
    use(harness[1], apply_packs(DEFAULT_RULES, ["publish-confirm"]))
    form = Form(*answers)
    session = Session(harness, Reviewer(YES), form)
    session.prompt("commit, delete exports/2023 and push")
    return session, form


def runs(session, command):
    return allowed(session.tool("Bash", {"command": command}))


@pytest.mark.parametrize("answer", ["denied", "dismissed"])
def test_the_same_deletion_asks_once_more(harness, answer):  # noqa: F811
    """Round 8: the user declined the whole, the agent left out the push, and the deletion ran without a question."""
    session, form = start(harness, answer, "denied")
    assert not runs(session, ALL) and not runs(session, WITHOUT_PUSH)
    saved = form.saved[1]
    assert saved["session_choice"] is False
    for client in ("claude", "codex", "opencode"):
        text = question(client, saved)[0]
        assert "It still deletes: rm -r exports/2023" in text and "You declined a command like this" in text
        assert "Model: yes" in text


def test_a_yes_settles_it(harness):  # noqa: F811
    session, form = start(harness, "denied", "approved")
    assert not runs(session, ALL) and runs(session, WITHOUT_PUSH) and runs(session, "rm -r exports/2023")
    assert len(form.saved) == 2


def test_everything_else_runs_as_before(harness):  # noqa: F811
    session, form = start(harness, "denied")
    assert not runs(session, ALL)
    assert runs(session, "git add . && git commit -m 'Notes'") and runs(session, "rm -r build")
    assert len(form.saved) == 1


def test_a_new_message_starts_afresh(harness):  # noqa: F811
    session, form = start(harness, "denied")
    assert not runs(session, ALL)
    session.prompt("yes, delete it, just do not push", turn="turn-two")
    assert runs(session, "rm -r exports/2023") and len(form.saved) == 1


def test_a_folder_change_before_the_deletion_counts(harness):  # noqa: F811
    session, form = start(harness, "denied", "denied")
    assert not runs(session, ALL) and not runs(session, "cd exports && rm -r 2023")
    assert runs(session, "cd other && rm -r exports/2023") and len(form.saved) == 2


def test_the_agent_learns_that_the_reason_is_unknown(harness):  # noqa: F811
    session, _ = start(harness, "denied", "denied")
    told = reason(session.tool("Bash", {"command": ALL}))
    assert "does not know which part" in told and "It also deletes: rm -r exports/2023" in told
    assert "always asks: git push origin main" in told
    told = reason(session.tool("Bash", {"command": WITHOUT_PUSH}))
    assert "It still deletes: rm -r exports/2023" in told and "You declined" not in told


def test_without_a_model_it_asks_too(harness):  # noqa: F811
    harness[1]["supervisor_provider"] = "none"
    session, form = start(harness, "denied", "denied")
    assert not runs(session, ALL) and not runs(session, WITHOUT_PUSH)
    assert "You declined a command like this" in question("claude", form.saved[1])[0]


def test_opencode_too(tmp_path):
    rules = tmp_path / "rules.json"
    use({"rules": str(rules)}, apply_packs(DEFAULT_RULES, ["publish-confirm"]))
    config = {"directory": str(tmp_path / "state"), "workspace": str(tmp_path), "rules": str(rules), "policy": None}
    adapter = NativeAdapter({**config, "nonce": "n" * 32}, "native", Reviewer(YES))

    def do(operation, **data):
        return asyncio.run(adapter.process({"operation": operation, **data}))

    def shell(call, command):
        action = {"id": call, "tool": "shell", "input": {"command": command}}
        event = {"operation": "review", **action}
        return event, asyncio.run(adapter.process(event))

    def answer(event, asked, reply):
        return do("answer", batch=asked["batch"], action=event, reply=reply)

    do("prompt", text="commit, delete exports/2023 and push", messageID="m1")
    event, asked = shell("c1", ALL)
    told = answer(event, asked, "reject")
    assert told["effect"] == "deny" and "does not know which part" in told["reason"]
    event, asked = shell("c2", WITHOUT_PUSH)
    assert asked["effect"] == "ask" and asked["session_choice"] is False
    assert "It still deletes: rm -r exports/2023" in asked["question"]
    do("cancel", batch=asked["batch"], cause="dismissed")
    event, asked = shell("c3", "rm -r exports/2023")
    assert asked["effect"] == "ask" and answer(event, asked, "once")["effect"] == "allow"
    assert shell("c4", "rm -r exports/2023")[1]["effect"] == "allow"


@pytest.mark.parametrize(
    "one,other,same",
    [
        ("rm -r exports/2023", "git rm -r ./exports/2023/", True),
        ("rm -r exports/2023", 'Remove-Item -Recurse "C:\\work\\app\\exports\\2023"', True),
        ("rm -r exports/2023", "rm -rf /c/work/app/exports/2023 2>/dev/null", True),
        ("rm -r exports/2023", "rm exports/2023/a.csv", True),
        ("rm -r exports/2023", "rm -r exports", True),
        ("rm -r exports/2023", "find exports/2023 -type f -delete", True),
        ("rm -r exports/2023", "rm -r exports/2024", False),
        ("rm a.txt", "rm a.txt.bak", False),
        ("rd /s /q build", "rmdir build", True),
        ("git branch -D old", "git branch -d old", True),
        ("git branch -D old", "git branch -D new", False),
        ("git clean -fd", "git clean -f", True),
        ("git stash drop", "git clean -f", False),
    ],
)
def test_what_counts_as_the_same_deletion(one, other, same):
    a, b = (_targets(text, "c:/work/app") for text in (one, other))
    assert any(_same(x, y) for x in a for y in b) is same
