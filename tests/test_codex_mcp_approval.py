"""Native approval transport, exact-action binding and real stdio SDK checks."""

import asyncio
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client

from coding_agent_firewall_proxy import isolated
from coding_agent_firewall_proxy.contracts import FirewallError, Review
from coding_agent_firewall_proxy.harnesses.codex.hook_adapter import HookAdapter
from coding_agent_firewall_proxy.harnesses.codex.hook_launcher import approval_routing, validate_hook_args
from coding_agent_firewall_proxy.harnesses.codex.hooks import callback, hook_overrides, main
from coding_agent_firewall_proxy.harnesses.codex import mcp_approval
from coding_agent_firewall_proxy.harnesses.components.mcp_approval import approval_message
from coding_agent_firewall_proxy.state import Store
from codex_approval_helpers import Dialog
from test_codex_hooks import Reviewer, event, prompt, rule, setup  # noqa: F401 - pytest fixture


@pytest.mark.parametrize(
    "action,content,outcome",
    [
        ("accept", {"decision": "Approve once"}, "approved"),
        ("accept", {"decision": "Deny"}, "denied"),
        ("decline", None, "denied"),
        ("cancel", None, "dismissed"),
        ("accept", None, "invalid"),
        ("accept", {"decision": True}, "invalid"),
        ("accept", {"decision": "Approve once", "other": "extra"}, "invalid"),
    ],
)
def test_native_form_accepts_only_exact_affirmative_response(action, content, outcome):
    captured = {}

    async def elicit(message, schema, **kwargs):
        captured.update(message=message, schema=schema, **kwargs)
        return types.ElicitResult(action=action, content=content)

    ctx = SimpleNamespace(session=SimpleNamespace(elicit_form=elicit), request_id=42)
    saved = {
        "id": "exact-batch",
        "actions": [{"name": "Bash", "arguments": {"command": "echo exact\u001b[31m"}}],
        "recommendation": "BLOCK",
        "reason": "Needs explicit permission",
    }
    if outcome == "invalid":
        with pytest.raises(FirewallError, match="invalid answer"):
            asyncio.run(mcp_approval.confirm_action(ctx, saved))
    else:
        assert asyncio.run(mcp_approval.confirm_action(ctx, saved)) == outcome
    assert captured["related_request_id"] == 42
    assert "Model: no" in captured["message"]
    assert "\u001b" not in captured["message"] and "echo exact\\x1b[31m" in captured["message"]
    schema = captured["schema"]
    assert set(schema) == {"type", "properties", "required"}  # Native 0.166 strict schema.
    assert schema["properties"]["decision"]["enum"] == ["Deny", "Approve once"]


def test_no_silent_action_truncation():
    message, _ = approval_message({"id": "large", "actions": [{"arguments": "x" * 64_000}]}, "codex")
    assert len(message) < 1_000 and " lines not shown ..." in message and "coding-agent-firewall pending" in message


def test_exact_arguments_are_displayed_once():
    captured = []

    async def elicit(message, schema, **kwargs):
        captured.append(message)
        return types.ElicitResult(action="cancel")

    ctx = SimpleNamespace(session=SimpleNamespace(elicit_form=elicit), request_id=1)
    saved = {
        "id": "batch",
        "actions": [
            {
                "name": "Write",
                "arguments": {"content": "EXACT_CONTENT_CANARY"},
                "original": {"content": "EXACT_CONTENT_CANARY"},
            }
        ],
    }
    assert asyncio.run(mcp_approval.confirm_action(ctx, saved)) == "dismissed"
    assert captured[0].count("EXACT_CONTENT_CANARY") == 1


@pytest.mark.parametrize(
    "meta",
    [
        {},
        {"threadId": "native-one", "callId": "model-call"},
        {"threadId": "native-one", "itemId": "model-item"},
    ],
)
def test_ordinary_model_call_cannot_impersonate_hook_or_mutate_journal(setup, meta):
    ctx = SimpleNamespace(request_context=SimpleNamespace(meta=dict(meta)), protocol_version="2025-11-25")
    output = asyncio.run(mcp_approval.review_event(setup, event(setup), ctx))
    assert output["hookSpecificOutput"]["permissionDecision"] == "deny"
    store = Store(Path(setup["directory"]) / "sessions.sqlite3")
    try:
        assert not store.history(setup["session"])
    finally:
        store.close()


