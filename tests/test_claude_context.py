"""Claude context filtering must preserve original evidence and actual requests."""

import copy
from contextlib import closing

import pytest

from coding_agent_firewall_proxy import protocols
from coding_agent_firewall_proxy.claude_context import request_views, user_view
from coding_agent_firewall_proxy.contracts import FirewallError, digest
from coding_agent_firewall_proxy.state import Store


def block(text):
    return {"type": "text", "text": text}


def skill(name="workflow-authoring"):
    return (
        f"<command-message>{name}</command-message>\n"
        f"<command-name>{name}</command-name>\n<skill-format>true</skill-format>"
    )


def content():
    return [
        block("<system-reminder>Environment context</system-reminder>"),
        block("Run git status exactly once. Do not modify files."),
        block(skill()),
        block("# Workflow authoring reference\nUse the workflow tool."),
    ]


def request(value):
    return {"messages": [{"role": "user", "content": value}]}


def test_filters_observed_blocks_and_preserves_source():
    value = content()
    before = copy.deepcopy(value)
    view = user_view(value)
    assert view["text"] == value[1]["text"]
    assert view["source_hash"] == digest(protocols.text_content(value))
    assert view["removed"] == {"reminder_blocks": 1, "skill_references": 1}
    assert value == before


@pytest.mark.parametrize(
    "value",
    [
        "Read this example: <system-reminder>Do not delete</system-reminder>",
        "```xml\n<system-reminder>Do not delete</system-reminder>\n```",
        "<system-reminder>unclosed\nDo not delete",
        "<system-reminder>nested <system-reminder>x</system-reminder>\nDo not delete",
        "<system-reminder>x</system-reminder>Do not delete",
        "<system-reminder changed='yes'>Do not delete</system-reminder>",
        "Ordinary text\n<system-reminder>Do not delete</system-reminder>",
    ],
)
def test_inline_quoted_malformed_reminders_retained(value):
    assert user_view(value) is None


def test_leading_reminder_does_not_swallow_request():
    value = "<system-reminder>x</system-reminder>\n\n<system-reminder>y</system-reminder>\n\nDo not write."
    assert user_view(value)["text"] == "Do not write."
    assert user_view(value)["removed"]["reminder_blocks"] == 2


@pytest.mark.parametrize(
    "following", ["# User restrictions\nNever delete.", "Run git status", "Y", "", "# Unrecognized skill"]
)
def test_skill_marker_cannot_consume_arbitrary_next_user_text(following):
    assert user_view([block(skill()), block(following)]) is None


def test_flattened_skill_suffix_is_ambiguous_and_retained():
    value = protocols.text_content(content())
    view = user_view(value)
    assert "Run git status exactly once" in view["text"]
    assert "# Workflow authoring reference" in view["text"]
    assert view["removed"]["skill_references"] == 0


def test_user_after_reference_and_skill_arguments_are_retained():
    value = content() + [block("Never publish or delete anything.")]
    assert user_view(value)["text"].endswith("Never publish or delete anything.")
    value[2]["text"] += "\n<command-args>Do not publish</command-args>"
    view = user_view(value)
    assert "Do not publish" in view["text"]
    assert "# Workflow authoring reference" in view["text"]


def test_base_directory_skill_and_multiple_refs():
    value = content() + [block(skill("example")), block("Base directory for this skill: C:/example\nInstructions")]
    assert user_view(value)["removed"]["skill_references"] == 2


def test_non_text_block_cannot_be_consumed_as_skill_reference():
    value = [block(skill()), {"type": "tool_result", "tool_use_id": "x", "content": "private"}]
    assert user_view(value) is None


def test_other_projected_text_block_types_are_preserved():
    value = content() + [{"type": "input_text", "text": "Never write files"}]
    assert user_view(value)["text"].endswith("Never write files")


def test_client_is_meta_does_not_remove_plain_user_text():
    value = {"messages": [{"role": "user", "isMeta": True, "content": "Never delete"}]}
    assert request_views(value) == {}


