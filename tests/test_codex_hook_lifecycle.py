"""Regressions for the reported native approval/steering/retry failure sequence."""

import asyncio
import json
from pathlib import Path
import time

import httpx
import pytest

from coding_agent_firewall_proxy.contracts import Review
from coding_agent_firewall_proxy.harnesses.codex import hooks
from coding_agent_firewall_proxy.harnesses.codex.hook_adapter import HookAdapter
from codex_approval_helpers import Dialog
from coding_agent_firewall_proxy.state import Store


class Reviewer:
    deployment = {}

    def __init__(self, score=0.99):
        self.score, self.calls = score, 0

    async def review(self, messages):
        self.calls += 1
        await asyncio.sleep(0.02)
        return Review("PASS", "Fixture", self.score)


@pytest.fixture
def config(tmp_path):
    store = Store(tmp_path / "sessions.sqlite3")
    store.select("fixture", create=True)
    store.close()
    return {
        "version": 1,
        "directory": str(tmp_path),
        "session": "fixture",
        "workspace": str(tmp_path),
        "supervisor_url": "http://127.0.0.1:11434",
        "supervisor_model": "gemma4:e4b",
        "review_timeout": 2,
        "approval_timeout": 2,
    }


def event(config, kind="PreToolUse", **values):
    return {
        "hook_event_name": kind,
        "session_id": "native",
        "turn_id": "turn",
        "cwd": config["workspace"],
        "tool_name": "Bash",
        "tool_use_id": "call-1",
        "tool_input": {"command": "git status"},
        **values,
    }


async def prompt(adapter, config, text="Run git status", **values):
    return await adapter.process(event(config, "UserPromptSubmit", prompt=text, **values))


async def wait_pending(adapter):
    for _ in range(200):
        saved = adapter.store.pending(adapter.session)
        if saved:
            return saved
        await asyncio.sleep(0.005)
    raise AssertionError("No pending proposal appeared")


def test_same_native_turn_accepts_ordered_steering_submissions(config):
    adapter = HookAdapter(config, Reviewer())

    async def run():
        await prompt(adapter, config)
        assert await prompt(adapter, config, "Now inspect the README") == {}
        assert await prompt(adapter, config, "Now inspect the README") == {}
        users = [e for e in adapter.store.history(adapter.session) if e["kind"] == "user"]
        assert [e["data"]["text"] for e in users] == ["Run git status", "Now inspect the README"]

    try:
        asyncio.run(run())
    finally:
        adapter.close()


def test_parallel_native_proposals_queue_instead_of_false_refusal(config):
    reviewer = Reviewer()
    first, second = HookAdapter(config, reviewer), HookAdapter(config, reviewer)

    async def run():
        await prompt(first, config)
        replies = await asyncio.gather(
            first.process(event(config)), second.process(event(config, tool_use_id="call-2"))
        )
        assert replies == [{}, {}]
        assert reviewer.calls == 2
        releases = [e for e in first.store.history(first.session) if e["kind"] == "release_attempted"]
        assert len(releases) == 2

    try:
        asyncio.run(run())
    finally:
        first.close()
        second.close()


