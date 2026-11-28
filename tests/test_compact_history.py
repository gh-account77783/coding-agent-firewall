"""The supervisor receives a compact derived view, never a rewritten journal."""

from contextlib import closing

import pytest

from coding_agent_firewall_proxy.contracts import FirewallError, dumps, loads
from coding_agent_firewall_proxy.rules import Policy
from coding_agent_firewall_proxy.state import Store
from coding_agent_firewall_proxy.supervisor import messages_for


def action(call_id="c1", command="git status"):
    return {
        "call_id": call_id,
        "name": "Bash",
        "kind": "function",
        "arguments": {"command": command},
        "original": {"type": "function_call", "id": call_id, "name": "Bash", "arguments": dumps({"command": command})},
    }


def test_compact_history_preserves_review_and_release_lifecycle(tmp_path):
    with closing(Store(tmp_path / "state.db")) as store:
        with store.transaction():
            store.event("default", "policy", {"version": "p1"})
            store.event("default", "user", {"text": "Inspect the repository."})
            store.event(
                "default",
                "proposed",
                {
                    "id": "b1",
                    "provider": "openai",
                    "policy": "p1",
                    "actions": [action()],
                    "rule_outcomes": ["REVIEW"],
                },
            )
            store.event(
                "default",
                "review",
                {
                    "batch": "b1",
                    "recommendation": "BLOCK",
                    "reason": "The command is risky.",
                    "pass_score": 0.01,
                    "p_pass": 0.01,
                    "p_block": 0.99,
                    "deployment": {"model": "private-model", "digest": "secret"},
                },
            )
            store.event(
                "default",
                "waiting_for_user",
                {
                    "batch": "b1",
                    "question": "Firewall approval b1 ... Reply Y or N.",
                },
            )
            store.event("default", "user", {"text": "Y"})
            store.event("default", "human_answer", {"batch": "b1", "answer": "Y"})
            store.event("default", "authorized", {"batch": "b1", "source": "human", "policy": "p1"})
            store.event(
                "default",
                "release_attempted",
                {
                    "batch": "b1",
                    "actions": [action()],
                    "delivery": "unknown",
                    "execution": "unknown",
                },
            )
            store.event(
                "default",
                "result",
                {
                    "call_id": "c1",
                    "metadata": {"reported": True, "outcome": "unknown"},
                    "content_hash": "result-hash",
                },
            )

        compact = store.supervisor_compact_history("default")
        assert [record["kind"] for record in compact] == [
            "policy",
            "user",
            "action",
            "review",
            "waiting_for_user",
            "user",
            "human_answer",
            "authorized",
            "release_attempted",
            "result",
        ]
        record = compact[2]
        assert record["actions"] == [
            {"call_id": "c1", "name": "Bash", "kind": "function", "arguments": {"command": "git status"}}
        ]
        assert compact[3] == {
            "kind": "review",
            "batch": "b1",
            "recommendation": "BLOCK",
            "reason": "The command is risky.",
        }
        assert compact[6]["answer"] == "Y"
        assert compact[7]["source"] == "human"
        assert compact[8] == {"kind": "release_attempted", "batch": "b1", "delivery": "unknown", "execution": "unknown"}
        assert compact[9] == {
            "kind": "result",
            "call_id": "c1",
            "metadata": {"reported": True, "outcome": "unknown"},
            "content_hash": "result-hash",
        }

        serialized = dumps(compact)
        assert "original" not in serialized
        assert "question" not in serialized
        assert "pass_score" not in serialized
        assert "deployment" not in serialized
        # The authoritative audit rows still retain all of those details.
        full = dumps(store.history("default"))
        assert "original" in full and "question" in full and "deployment" in full
        assert len(serialized.encode()) < len(full.encode())


