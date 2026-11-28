"""Only outer Anthropic cache annotations may vary in recorded tool results."""

import copy
from contextlib import closing

import pytest

from coding_agent_firewall_proxy import protocols
from coding_agent_firewall_proxy.contracts import FirewallError, digest, loads
from coding_agent_firewall_proxy.state import Store


MARKERS = (None, *protocols.ANTHROPIC_CACHE_MARKERS)


def output(marker=None):
    value = {
        "type": "tool_result",
        "tool_use_id": "call_test",
        "is_error": False,
        "content": '{"cache_control":"APPLICATION_DATA", "status":"ok"}',
    }
    if marker is not None:
        value["cache_control"] = marker
    return value


def project(value):
    proofs = {}
    request = {"messages": [{"role": "user", "content": "Read status"}, {"role": "user", "content": [value]}]}
    return protocols.projection("anthropic", request, legacy_result_fingerprints=proofs), proofs


@pytest.mark.parametrize("marker", MARKERS)
def test_outer_marker_does_not_change_projection_or_original(marker):
    value = output(marker)
    before = copy.deepcopy(value)
    record, proofs = project(value)
    assert record == project(output())[0]
    assert len(proofs[1]) == 4
    assert value == before
    assert record[1]["content_hash"] == digest(output())


@pytest.mark.parametrize(
    "marker",
    [
        None,
        "ephemeral",
        {},
        {"type": "other"},
        {"type": "ephemeral", "ttl": "24h"},
        {"type": "ephemeral", "extra": "ignored?"},
    ],
)
def test_unknown_explicit_cache_marker_fails_closed(marker):
    value = {**output(), "cache_control": marker}
    with pytest.raises(FirewallError, match="cache_control"):
        project(value)


def seed_legacy(store, marker):
    record, _ = project(output(marker))
    record[1]["content_hash"] = digest(output(marker))
    with store.transaction():
        store.event("default", "release_attempted", {"actions": [{"call_id": "call_test"}]})
        store.ingest("default", "anthropic", record)
    return record


@pytest.mark.parametrize("old_marker", MARKERS)
@pytest.mark.parametrize("new_marker", MARKERS)
def test_legacy_migration_proves_only_cache_changed(tmp_path, old_marker, new_marker):
    with closing(Store(tmp_path / "state.db")) as store:
        old = seed_legacy(store, old_marker)
        history_before = store.history("default")
        record, proofs = project(output(new_marker))
        record.append({"kind": "user", "text": "Next read-only task"})
        with store.transaction():
            fresh = store.ingest("default", "anthropic", record, legacy_result_fingerprints=proofs)
        assert fresh == [record[-1]]
        history = store.history("default")
        assert history[: len(history_before)] == history_before
        assert len([e for e in history if e["kind"] == "result"]) == 1
        assert len([e for e in history if e["kind"] == "release_attempted"]) == 1
        events = [e for e in history if e["kind"] == "result_fingerprint_normalized"]
        assert len(events) == int(old_marker is not None)
        cursor = loads(store.db.execute("SELECT projection FROM sessions WHERE id='default'").fetchone()[0])
        assert cursor["anthropic"] == [digest(item) for item in record]
        assert history_before[-1]["data"]["content_hash"] == old[-1]["content_hash"]
        # Repeated ingestion cannot add another user/result/migration event.
        with store.transaction():
            assert store.ingest("default", "anthropic", record, legacy_result_fingerprints=proofs) == []
        assert store.history("default") == history


@pytest.mark.parametrize(
    "field,value",
    [
        ("content", "changed"),
        ("tool_use_id", "different"),
        ("is_error", True),
        ("exit_code", 9),
        ("status", "failed"),
        ("unknown_field", "new"),
        ("content", '{"cache_control":"CHANGED_APPLICATION_DATA", "status":"ok"}'),
    ],
)
def test_cache_migration_cannot_hide_result_changes(tmp_path, field, value):
    with closing(Store(tmp_path / "state.db")) as store:
        seed_legacy(store, {"type": "ephemeral", "ttl": "1h"})
        before = store.history("default")
        record, proofs = project({**output(), field: value})
        with pytest.raises(FirewallError, match="history changed"):
            with store.transaction():
                store.ingest("default", "anthropic", record, legacy_result_fingerprints=proofs)
        assert store.history("default") == before


def test_partial_migration_rolls_back_if_later_history_changes(tmp_path):
    with closing(Store(tmp_path / "state.db")) as store:
        old = seed_legacy(store, {"type": "ephemeral", "ttl": "1h"})
        with store.transaction():
            store.ingest("default", "anthropic", old + [{"kind": "user", "text": "original task"}])
        before = store.history("default")
        record, proofs = project(output())
        with pytest.raises(FirewallError):
            with store.transaction():
                store.ingest(
                    "default",
                    "anthropic",
                    record + [{"kind": "user", "text": "rewritten task"}],
                    legacy_result_fingerprints=proofs,
                )
        assert store.history("default") == before


@pytest.mark.parametrize("provider", ["openai", "responses"])
def test_cache_fields_are_not_ignored_for_other_providers(provider):
    assert protocols.stable_result(provider, output()) != protocols.stable_result(provider, output(MARKERS[1]))


def test_nested_cache_control_is_not_removed():
    value = {**output(), "content": [{"type": "text", "text": "same", "cache_control": {"type": "ephemeral"}}]}
    changed = copy.deepcopy(value)
    del changed["content"][0]["cache_control"]
    assert project(value)[0] != project(changed)[0]