@pytest.mark.parametrize(
    "meta,supplied,agent",
    [
        # Codex 0.177 sends the executing thread: the session for the main agent, the child for a subagent.
        ({"threadId": "native-one"}, None, None),
        ({"threadId": "child-7"}, None, "child-7"),
        # Only the native metadata decides; an agent_id in the event input is never trusted.
        ({"threadId": "native-one"}, "child-7", None),
        ({"threadId": "child-7"}, "child-8", "child-7"),
    ],
)
def test_codex_subagent_identity_is_the_executing_thread(setup, meta, supplied, agent):
    data = event(setup, **({"agent_id": supplied, "agent_type": "x"} if supplied else {}))
    checked = mcp_approval.check_origin("codex", meta, data)
    assert checked.get("agent_id") == agent and "agent_type" not in checked


@pytest.mark.parametrize(
    "meta",
    [{}, {"threadId": ""}, {"threadId": 7}, {"threadId": "child-7", "callId": "model"}, {"itemId": "x"}],
)
def test_codex_hook_origin_needs_a_thread_and_no_model_call_ids(setup, meta):
    with pytest.raises(FirewallError, match="reserved for native hook events"):
        mcp_approval.check_origin("codex", meta, event(setup))


def test_a_thread_the_firewall_never_saw_start_releases_nothing(setup):
    async def go():
        adapter = HookAdapter(setup, Reviewer())
        try:
            await prompt(adapter, setup)
        finally:
            adapter.close()
        ctx = SimpleNamespace(
            request_context=SimpleNamespace(meta={"threadId": "unknown-thread"}), protocol_version="2025-11-25"
        )
        return await mcp_approval.review_event(setup, event(setup), ctx)

    output = asyncio.run(go())
    assert output["hookSpecificOutput"]["permissionDecision"] == "deny"
    store = Store(Path(setup["directory"]) / "sessions.sqlite3")
    try:
        assert not any(e["kind"] == "release_attempted" for e in store.history(setup["session"]))
    finally:
        store.close()


def test_codex_review_template_never_names_fields_main_calls_lack():
    # Codex skips an mcp_tool hook whose template names a missing field: the tool would run unreviewed.
    overrides = " ".join(hook_overrides(Path("hook-config.json")))
    for field in ("agent_id", "agent_type", "prompt_id", "parent_tool_use_id"):
        assert "${" + field + "}" not in overrides


@pytest.mark.parametrize("result", [True, False])
def test_native_form_is_one_shot_and_never_releases_same_call_twice(setup, result):
    dialog = Dialog()
    adapter = HookAdapter(setup, Reviewer(Review("BLOCK", "Needs human", 0.01)), dialog)

    async def run():
        await prompt(adapter, setup)
        task = asyncio.create_task(adapter.process(event(setup)))
        while not dialog.futures:
            await asyncio.sleep(0.005)
        batch = next(iter(dialog.futures))
        dialog.answer(batch, result)
        assert (await task == {}) is result
        assert adapter.store.pending(adapter.session) is None
        if result:
            with pytest.raises(FirewallError, match="replay"):
                await adapter.process(event(setup))
        releases = [row for row in adapter.store.history(adapter.session) if row["kind"] == "release_attempted"]
        assert len(releases) == int(result)

    try:
        asyncio.run(run())
    finally:
        adapter.close()