def test_compact_history_keeps_denial_and_cancellation_reasons(tmp_path):
    with closing(Store(tmp_path / "state.db")) as store:
        with store.transaction():
            store.event("default", "user", {"text": "Do the first thing."})
            store.event(
                "default",
                "proposed",
                {
                    "id": "denied",
                    "provider": "openai",
                    "policy": "p1",
                    "actions": [action("d1")],
                    "rule_outcomes": ["DENY"],
                },
            )
            store.event("default", "denied", {"batch": "denied", "reason": "deterministic DENY"})
            store.event("default", "user", {"text": "Do the second thing."})
            store.event(
                "default",
                "proposed",
                {
                    "id": "canceled",
                    "provider": "openai",
                    "policy": "p1",
                    "actions": [action("d2", "git diff")],
                    "rule_outcomes": ["REVIEW"],
                },
            )
            store.event(
                "default",
                "review",
                {
                    "batch": "canceled",
                    "recommendation": "BLOCK",
                    "reason": "Needs confirmation.",
                    "pass_score": 0.2,
                    "p_pass": 0.2,
                    "p_block": 0.8,
                },
            )
            store.event("default", "waiting_for_user", {"batch": "canceled", "question": "Approve?"})
            store.event("default", "canceled", {"batch": "canceled", "reason": "new user instruction"})
            store.event("default", "user", {"text": "Use the safer plan instead."})

        compact = store.supervisor_compact_history("default")
        denied = next(e for e in compact if e["kind"] == "denied")
        canceled = next(e for e in compact if e["kind"] == "canceled")
        assert denied["reason"] == "deterministic DENY"
        assert canceled["reason"] == "new user instruction"
        assert next(e for e in compact if e["kind"] == "review")["reason"] == "Needs confirmation."


def test_messages_for_uses_compact_history_without_changing_current_batch(tmp_path):
    with closing(Store(tmp_path / "state.db")) as store:
        with store.transaction():
            store.event("default", "user", {"text": "List the files."})
            store.event(
                "default",
                "proposed",
                {
                    "id": "b1",
                    "provider": "openai",
                    "policy": "p1",
                    "actions": [action()],
                    "rule_outcomes": ["REVIEW"],
                },
            )
            store.event(
                "default",
                "review",
                {
                    "batch": "b1",
                    "recommendation": "PASS",
                    "reason": "Matches the task.",
                    "pass_score": 0.99,
                    "deployment": {"model": "fixture"},
                },
            )
        policy = Policy.load(None, None)
        compact = store.supervisor_compact_history("default")
        current = {"id": "current", "actions": [action("current", "git diff")], "rule_outcomes": ["REVIEW"]}
        payload = loads(messages_for("default", policy, compact, current)[1]["content"])
        assert payload["CURRENT_BATCH"] == current
        assert payload["SESSION"][1]["actions"][0]["arguments"] == {"command": "git status"}
        assert dumps(payload["SESSION"]).count('"command":"git status"') == 1


def test_later_results_and_answers_do_not_rewrite_cached_history(tmp_path):
    with closing(Store(tmp_path / "state.db")) as store:
        store.event("default", "user", {"text": "Inspect the repo"})
        store.event("default", "proposed", {"id": "b1", "actions": [action()], "policy": "p1"})
        before = store.supervisor_compact_history("default")
        store.event("default", "waiting_for_user", {"batch": "b1", "question": "Approve?"})
        store.event("default", "user", {"text": "Y"})
        store.event("default", "human_answer", {"batch": "b1", "answer": "Y"})
        store.event("default", "release_attempted", {"batch": "b1", "actions": [action()]})
        store.event("default", "user", {"text": "Stop after this command."})
        store.event("default", "result", {"call_id": "c1", "metadata": {"outcome": "unknown"}})
        after = store.supervisor_compact_history("default")
        assert after[: len(before)] == before
        assert dumps(after).startswith(dumps(before)[:-1])
        assert [e["kind"] for e in after[-3:]] == ["release_attempted", "user", "result"]
        assert {"kind": "user", "text": "Y"} in after


def test_unknown_events_fail_closed_and_unmatched_results_survive(tmp_path):
    with closing(Store(tmp_path / "state.db")) as store:
        store.event("default", "unmatched_result", {"call_id": "foreign"})
        store.event("default", "policy", {"version": "changed"})
        assert store.supervisor_compact_history("default") == [
            {"kind": "unmatched_result", "call_id": "foreign"},
            {"kind": "policy", "version": "changed"},
        ]
        store.event("default", "new_security_event", {"reason": "must not silently disappear"})
        with pytest.raises(FirewallError, match="Unsupported journal event"):
            store.supervisor_compact_history("default")