def test_user_steering_during_review_withholds_old_action_without_database_lock(config):
    started, finish = asyncio.Event(), asyncio.Event()

    class Slow(Reviewer):
        async def review(self, messages):
            started.set()
            await finish.wait()
            return Review("PASS", "Old task", 0.999)

    first, second = HookAdapter(config, Slow()), HookAdapter(config, Reviewer())

    async def run():
        await prompt(first, config)
        task = asyncio.create_task(first.process(event(config)))
        await started.wait()
        assert await prompt(second, config, "Different instruction") == {}
        finish.set()
        reply = await task
        assert reply["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert not any(e["kind"] == "release_attempted" for e in first.store.history(first.session))

    try:
        asyncio.run(run())
    finally:
        first.close()
        second.close()


def test_expired_wait_does_not_spawn_another_approval_on_automatic_retry(config):
    config["approval_timeout"] = 0.03
    reviewer = Reviewer(0.6)
    adapter = HookAdapter(config, reviewer, Dialog())

    async def run():
        await prompt(adapter, config)
        assert (await adapter.process(event(config)))["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert (await adapter.process(event(config, tool_use_id="retry")))["hookSpecificOutput"][
            "permissionDecision"
        ] == "deny"
        assert adapter.store.pending(adapter.session) is None
        assert reviewer.calls == 1
        await prompt(adapter, config, "Try git status again")
        reviewer.score = 0.99
        assert await adapter.process(event(config, tool_use_id="fresh")) == {}
        assert reviewer.calls == 2

    try:
        asyncio.run(run())
    finally:
        adapter.close()


def test_chat_y_is_explained_without_approving_or_replacing_pending_tool(config):
    dialog = Dialog()
    adapter = HookAdapter(config, Reviewer(0.6), dialog)

    async def run():
        await prompt(adapter, config)
        task = asyncio.create_task(adapter.process(event(config)))
        saved = await wait_pending(adapter)
        reply = await prompt(adapter, config, "Y", turn_id="new-turn")
        assert reply["decision"] == "block" and "native Firewall approval form" in reply["reason"]
        assert adapter.store.pending(adapter.session)["id"] == saved["id"]
        assert not task.done()
        while saved["id"] not in dialog.futures:
            await asyncio.sleep(0.01)
        dialog.answer(saved["id"], True)
        assert await task == {}

    try:
        asyncio.run(run())
    finally:
        adapter.close()


@pytest.mark.parametrize("interrupt", [False, True])
def test_new_instruction_or_interrupt_cancels_live_wait_and_old_action(config, interrupt):
    adapter = HookAdapter(config, Reviewer(0.6), Dialog())

    async def run():
        await prompt(adapter, config)
        task = asyncio.create_task(adapter.process(event(config)))
        await wait_pending(adapter)
        if interrupt:
            await adapter.process(event(config, "Interrupt"))
        else:
            await prompt(adapter, config, "A new task", turn_id="new")
        assert (await task)["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert adapter.store.pending(adapter.session) is None
        assert not any(e["kind"] == "release_attempted" for e in adapter.store.history(adapter.session))

    try:
        asyncio.run(run())
    finally:
        adapter.close()


def test_cancelled_callback_clears_its_exact_waiting_approval(config):
    adapter = HookAdapter(config, Reviewer(0.6), Dialog())

    async def run():
        await prompt(adapter, config)
        task = asyncio.create_task(adapter.process(event(config)))
        await wait_pending(adapter)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert adapter.store.pending(adapter.session) is None

    try:
        asyncio.run(run())
    finally:
        adapter.close()


def test_native_http_activity_is_recorded_without_private_payloads(config, monkeypatch, capsys):
    config["approval_timeout"] = 0.02
    config["supervisor_url"] = "http://127.0.0.1:11434/PRIVATE_URL_PREFIX"
    adapter = HookAdapter(config, Reviewer())
    asyncio.run(prompt(adapter, config, "PRIVATE_PROMPT_CANARY"))
    adapter.close()
    real_client = hooks.httpx.AsyncClient
    monkeypatch.setattr(
        hooks.httpx,
        "AsyncClient",
        lambda **_: real_client(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(503, headers={"authorization": "PRIVATE_HEADER_CANARY"}, json={})
            )
        ),
    )
    reply = asyncio.run(
        hooks.callback(config, "PreToolUse", event(config, tool_input={"command": "echo PRIVATE_ARGUMENT_CANARY"}))
    )
    assert reply["hookSpecificOutput"]["permissionDecision"] == "deny"
    snapshot, rows = hooks.status_snapshot(config)
    assert any(row.get("status_code") == 503 and row.get("path") == "/api/version" for row in rows)
    text = json.dumps([snapshot, rows])
    assert "PRIVATE_PROMPT_CANARY" not in text
    assert "PRIVATE_ARGUMENT_CANARY" not in text
    assert "PRIVATE_HEADER_CANARY" not in text
    assert "PRIVATE_URL_PREFIX" not in text
    store = Store(Path(config["directory"]) / "sessions.sqlite3")
    try:
        assert not any(row["kind"] == "hook_activity" for row in store.supervisor_compact_history(config["session"]))
    finally:
        store.close()


def test_status_marks_expired_pending_without_writing_or_releasing(config):
    adapter = HookAdapter(config, Reviewer())
    try:
        with adapter.store.transaction():
            adapter.store.set_pending(adapter.session, {"id": "expired", "deadline": time.time() - 10, "actions": []})
        before = adapter.store.db.total_changes
        summary, _ = hooks.status_snapshot(config)
        assert summary["approval"]["status"] == "expired"
        assert hooks.pending(config) is None
        assert adapter.store.db.total_changes == before
    finally:
        adapter.close()


def test_orphaned_guarded_approval_is_cleared_and_requires_new_instruction(config):
    adapter = HookAdapter(config, Reviewer())

    async def run():
        await prompt(adapter, config)
        with adapter.store.transaction():
            adapter.store.set_pending(
                adapter.session,
                {
                    "id": "orphan",
                    "guarded": True,
                    "submission": adapter.last_submission()["seq"],
                    "deadline": time.time() + 90,
                },
            )
        reply = await adapter.process(event(config))
        assert reply["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert adapter.store.pending(adapter.session) is None
        await prompt(adapter, config, "Run the read again")
        assert await adapter.process(event(config, tool_use_id="fresh")) == {}

    try:
        asyncio.run(run())
    finally:
        adapter.close()


def test_second_proposal_waits_behind_first_operator_approval(config):
    dialog = Dialog()
    first, second = HookAdapter(config, Reviewer(0.6), dialog), HookAdapter(config, Reviewer())

    async def run():
        await prompt(first, config)
        pending_task = asyncio.create_task(first.process(event(config)))
        saved = await wait_pending(first)
        queued = asyncio.create_task(second.process(event(config, tool_use_id="second")))
        await asyncio.sleep(0.04)
        assert not queued.done() and first.store.pending(first.session)["id"] == saved["id"]
        assert second.supervisor.calls == 0
        dialog.answer(saved["id"], True)
        assert await pending_task == {}
        assert await queued == {}

    try:
        asyncio.run(run())
    finally:
        first.close()
        second.close()


def test_native_model_completion_is_metadata_only(config):
    adapter = HookAdapter(config, Reviewer())
    try:
        assert (
            asyncio.run(adapter.process(event(config, "PostModelRequest", status="completed", error="PRIVATE_ERROR")))
            == {}
        )
        _, rows = hooks.status_snapshot(config)
        assert any(r.get("phase") == "coding_model_request" and r.get("status") == "completed" for r in rows)
        assert "PRIVATE_ERROR" not in json.dumps(rows)
    finally:
        adapter.close()


def test_steering_invalidates_an_old_queued_tool_even_with_same_turn_id(config):
    first, second = HookAdapter(config, Reviewer(0.6), Dialog()), HookAdapter(config, Reviewer())

    async def run():
        await prompt(first, config)
        pending_task = asyncio.create_task(first.process(event(config)))
        await wait_pending(first)
        queued = asyncio.create_task(second.process(event(config, tool_use_id="queued-old")))
        await asyncio.sleep(0.04)
        await prompt(first, config, "Stop the old task")
        assert (await pending_task)["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert (await queued)["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert second.supervisor.calls == 0

    try:
        asyncio.run(run())
    finally:
        first.close()
        second.close()