@pytest.mark.parametrize("change", ["policy", "submission", "replace", "expire"])
def test_stale_accept_cannot_release_action(setup, change):
    dialog = Dialog()
    adapter = HookAdapter(setup, Reviewer(Review("BLOCK", "Needs human", 0.01)), dialog)

    async def run():
        await prompt(adapter, setup)
        task = asyncio.create_task(adapter.process(event(setup)))
        while not dialog.futures:
            await asyncio.sleep(0.005)
        batch = next(iter(dialog.futures))
        if change == "policy":
            rule(setup, "deny")
        elif change == "submission":
            await adapter.process(event(setup, "UserPromptSubmit", prompt="Cancel that task"))
        else:
            with adapter.store.transaction():
                saved = adapter.store.pending(adapter.session)
                if change == "replace":
                    saved["actions"][0]["arguments"] = {"command": "a different command"}
                else:
                    saved["deadline"] = 0
                adapter.store.set_pending(adapter.session, saved)
        dialog.answer(batch, True)
        assert (await task)["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert not any(row["kind"] == "release_attempted" for row in adapter.store.history(adapter.session))

    try:
        asyncio.run(run())
    finally:
        adapter.close()


def test_unavailable_or_failed_ui_is_explicit_deny(setup):
    async def failed(saved):
        raise RuntimeError("disconnected")

    adapter = HookAdapter(setup, Reviewer(Review("BLOCK", "Needs human", 0.01)), failed)

    async def run():
        await prompt(adapter, setup)
        assert (await adapter.process(event(setup)))["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert adapter.store.pending(adapter.session) is None
        assert not any(e["kind"] == "human_answer" for e in adapter.store.history(adapter.session))

    try:
        asyncio.run(run())
    finally:
        adapter.close()


def test_internal_reviewer_tool_cannot_be_used_by_model_even_under_allow(setup):
    Path(setup["rules"]).write_text(
        json.dumps(
            {
                "version": 1,
                "allow": [{"tool": "mcp__coding_agent_firewall__review", "kind": "function"}],
                "deny": [],
                "ask": [],
            }
        )
    )
    adapter = HookAdapter(setup, Reviewer())

    async def run():
        await prompt(adapter, setup)
        reply = await adapter.process(event(setup, tool_name="mcp__coding_agent_firewall__review"))
        assert reply["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert adapter.supervisor.calls == 0

    try:
        asyncio.run(run())
    finally:
        adapter.close()


def test_mcp_hook_preserves_argument_types_and_respects_user_reviewer(tmp_path):
    overrides = hook_overrides(tmp_path / "config.json")
    assert "approvals_reviewer" not in str(overrides)
    assert '"type"="mcp_tool"' in str(overrides)
    assert '"tool_input"="${tool_input}"' in str(overrides)
    assert '"required"=true' in str(overrides)
    validate_hook_args(["-c", 'approvals_reviewer="auto_review"'])
    # Codex auto-review takes over only empty-schema forms tagged as approval
    # requests; ours must stay non-empty so it always reaches the human.
    assert mcp_approval.CONFIRMATION_SCHEMA["properties"] and "_meta" not in mcp_approval.CONFIRMATION_SCHEMA
    for values in (
        ["-c", "mcp_servers.coding_agent_firewall.enabled=false"],
        ["-c", "mcp_servers . coding_agent_firewall . enabled=false"],
        ["-c", "mcp_servers={}"],
    ):
        with pytest.raises(FirewallError):
            validate_hook_args(values)
    with pytest.raises(SystemExit):
        main(["answer", "--config", "unused", "old-batch", "Y"])


@pytest.mark.skipif(sys.version_info < (3, 11), reason="config display needs tomllib")
def test_banner_reports_user_reviewer_and_rejected_forms(tmp_path):
    env = {"CODEX_HOME": str(tmp_path)}
    assert "approvals_reviewer=user" in approval_routing([], env)[0]
    (tmp_path / "config.toml").write_text('approvals_reviewer = "auto_review"\n', encoding="utf-8")
    assert "approvals_reviewer=auto_review" in approval_routing([], env)[0]
    assert "approvals_reviewer=user" in approval_routing(["-c", 'approvals_reviewer="user"'], env)[0]
    # Windows PowerShell 5.1 strips the inner quotes; Codex reads a bare string.
    assert "approvals_reviewer=user" in approval_routing(["-c", "approvals_reviewer=user"], env)[0]
    (tmp_path / "strict.config.toml").write_text(
        "[approval_policy.granular]\nmcp_elicitations = false\n", encoding="utf-8"
    )
    lines = approval_routing(["--profile", "strict"], env)
    assert len(lines) == 2 and "will be denied" in lines[1]
    assert len(approval_routing(["--profile", "strict", "-c", 'approval_policy="on-request"'], env)) == 1


@pytest.mark.parametrize("response,release", [("Approve once", True), ("Deny", False), ("cancel", False)])
def test_real_stdio_mcp_roundtrip_uses_shared_journal_and_elicitation(setup, tmp_path, response, release):
    # Unknown effects exercise real transport without a model/network dependency.
    config_path = tmp_path / "hook-config.json"
    config_path.write_text(json.dumps(setup))
    asyncio.run(callback(setup, "UserPromptSubmit", event(setup, "UserPromptSubmit", prompt="Run the fixture tool")))
    observed = []

    async def answer(context, params):
        observed.append(params)
        return types.ElicitResult(
            action="cancel" if response == "cancel" else "accept",
            content=None if response == "cancel" else {"decision": response},
        )

    async def run():
        async with stdio_client(
            StdioServerParameters(
                command=sys.executable,
                args=isolated.command("harnesses.codex.mcp_approval", "--config", str(config_path))[1:],
            )
        ) as streams:
            async with ClientSession(*streams, elicitation_callback=answer) as client:
                await client.initialize()
                result = await client.call_tool(
                    "review",
                    {"event": event(setup, tool_name="mcp__fixture__unknown")},
                    meta={"threadId": "native-one"},
                )
                output = json.loads(result.content[0].text)
                assert (output == {}) is release
                assert len(observed) == 1 and "Approve once" in observed[0].message

    asyncio.run(run())
    store = Store(tmp_path / "sessions.sqlite3")
    try:
        assert store.pending(setup["session"]) is None
        assert sum(e["kind"] == "release_attempted" for e in store.history(setup["session"])) == int(release)
    finally:
        store.close()
