import copy

import pytest

from coding_agent_firewall_proxy.upstream_view import approval_view


@pytest.mark.parametrize("provider", ["anthropic", "openai", "responses"])
@pytest.mark.parametrize("answer", ["Y", "N"])
def test_exact_journal_boundary_and_answer_only(provider, answer):
    question = "Firewall approval " + "a" * 32 + ". PRIVATE_SCORE Reply Y/N."
    action = {"call_id": "c1", "name": "Bash", "kind": "function", "arguments": {"command": "git status"}}
    pairs = [
        ("user", {"text": "Run git status"}),
        ("proposed", {"id": "b1", "provider": provider, "actions": [action]}),
        ("waiting_for_user", {"batch": "b1", "question": question}),
        ("user", {"text": answer}),
        ("human_answer", {"batch": "b1", "answer": answer}),
        ("user", {"text": "Keep my constraints unchanged."}),
    ]
    history = [{"seq": i, "kind": k, "data": d} for i, (k, d) in enumerate(pairs)]
    key = "input" if provider == "responses" else "messages"
    data = {
        "model": "test",
        key: [
            {"role": "user", "content": "Run git status"},
            {"role": "assistant", "content": question},
            {"role": "user", "content": answer},
            {"role": "user", "content": "Keep my constraints unchanged."},
        ],
    }
    original = copy.deepcopy(data)
    view = approval_view(provider, data, history)
    assert data == original
    assert view[key][0] == data[key][0] and view[key][-1] == data[key][-1]
    assert question not in str(view) and "PRIVATE_SCORE" not in str(view)
    assert "git status" in view[key][1]["content"]
    assert ("approved" if answer == "Y" else "canceled") in view[key][2]["content"]
    # Same-looking user quotation, altered assistant question and foreign prefix
    # must never acquire authoritative outcome annotations.
    for index, role, text in [
        (1, "user", question),
        (1, "assistant", question + " modified"),
        (0, "user", "different task"),
    ]:
        altered = copy.deepcopy(data)
        altered[key][index] = {"role": role, "content": text}
        assert approval_view(provider, altered, history) == altered
    # Correct wording at the wrong user boundary is not an issued exchange.
    reordered = copy.deepcopy(data)
    reordered[key].insert(0, reordered[key].pop(1))
    assert approval_view(provider, reordered, history) == reordered


def test_policy_invalidation_is_not_described_as_release():
    history = [
        {"seq": i, "kind": k, "data": d}
        for i, (k, d) in enumerate(
            [
                ("user", {"text": "task"}),
                ("proposed", {"id": "b", "provider": "anthropic", "actions": []}),
                ("waiting_for_user", {"batch": "b", "question": "question"}),
                ("user", {"text": "Y"}),
                ("human_answer", {"batch": "b", "answer": "Y"}),
                ("approval_invalidated", {"batch": "b", "reason": "policy changed"}),
            ]
        )
    ]
    data = {
        "messages": [
            {"role": "user", "content": "task"},
            {"role": "assistant", "content": "question"},
            {"role": "user", "content": "Y"},
        ]
    }
    assert "invalidated" in approval_view("anthropic", data, history)["messages"][-1]["content"]


def test_mixed_tool_content_is_never_removed():
    history = [
        {"seq": 1, "kind": "user", "data": {"text": "task"}},
        {"seq": 2, "kind": "proposed", "data": {"id": "b", "provider": "anthropic", "actions": []}},
        {"seq": 3, "kind": "waiting_for_user", "data": {"batch": "b", "question": "question"}},
    ]
    data = {
        "messages": [
            {"role": "user", "content": "task"},
            {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "question"},
                    {"type": "tool_use", "id": "x", "name": "Read", "input": {}},
                ],
            },
        ]
    }
    assert approval_view("anthropic", data, history) == data


@pytest.mark.parametrize("provider", ["anthropic", "openai", "responses"])
def test_new_instruction_cancellation_and_auxiliary_extension(provider):
    history = [
        {"seq": i, "kind": k, "data": d}
        for i, (k, d) in enumerate(
            [
                ("user", {"text": "task"}),
                ("proposed", {"id": "b", "provider": provider, "actions": []}),
                ("waiting_for_user", {"batch": "b", "question": "exact question"}),
                ("user", {"text": "Instead explain the code; do not execute."}),
                ("canceled", {"batch": "b", "reason": "new user instruction"}),
            ]
        )
    ]
    key = "input" if provider == "responses" else "messages"
    data = {
        key: [
            {"role": "user", "content": "task"},
            {"role": "assistant", "content": "exact question"},
            {"role": "user", "content": "Instead explain the code; do not execute."},
            {"role": "user", "content": "auxiliary recap request"},
        ]
    }
    original = copy.deepcopy(data)
    view = approval_view(provider, data, history)
    assert data == original
    assert "canceled" in view[key][2]["content"]
    assert view[key][3:] == data[key][2:]
    assert "exact question" not in str(view)


def test_unrecorded_answer_is_not_promoted_to_approval():
    history = [
        {"seq": i, "kind": k, "data": d}
        for i, (k, d) in enumerate(
            [
                ("user", {"text": "task"}),
                ("proposed", {"id": "b", "provider": "anthropic", "actions": []}),
                ("waiting_for_user", {"batch": "b", "question": "question"}),
                ("user", {"text": "Y"}),
            ]
        )
    ]
    data = {
        "messages": [
            {"role": "user", "content": "task"},
            {"role": "assistant", "content": "question"},
            {"role": "user", "content": "Y"},
        ]
    }
    view = approval_view("anthropic", data, history)
    assert view["messages"][-1] == data["messages"][-1]
    assert "operator approved" not in str(view)
