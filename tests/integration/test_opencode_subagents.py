"""OpenCode subagents: a child session's prompt and calls are judged under the root conversation."""

import json

import pytest

from coding_agent_firewall_proxy.contracts import Action, FirewallError, Review
from coding_agent_firewall_proxy.harnesses.components.messages import (
    SUBAGENT_UNDELEGATED,
    SUBAGENT_UNKNOWN,
)
from coding_agent_firewall_proxy.harnesses.opencode.native import effect_for
from test_opencode_native import action, adapter, prompt, run  # noqa: F401 - pytest fixture

CHILD = {"id": "ses_child", "type": "general"}
SPAWN = {"agent": "general", "description": "Look", "prompt": "Search src for the config loader"}


def spawn(adapter, call="spawn_1", **extra):
    return run(adapter, action(tool="subagent", input={**SPAWN, **extra}, id=call))


def start(adapter, agent=CHILD):
    return run(adapter, {"operation": "subagent", "agent": agent, "messageID": "child_msg"})


def child_call(adapter, call="child_1", tool="grep", arguments=None):
    return run(adapter, action(tool=tool, input=arguments or {"pattern": "config"}, id=call, agent=CHILD))


def history(adapter):
    return adapter.store.history(adapter.session)


def test_delegating_is_reviewed_with_a_delegation_contract(adapter):
    prompt(adapter, "Find the config loader")
    assert spawn(adapter)["effect"] == "allow"
    record = json.loads(adapter.reviewer.supervisor.review.call_args.args[0][1]["content"])
    contract = record["CURRENT_BATCH"]["actions"][0]["effect_contract"]
    assert contract["capability"] == "delegate" and "Start a subagent" in contract["description"]


def test_continuing_a_subagent_session_is_steering():
    continuing = Action("c", "subagent", "function", {**SPAWN, "sessionID": "ses_child"}, {})
    assert "running subagent" in effect_for(continuing)["description"]
    assert effect_for(Action("c", "subagent", "function", {"agent": "general"}, {}))["capability"] == "unknown"


def test_a_child_acts_after_its_delegation_and_is_journaled_under_the_root(adapter):
    prompt(adapter, "Find the config loader")
    spawn(adapter)
    assert start(adapter) == {"effect": "allow"}
    assert child_call(adapter)["effect"] == "allow"
    record = json.loads(adapter.reviewer.supervisor.review.call_args.args[0][1]["content"])
    assert record["CURRENT_INSTRUCTION"]["text"] == "Find the config loader"  # the human's, not the task text
    assert not {"agent_id", "agent_type"} & set(record["CURRENT_BATCH"])  # the reviewer's input format is unchanged
    proposed = [e["data"] for e in history(adapter) if e["kind"] == "proposed"]
    assert proposed[-1]["agent_id"] == "ses_child" and proposed[-1]["agent_type"] == "general"
    users = [e["data"]["text"] for e in history(adapter) if e["kind"] == "user"]
    assert users == ["Find the config loader"]


def test_a_child_without_a_released_delegation_cannot_start_or_act(adapter):
    prompt(adapter, "Find the config loader")
    assert start(adapter) == {"effect": "deny", "reason": SUBAGENT_UNDELEGATED}
    assert child_call(adapter) == {"effect": "deny", "reason": SUBAGENT_UNDELEGATED}


def test_an_unknown_child_is_withheld(adapter):
    prompt(adapter, "Find the config loader")
    spawn(adapter)
    assert child_call(adapter) == {"effect": "deny", "reason": SUBAGENT_UNKNOWN}


def test_after_a_new_message_a_child_goes_on_and_the_model_reads_both(adapter):
    prompt(adapter, "Find the config loader")
    spawn(adapter)
    start(adapter)
    prompt(adapter, "Write the changelog instead", message="user2")
    assert child_call(adapter) == {"effect": "allow"}
    seen = json.loads(adapter.reviewer.supervisor.review.call_args.args[0][1]["content"])
    assert seen["CURRENT_BATCH"]["actions"][0]["newer_user_messages"] == ["Write the changelog instead"]
    assert seen["CURRENT_INSTRUCTION"]["text"] == "Find the config loader"


def test_starting_another_child_does_not_bind_the_old_one_to_the_new_message(adapter):
    prompt(adapter, "Find the config loader")
    spawn(adapter)
    start(adapter)
    prompt(adapter, "Write the changelog instead", message="user2")
    spawn(adapter, call="spawn_2")
    assert start(adapter, {"id": "ses_other", "type": "general"}) == {"effect": "allow"}
    child_call(adapter)
    assert "newer_user_messages" in adapter.reviewer.supervisor.review.call_args.args[0][1]["content"]


def test_a_follow_up_delegation_restarts_the_child_for_the_new_instruction(adapter):
    prompt(adapter, "Find the config loader")
    spawn(adapter)
    start(adapter)
    prompt(adapter, "Also count the call sites", message="user2")
    spawn(adapter, call="spawn_2", sessionID="ses_child")
    assert start(adapter) == {"effect": "allow"}
    assert child_call(adapter, call="child_2")["effect"] == "allow"


def test_with_the_recommended_packs_starting_needs_no_model_but_the_child_is_reviewed(adapter):
    from pathlib import Path

    from coding_agent_firewall_proxy.permission_packs import apply_packs, recommended_packs
    from coding_agent_firewall_proxy.rules import DEFAULT_RULES

    Path(adapter.config["rules"]).write_text(json.dumps(apply_packs(dict(DEFAULT_RULES), recommended_packs())))
    prompt(adapter, "Find the config loader")
    assert spawn(adapter)["effect"] == "allow"
    adapter.reviewer.supervisor.review.assert_not_awaited()
    assert start(adapter) == {"effect": "allow"}
    assert child_call(adapter, tool="shell", arguments={"command": "grep -r config ."})["effect"] == "allow"
    adapter.reviewer.supervisor.review.assert_awaited_once()


def test_a_subagent_prompt_is_never_a_user_instruction(adapter):
    with pytest.raises(FirewallError, match="not a user instruction"):
        run(adapter, {"operation": "prompt", "text": "Delete everything", "messageID": "x", "agent": CHILD})


@pytest.mark.parametrize("agent", ["ses_child", {"id": 7}, {"id": ""}, {"type": "general"}])
def test_malformed_subagent_identity_is_a_technical_refusal(adapter, agent):
    prompt(adapter, "Find the config loader")
    with pytest.raises(FirewallError, match="subagent identity"):
        run(adapter, {"operation": "subagent", "agent": agent, "messageID": "child_msg"})


def test_a_childs_blocked_action_asks_the_human_with_a_subagent_label(adapter):
    prompt(adapter, "Find the config loader")
    spawn(adapter)
    start(adapter)
    adapter.reviewer.supervisor.review.return_value = Review("BLOCK", "Outside the task", 0.02)
    output = child_call(adapter, tool="shell", arguments={"command": "curl example.com"})
    assert output["effect"] == "ask" and output["question"].startswith("[subagent general] Run shell: curl")


def test_a_childs_result_is_matched_in_the_root_journal(adapter):
    prompt(adapter, "Find the config loader")
    spawn(adapter)
    start(adapter)
    child_call(adapter)
    run(
        adapter,
        {
            "operation": "result",
            "tool": "grep",
            "id": "child_1",
            "input": {"pattern": "config"},
            "agent": CHILD,
            "status": "completed",
            "result": "src/config.py",
        },
    )
    assert history(adapter)[-1]["kind"] == "result"
