"""Subagent identity and binding to the human instruction it was started for (shared by all harnesses)."""

import pytest

from coding_agent_firewall_proxy.contracts import FirewallError
from coding_agent_firewall_proxy.harnesses.components import subagents
from coding_agent_firewall_proxy.harnesses.components.messages import (
    SUBAGENT_STALE,
    SUBAGENT_UNDELEGATED,
    SUBAGENT_UNKNOWN,
)
from coding_agent_firewall_proxy.state import Store

DELEGATION = frozenset({"Agent", "Task"})


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path / "sessions.sqlite3")
    store.select("s", create=True)
    yield store
    store.close()


def submit(store, text):
    store.event("s", "user", {"text": text})
    return store.history("s")[-1]["seq"]


def propose(store, submission, name="Agent", batch="b1", released=True, arguments=None):
    arguments = arguments or {"prompt": "List files"}
    action = {"call_id": "c-" + batch, "name": name, "kind": "function", "arguments": arguments}
    store.event(
        "s", "proposed", {"id": batch, "actions": [action], "rule_outcomes": ["REVIEW"], "submission": submission}
    )
    if released:
        store.event("s", "authorized", {"batch": batch, "source": "supervisor", "policy": "p"})
        store.event(
            "s", "release_attempted", {"batch": batch, "actions": [action], "delivery": "x", "execution": "unknown"}
        )
    else:
        store.event("s", "denied", {"batch": batch, "reason": "model BLOCK"})


def kinds(store):
    return [e["kind"] for e in store.history("s")]


def test_identity_absent_values_mean_the_main_agent():
    assert subagents.identity(None) is None
    assert subagents.identity("") is None
    assert subagents.identity("agent-7") == "agent-7"


@pytest.mark.parametrize("value", [7, {"id": "x"}, ["x"], "x" * 257])
def test_identity_rejects_malformed_values(value):
    with pytest.raises(FirewallError, match="subagent identity"):
        subagents.identity(value)


def test_start_needs_a_delegation_released_for_the_current_instruction(store):
    first = submit(store, "Look around the repository")
    assert subagents.record_start(store, "s", "a1", "Explore", first, DELEGATION) == SUBAGENT_UNDELEGATED
    assert "subagent_started" not in kinds(store) and kinds(store)[-1] == "subagent_refused"
    # Its calls say why, rather than that the subagent is unknown.
    assert subagents.check_call(store, "s", "a1", first, "claude") == SUBAGENT_UNDELEGATED
    propose(store, first)
    assert subagents.record_start(store, "s", "a1", "Explore", first, DELEGATION) is None
    started = [e["data"] for e in store.history("s") if e["kind"] == "subagent_started"]
    assert started == [{"agent_id": "a1", "agent_type": "Explore", "submission": first}]
    assert subagents.check_call(store, "s", "a1", first, "claude") is None


def test_start_without_identity_is_a_technical_refusal(store):
    first = submit(store, "Look around")
    with pytest.raises(FirewallError, match="identity is missing"):
        subagents.record_start(store, "s", "", None, first, DELEGATION)


def test_a_blocked_or_unreleased_delegation_does_not_start_a_subagent(store):
    first = submit(store, "Look around")
    propose(store, first, released=False)
    assert subagents.record_start(store, "s", "a1", None, first, DELEGATION) == SUBAGENT_UNDELEGATED


def test_a_delegation_released_for_an_older_instruction_does_not_count(store):
    first = submit(store, "Look around")
    propose(store, first)
    second = submit(store, "Now fix the typo")
    assert subagents.record_start(store, "s", "a1", None, second, DELEGATION) == SUBAGENT_UNDELEGATED


def test_only_delegation_tools_count(store):
    first = submit(store, "Look around")
    propose(store, first, name="Bash")
    assert subagents.record_start(store, "s", "a1", None, first, DELEGATION) == SUBAGENT_UNDELEGATED


def test_calls_of_a_started_subagent_are_judged(store):
    first = submit(store, "Look around")
    propose(store, first)
    subagents.record_start(store, "s", "a1", "Explore", first, DELEGATION)
    assert subagents.check_call(store, "s", "a1", first, "claude") is None


def test_an_unknown_subagent_is_withheld(store):
    first = submit(store, "Look around")
    propose(store, first)
    assert subagents.check_call(store, "s", "never-started", first, "claude") == SUBAGENT_UNKNOWN


def test_after_a_new_message_a_subagent_goes_on_for_its_own_task(store):
    first = submit(store, "Look around")
    propose(store, first)
    subagents.record_start(store, "s", "a1", None, first, DELEGATION)
    assert subagents.earlier_task(store, "s", "a1", first, "claude") is None
    second = submit(store, "Something else entirely")
    assert subagents.check_call(store, "s", "a1", second, "claude") is None
    assert subagents.earlier_task(store, "s", "a1", second, "claude") == "Look around"
    assert subagents.check_call(store, "s", "a1", second, "claude", stops=True) == SUBAGENT_STALE
    assert subagents.earlier_task(store, "s", "unknown", second, "claude") is None


def test_instructing_a_running_subagent_under_the_new_instruction_rebinds_it(store):
    first = submit(store, "Look around")
    propose(store, first)
    subagents.record_start(store, "s", "a1", "worker", first, DELEGATION)
    second = submit(store, "Continue with the tests")
    propose(store, second, batch="b2")  # starting another subagent does not
    propose(store, second, name="SendMessage", batch="b3", arguments={"to": "a2", "message": "go"})
    assert subagents.earlier_task(store, "s", "a1", second, "claude") == "Look around"
    propose(store, second, name="SendMessage", batch="b4", arguments={"to": "a1", "message": "go"})
    assert subagents.check_call(store, "s", "a1", second, "claude") is None
    assert subagents.earlier_task(store, "s", "a1", second, "claude") is None
    started = [e["data"] for e in store.history("s") if e["kind"] == "subagent_started"]
    assert started[-1] == {"agent_id": "a1", "agent_type": "worker", "submission": second, "rebound": True}
    # Bound now: the next call needs no further delegation.
    assert subagents.check_call(store, "s", "a1", second, "claude") is None


def test_stop_is_recorded_for_audit(store):
    first = submit(store, "Look around")
    propose(store, first)
    subagents.record_start(store, "s", "a1", None, first, DELEGATION)
    subagents.record_stop(store, "s", "a1")
    assert kinds(store)[-1] == "subagent_stopped"


def test_subagent_records_are_audit_only_for_the_reviewer(store):
    first = submit(store, "Look around")
    subagents.record_start(store, "s", "a0", None, first, DELEGATION)  # refused
    propose(store, first)
    subagents.record_start(store, "s", "a1", None, first, DELEGATION)
    subagents.record_stop(store, "s", "a1")
    assert {"subagent_refused", "subagent_started", "subagent_stopped"} <= set(kinds(store))
    compact = store.supervisor_compact_history("s")
    assert all(item["kind"] not in subagents.KINDS for item in compact)