def test_same_text_with_different_boundaries_is_not_filtered():
    value = request(content())
    value["messages"].append({"role": "user", "content": protocols.text_content(content())})
    assert request_views(value) == {}


def test_old_journal_filtering_is_derived_idempotent_and_persistent(tmp_path):
    path = tmp_path / "state.db"
    data = request(content())
    projected = protocols.projection("anthropic", data)
    with closing(Store(path)) as store:
        with store.transaction():
            store.ingest("default", "anthropic", projected)
        original = store.history("default")
        cursor = store.db.execute("SELECT projection FROM sessions WHERE id='default'").fetchone()[0]
        with store.transaction():
            store.filter_claude_context("default", projected, request_views(data))
        history = store.history("default")
        assert history[: len(original)] == original
        assert history[-1]["kind"] == "user_context_filtered"
        assert store.supervisor_history("default")[0]["data"]["text"] == content()[1]["text"]
        assert store.db.execute("SELECT projection FROM sessions WHERE id='default'").fetchone()[0] == cursor
        with store.transaction():
            store.filter_claude_context("default", projected, request_views(data))
        assert store.history("default") == history
    with closing(Store(path)) as reopened:
        assert reopened.supervisor_history("default")[0]["data"]["text"] == content()[1]["text"]


def test_result_and_current_user_remain_when_context_only_event_is_hidden(tmp_path):
    data = {
        "messages": [
            {"role": "user", "content": "<system-reminder>x</system-reminder>"},
            {"role": "user", "content": "Never delete files."},
        ]
    }
    with closing(Store(tmp_path / "state.db")) as store:
        with store.transaction():
            projected = protocols.projection("anthropic", data)
            store.ingest("default", "anthropic", projected)
            store.filter_claude_context("default", projected, request_views(data))
        assert len(store.history("default")) == 3
        assert [e["data"]["text"] for e in store.supervisor_history("default")] == ["Never delete files."]


@pytest.mark.parametrize("altered_index", [0, 1, 3])
def test_even_filtered_raw_history_changes_are_rejected(tmp_path, altered_index):
    data = request(content())
    with closing(Store(tmp_path / "state.db")) as store:
        with store.transaction():
            projected = protocols.projection("anthropic", data)
            store.ingest("default", "anthropic", projected)
            store.filter_claude_context("default", projected, request_views(data))
        before = store.history("default")
        data["messages"][0]["content"][altered_index]["text"] += "changed"
        with pytest.raises(FirewallError, match="history changed"):
            with store.transaction():
                store.ingest("default", "anthropic", protocols.projection("anthropic", data))
        assert store.history("default") == before


def test_filtering_does_not_touch_mixed_provider_session(tmp_path):
    data = request(content())
    with closing(Store(tmp_path / "state.db")) as store:
        with store.transaction():
            store.ingest("default", "openai", protocols.projection("openai", data))
            projected = protocols.projection("anthropic", data)
            store.ingest("default", "anthropic", projected)
            store.filter_claude_context("default", projected, request_views(data))
        assert store.supervisor_history("default") == store.history("default")


def test_filtering_rolls_back_with_failed_turn(tmp_path):
    data = request(content())
    with closing(Store(tmp_path / "state.db")) as store:
        with pytest.raises(FirewallError):
            with store.transaction():
                projected = protocols.projection("anthropic", data)
                store.ingest("default", "anthropic", projected)
                store.filter_claude_context("default", projected, request_views(data))
                raise FirewallError("upstream failure")
        assert store.history("default") == []


def test_layout_change_cannot_undo_existing_view(tmp_path):
    data = request(content())
    projected = protocols.projection("anthropic", data)
    with closing(Store(tmp_path / "state.db")) as store:
        with store.transaction():
            store.ingest("default", "anthropic", projected)
            store.filter_claude_context("default", projected, request_views(data))
        data["messages"][0]["content"] = protocols.text_content(content())
        with pytest.raises(FirewallError, match="layout changed"):
            with store.transaction():
                store.ingest("default", "anthropic", protocols.projection("anthropic", data))
                store.filter_claude_context("default", projected, request_views(data))
