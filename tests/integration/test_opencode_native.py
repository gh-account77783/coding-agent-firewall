"""Native OpenCode policy/lifecycle boundaries, independent of provider transport."""

import asyncio
import json
import time
from unittest.mock import AsyncMock

import pytest

from coding_agent_firewall_proxy.contracts import FirewallError, Review
from coding_agent_firewall_proxy.harnesses.opencode.native import NativeAdapter, action_for, effect_for
from coding_agent_firewall_proxy.harnesses.opencode.launcher import validate_args
from coding_agent_firewall_proxy.rules import DEFAULT_RULES


@pytest.fixture
def adapter(tmp_path):
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps(DEFAULT_RULES))
    config = {
        "directory": str(tmp_path),
        "workspace": str(tmp_path),
        "rules": str(rules),
        "review_timeout": 0.05,
        "approval_timeout": 90,
    }
    supervisor = type(
        "Supervisor", (), {"deployment": {}, "review": AsyncMock(return_value=Review("PASS", "fixture", 0.99))}
    )()
    instance = NativeAdapter(config, "ses_fixture", supervisor)
    yield instance
    instance.close()


def run(adapter, event):
    return asyncio.run(adapter.process(event))


def prompt(adapter, text="Read fixture.txt", message="user1"):
    return run(adapter, {"operation": "prompt", "text": text, "messageID": message})


def action(**extra):
    return {"operation": "review", "tool": "read", "input": {"path": "fixture.txt"}, "id": "call_1", **extra}


def set_rules(adapter, **extra):
    from pathlib import Path

    Path(adapter.config["rules"]).write_text(json.dumps({**DEFAULT_RULES, **extra}))


@pytest.mark.parametrize("bucket,effect", [("allow", "allow"), ("deny", "deny")])
def test_deterministic_rules_skip_model(adapter, bucket, effect):
    prompt(adapter)
    set_rules(adapter, **{bucket: [{"tool": "read", "kind": "function"}]})
    assert run(adapter, action())["effect"] == effect
    adapter.reviewer.supervisor.review.assert_not_awaited()


@pytest.mark.parametrize("score,effect", [(0.92, "ask"), (0.921, "allow"), (0.2, "ask")])
def test_strict_confidence_gate(adapter, score, effect):
    prompt(adapter)
    adapter.reviewer.supervisor.review.return_value = Review("PASS", "fixture", score)
    assert run(adapter, action())["effect"] == effect
    messages = adapter.reviewer.supervisor.review.call_args.args[0]
    record = json.loads(messages[1]["content"])
    assert record["CURRENT_BATCH"]["actions"][0]["arguments"] == {"path": "fixture.txt"}
    assert not any(e["kind"] == "action" for e in record["SESSION"])


@pytest.mark.parametrize("reply,effect", [("once", "allow"), ("always", "deny"), ("reject", "deny")])
def test_native_human_answer_once(adapter, reply, effect):
    prompt(adapter)
    adapter.reviewer.supervisor.review.return_value = Review("BLOCK", "fixture")
    event = action()
    pending = run(adapter, event)
    assert pending["effect"] == "ask"
    answer = {"operation": "answer", "batch": pending["batch"], "action": event, "reply": reply}
    assert run(adapter, answer)["effect"] == effect
    assert adapter.store.pending(adapter.session) is None
    with pytest.raises(FirewallError):
        run(adapter, answer)
    # Native Always is not a firewall form answer. Rules never change.
    assert adapter.policy().rules == DEFAULT_RULES


@pytest.mark.parametrize(
    "cause,phrase",
    [
        ("dismissed", "dismissed"),
        ("expired", "expired"),
        ("unavailable", "failed or disconnected"),
        ("invalid", "invalid answer"),
        ("unexpected", "failed or disconnected"),
    ],
)
def test_cancel_preserves_cause_without_fabricating_human_denial(adapter, cause, phrase):
    prompt(adapter)
    adapter.reviewer.supervisor.review.return_value = Review("BLOCK", "Fixture", 0.01)
    pending = run(adapter, action())
    assert "Raw normalized PASS score: 0.010000" in pending["review_summary"]
    result = run(adapter, {"operation": "cancel", "batch": pending["batch"], "cause": cause})
    assert result["effect"] == "deny" and phrase in result["reason"]
    assert adapter.store.pending(adapter.session) is None
    history = adapter.store.history(adapter.session)
    assert phrase in history[-1]["data"]["reason"]
    assert not any(e["kind"] in {"human_answer", "release_attempted"} for e in history)


