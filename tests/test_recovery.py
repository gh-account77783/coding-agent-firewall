"""Sessions, settings and approvals stay usable after a failure, an interruption or a resume."""

import asyncio
import json
import sqlite3
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from coding_agent_firewall_proxy import model_memory, onboarding, settings
from coding_agent_firewall_proxy.contracts import MAX_ARGUMENTS, FirewallError, Review
from coding_agent_firewall_proxy.harnesses.components import launching, mcp_approval, native_hooks
from coding_agent_firewall_proxy.harnesses.opencode import launcher as opencode
from coding_agent_firewall_proxy.harnesses.opencode import native
from coding_agent_firewall_proxy.reviewers.factory import extra_settings
from coding_agent_firewall_proxy.reviewers.http import DIRECT
from coding_agent_firewall_proxy.reviewing import ReviewService
from coding_agent_firewall_proxy.state import Store
from setup_helpers import isolate
from test_codex_hooks import Reviewer, event, prompt, setup  # noqa: F401 - pytest fixture
from test_model_memory import LOCAL
from test_opencode_launcher import arguments


@pytest.fixture(autouse=True)
def own_settings_folder(tmp_path, monkeypatch):
    isolate(monkeypatch, tmp_path)


# A question that cannot be shown ------------------------------------------------------------------


def test_a_form_that_cannot_be_shown_leaves_no_open_question(setup, monkeypatch):  # noqa: F811
    setup["harness"] = "codex"
    reviewer = Reviewer(Review("BLOCK", "Needs human", 0.01))

    async def counter():
        return SimpleNamespace(count=lambda messages: 1, limit=10)

    reviewer.context_counter = counter
    monkeypatch.setattr("coding_agent_firewall_proxy.reviewers.factory.create_reviewer", lambda *a, **kw: reviewer)
    adapter = native_hooks.HookAdapter(setup, reviewer)
    asyncio.run(prompt(adapter, setup))
    patch = "*** Begin Patch\n*** Add File: a.md\n+a line of text\n*** End Patch"

    def broken(*arguments):
        raise FirewallError("The question cannot be shown.")

    monkeypatch.setattr(mcp_approval, "approval_form", broken)
    data = event(setup, tool_name="apply_patch", tool_input={"command": patch})
    ctx = SimpleNamespace(
        request_context=SimpleNamespace(meta={"threadId": data["session_id"]}),
        protocol_version=next(iter(mcp_approval.MODERN_PROTOCOL_VERSIONS)),
        input_responses=None,
        request_state=None,
    )
    try:
        result = asyncio.run(mcp_approval.review_event(setup, data, ctx))
        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert "cannot be shown" in result["hookSpecificOutput"]["permissionDecisionReason"]
        assert adapter.store.pending(adapter.session) is None
        events = adapter.store.history(adapter.session)
        assert events and not any(e["kind"] == "release_attempted" for e in events)
        # The next action is checked at once instead of waiting for an answer nobody can give.
        following = event(setup, tool_use_id="next")
        reviewer.result = Review("PASS", "ok", 0.99, 0.99, 0.01, -0.01, -4.6)
        started = time.monotonic()
        asyncio.run(asyncio.wait_for(adapter.process(following), 5))
        assert time.monotonic() - started < 5
    finally:
        adapter.close()


# The size limit -----------------------------------------------------------------------------------


@pytest.mark.parametrize("harness", ["claude", "opencode"])
def test_the_size_limit_counts_the_arguments_once(harness):
    def action(size):
        content = "x" * size
        if harness == "opencode":
            return native.action_for({"tool": "write", "id": "c", "input": {"path": "a", "content": content}})
        data = {"tool_name": "Write", "tool_use_id": "c", "tool_input": {"file_path": "a", "content": content}}
        return native_hooks.action_for(data)

    assert len(action(MAX_ARGUMENTS - 1000).arguments["content"]) == MAX_ARGUMENTS - 1000
    with pytest.raises(FirewallError, match="256 KiB"):
        action(MAX_ARGUMENTS)


# Calibration --------------------------------------------------------------------------------------


def test_a_saved_calibration_reaches_the_reviewer(tmp_path):
    path = str(tmp_path / "profile.json")
    chosen = extra_settings(SimpleNamespace(supervisor_calibration=path), {}, {})
    assert chosen["supervisor_calibration"] == path
    # It belongs to one local model, so another provider never inherits it.
    other = SimpleNamespace(supervisor_provider="openai-compatible")
    assert extra_settings(other, {"supervisor_calibration": path}, {})["supervisor_calibration"] == ""


# The journal --------------------------------------------------------------------------------------


def test_opening_an_existing_journal_writes_nothing_and_waits_for_nobody(tmp_path):
    path = tmp_path / "sessions.sqlite3"
    Store(path).close()
    watcher = sqlite3.connect(path, isolation_level=None)
    before = watcher.execute("PRAGMA data_version").fetchone()[0]
    store = Store(path)
    assert store.selected == "default"
    store.close()
    assert watcher.execute("PRAGMA data_version").fetchone()[0] == before
    watcher.execute("BEGIN IMMEDIATE")
    Store(path).close()  # Another process is writing.
    watcher.execute("ROLLBACK")
    watcher.close()