@pytest.mark.parametrize("change", ["action", "policy", "submission", "expired"])
def test_stale_approval_never_releases(adapter, change):
    prompt(adapter)
    adapter.reviewer.supervisor.review.return_value = Review("BLOCK", "fixture")
    event = action()
    pending = run(adapter, event)
    if change == "action":
        event = action(input={"path": "secret.txt"})
    elif change == "policy":
        set_rules(adapter, deny=[{"tool": "read", "kind": "function"}])
    elif change == "submission":
        prompt(adapter, "Cancel", "user2")
    else:
        saved = adapter.store.pending(adapter.session)
        adapter.store.set_pending(adapter.session, {**saved, "deadline": time.time() - 1})
    with pytest.raises(FirewallError):
        run(adapter, {"operation": "answer", "batch": pending["batch"], "action": event, "reply": "once"})
    assert not any(e["kind"] == "release_attempted" for e in adapter.store.history(adapter.session))
    assert adapter.store.pending(adapter.session) is None


def test_replay_result_and_prompt_identity(adapter):
    prompt(adapter)
    assert run(adapter, action())["effect"] == "allow"
    with pytest.raises(FirewallError, match="replay"):
        run(adapter, action())
    run(adapter, {**action(), "operation": "result", "status": "completed", "result": "hello"})
    assert adapter.store.history(adapter.session)[-1]["kind"] == "result"
    prompt(adapter)  # Identical native delivery is idempotent.
    with pytest.raises(FirewallError, match="reused"):
        prompt(adapter, "different")


def test_unknown_effects_and_delegation(adapter):
    prompt(adapter)
    assert run(adapter, action(tool="mcp.some_server.read"))["effect"] == "ask"
    adapter.reviewer.supervisor.review.assert_not_awaited()
    # Unguarded agent work stays denied; the subagent tool is covered (see test_opencode_subagents).
    for tool in ("schedule", "schedule_create", "schedule_resume", "opencode", "task"):
        assert run(adapter, action(tool=tool))["effect"] == "deny"


def test_no_instruction_isolation_and_restart(adapter):
    with pytest.raises(FirewallError, match="No user instruction"):
        run(adapter, action())
    prompt(adapter)
    other = NativeAdapter(adapter.config, "ses_other", adapter.reviewer.supervisor)
    try:
        assert other.latest() is None
        assert other.directory != adapter.directory
    finally:
        other.close()
    resumed = NativeAdapter(adapter.config, "ses_fixture", adapter.reviewer.supervisor)
    try:
        assert resumed.latest()["data"]["text"] == "Read fixture.txt"
    finally:
        resumed.close()


@pytest.mark.parametrize(
    "event,capability",
    [
        (action(), "read"),
        (action(tool="write", input={"path": "a", "content": "b"}), "write"),
        (action(tool="patch", input={"patchText": "x"}), "edit"),
        (action(tool="edit", input={"path": "a", "oldString": "b", "newString": "c"}), "edit"),
        (action(tool="edit", input={"path": "a"}), "unknown"),
        (action(tool="shell", input={"command": "git status"}), "execute"),
        (action(tool="custom.read"), "unknown"),
    ],
)
def test_v2_effect_shapes_preserve_identity(event, capability):
    original = action_for(event)
    assert effect_for(original)["capability"] == capability
    assert original.name == event["tool"] and original.arguments == event["input"]


@pytest.mark.parametrize(
    "args", [["run", "--auto"], ["--auto=true"], ["--server", "url"], ["serve"], ["run", "--fork"]]
)
def test_guarded_launcher_rejects_conflicting_native_surfaces(args):
    with pytest.raises(FirewallError):
        validate_args(args)