def test_a_session_ends_properly_while_its_last_hook_still_writes(tmp_path):
    path = tmp_path / "sessions.sqlite3"
    store = Store(path)
    store.select("s", create=True)
    store.set_pending("s", {"id": "b"})
    store.close()
    writer = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    writer.execute("BEGIN IMMEDIATE")
    timer = threading.Timer(0.4, lambda: writer.execute("COMMIT"))
    timer.start()
    launching.finish_session(tmp_path, "s", {"session": "s"})
    timer.join()
    writer.close()
    store = Store(path)
    assert store.pending("s") is None
    store.close()


# Setup --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("saved", [True, False])
def test_interrupted_setup_never_leaves_settings_without_their_files(tmp_path, monkeypatch, saved):
    rules, policy = settings.config_directory() / "permissions.json", settings.config_directory() / "policy.md"
    draft = {"version": 1, "supervisor_model": "m", "rules": str(rules), "policy": str(policy)}
    files = [(rules, '{"version": 1, "allow": [], "ask": [], "deny": []}'), (policy, "text")]
    real = settings.save_settings

    def interrupted(data):
        if saved:
            real(data)
        raise KeyboardInterrupt

    monkeypatch.setattr(onboarding, "save_settings", interrupted)
    with pytest.raises(KeyboardInterrupt):
        onboarding.commit_configuration(draft, {}, files, None)
    assert bool(settings.load_settings()) is saved
    assert rules.exists() is saved and policy.exists() is saved


# OpenCode conversations ---------------------------------------------------------------------------


def test_every_opencode_conversation_keeps_its_own_settings(tmp_path, monkeypatch):
    class Stop(Exception):
        pass

    def stop(*args, **kwargs):
        raise Stop

    monkeypatch.setattr(opencode, "verify_version", lambda *a: "2.2.5")
    monkeypatch.setattr(opencode.subprocess, "run", stop)
    for name in ("strict", "loose"):
        (tmp_path / f"{name}.json").write_text('{"version": 1, "allow": [], "ask": [], "deny": []}')

    def start(rules, *native_args):
        args = arguments(tmp_path)
        args.rules = str(tmp_path / f"{rules}.json") if rules else None
        with pytest.raises(Stop):
            opencode.launch(["fixture"], list(native_args), args, {})
        path = next(Path(args.state_dir).glob("workspaces/*/native-config.json"))
        return json.loads(path.read_text())

    def used(config, conversation):
        native.NativeAdapter(config, conversation, SimpleNamespace(deployment={})).close()

    used(start("strict"), "A")
    used(start("loose"), "B")
    assert Path(start(None, "--session", "A")["rules"]).stem == "strict"
    assert Path(start(None, "--session=B")["rules"]).stem == "loose"
    # New settings given while resuming are kept for the next time.
    start("loose", "--session", "A")
    start("strict")
    assert Path(start(None, "--session", "A")["rules"]).stem == "loose"


# The reviewer -------------------------------------------------------------------------------------


def test_a_batch_of_two_actions_is_reviewed_one_by_one(tmp_path):
    store = Store(tmp_path / "s.sqlite3")
    store.select("s", create=True)
    policy = SimpleNamespace(version="v", text="")
    reviewer = Reviewer(Review("PASS", "ok", 0.99, 0.99, 0.01, -0.01, -4.6))
    reviewer.deployment = {}
    service = ReviewService(reviewer, store, lambda: policy)
    batch = {"id": "b", "actions": [{"call_id": "1"}, {"call_id": "2"}]}
    review, blocked = asyncio.run(service.review_actions("s", policy, [], batch, None))
    assert review.auto_pass and blocked is None and reviewer.calls == 2
    store.close()


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "[::1]"])
def test_a_local_model_is_never_asked_through_a_proxy(monkeypatch, host):
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.example:3128")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:3128")
    monkeypatch.delenv("NO_PROXY", raising=False)
    client = httpx.AsyncClient(mounts=DIRECT)
    assert client._transport_for_url(httpx.URL(f"http://{host}:11434/api/chat")) is client._transport
    assert client._transport_for_url(httpx.URL("https://api.example/v1")) is not client._transport


def test_a_launcher_that_starts_waits_until_another_has_finished_unloading(ollama, monkeypatch):
    ollama.loaded = ["gemma4:e4b"]
    order, unload = [], model_memory._unload

    def slow(config, url, model):
        order.append("unloading")
        starter.start()
        time.sleep(0.3)
        result = unload(config, url, model)
        order.append("unloaded")
        return result

    def start():
        with model_memory.holding(LOCAL):
            order.append("started")

    starter = threading.Thread(target=start)
    monkeypatch.setattr(model_memory, "_unload", slow)
    assert model_memory.release(LOCAL) == "unloaded"
    monkeypatch.setattr(model_memory, "_unload", unload)
    starter.join(20)
    assert order == ["unloading", "unloaded", "started"]
