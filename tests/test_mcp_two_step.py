"""Two-step native approval for MCP 2026-07-28 clients (input-required results).

On that protocol a server cannot send the approval form mid-call. The first hook call
saves the pending approval and returns the form; the client calls again with the
answer. Only an exact, live, unanswered approval for the same action can release.
"""

import asyncio
import json
import sys
import time

import pytest
from mcp import StdioServerParameters, types
from mcp.client import Client

from coding_agent_firewall_proxy import isolated
from coding_agent_firewall_proxy.contracts import FirewallError, Review
from coding_agent_firewall_proxy.harnesses.components import mcp_approval
from coding_agent_firewall_proxy.harnesses.codex.hook_adapter import HookAdapter
from coding_agent_firewall_proxy.harnesses.codex.hooks import callback
from coding_agent_firewall_proxy.harnesses.components import native_hooks
from coding_agent_firewall_proxy.harnesses.components.native_hooks import InputRequired
from coding_agent_firewall_proxy.state import Store
from test_codex_hooks import Reviewer, allowed, event, prompt, rule, setup  # noqa: F401 - pytest fixture


def two_step(setup):  # noqa: F811
    return HookAdapter(setup, Reviewer(Review("BLOCK", "Needs human", 0.01)), two_step=True)


def releases(adapter):
    return [e for e in adapter.store.history(adapter.session) if e["kind"] == "release_attempted"]


def first_round(adapter, setup, **extra):  # noqa: F811
    async def run():
        await prompt(adapter, setup)
        return await adapter.process(event(setup, **extra))

    return asyncio.run(run())


def test_round_one_saves_the_approval_and_releases_nothing(setup):  # noqa: F811
    adapter = two_step(setup)
    try:
        result = first_round(adapter, setup)
        assert isinstance(result, InputRequired)
        pending = adapter.store.pending(adapter.session)
        assert pending["id"] == result.saved["id"] and pending["two_step"] is True
        assert pending["approval_transport"] == "mcp_input_required"
        assert releases(adapter) == []
        assert any(e["kind"] == "waiting_for_user" for e in adapter.store.history(adapter.session))
    finally:
        adapter.close()


@pytest.mark.parametrize("outcome", ["approved", "denied", "dismissed", "unavailable"])
def test_round_two_applies_the_answer_once(setup, outcome):  # noqa: F811
    adapter = two_step(setup)
    try:
        state = first_round(adapter, setup).saved["id"]
        result = asyncio.run(adapter.process(event(setup), answer=(state, outcome)))
        assert allowed(result) is (outcome == "approved")
        assert adapter.store.pending(adapter.session) is None
        assert len(releases(adapter)) == int(outcome == "approved")
        kinds = [e["kind"] for e in adapter.store.history(adapter.session)]
        assert ("human_answer" in kinds) is (outcome in ("approved", "denied"))
    finally:
        adapter.close()


def test_round_two_refuses_wrong_state_changed_action_and_replay(setup):  # noqa: F811
    adapter = two_step(setup)
    try:
        state = first_round(adapter, setup).saved["id"]
        wrong = asyncio.run(adapter.process(event(setup), answer=("0" * 32, "approved")))
        assert not allowed(wrong) and adapter.store.pending(adapter.session) is not None
        changed = event(setup, tool_input={"command": "git push --force"})
        assert not allowed(asyncio.run(adapter.process(changed, answer=(state, "approved"))))
        assert releases(adapter) == []
        assert adapter.store.pending(adapter.session) is not None  # a mismatch never consumes the real approval
        assert allowed(asyncio.run(adapter.process(event(setup), answer=(state, "approved"))))
        assert not allowed(asyncio.run(adapter.process(event(setup), answer=(state, "approved"))))
        assert len(releases(adapter)) == 1
    finally:
        adapter.close()


def test_round_two_refuses_invalid_outcome(setup):  # noqa: F811
    adapter = two_step(setup)
    try:
        state = first_round(adapter, setup).saved["id"]
        assert not allowed(asyncio.run(adapter.process(event(setup), answer=(state, "yes please"))))
        assert releases(adapter) == [] and adapter.store.pending(adapter.session) is None
    finally:
        adapter.close()


@pytest.mark.parametrize("change", ["deadline", "policy", "new_prompt"])
def test_round_two_after_deadline_policy_change_or_new_prompt_releases_nothing(setup, monkeypatch, change):  # noqa: F811
    adapter = two_step(setup)
    try:
        state = first_round(adapter, setup).saved["id"]
        if change == "deadline":
            real = time.time
            monkeypatch.setattr(native_hooks.time, "time", lambda: real() + 60)
        elif change == "policy":
            rule(setup, "ask")  # any rules edit changes the policy version
        else:
            asyncio.run(adapter.process(event(setup, "UserPromptSubmit", prompt="Do something else instead.")))
        assert not allowed(asyncio.run(adapter.process(event(setup), answer=(state, "approved"))))
        assert releases(adapter) == [] and adapter.store.pending(adapter.session) is None
    finally:
        adapter.close()


def test_another_tool_waits_while_a_two_step_approval_is_open(setup):  # noqa: F811
    adapter = two_step(setup)

    async def run():
        await prompt(adapter, setup)
        state = (await adapter.process(event(setup))).saved["id"]
        second = asyncio.create_task(adapter.process(event(setup, tool_use_id="call-two")))
        await asyncio.sleep(0.4)
        assert not second.done()
        assert adapter.store.pending(adapter.session)["id"] == state  # not cancelled as orphaned
        assert allowed(await adapter.process(event(setup), answer=(state, "approved")))
        return await asyncio.wait_for(second, 5)

    try:
        assert isinstance(asyncio.run(run()), InputRequired)
        assert len(releases(adapter)) == 1
    finally:
        adapter.close()


def test_repeated_round_one_for_the_same_call_ends_the_abandoned_approval_without_waiting(setup):  # noqa: F811
    adapter = two_step(setup)
    try:
        old = first_round(adapter, setup).saved["id"]
        # Same rule as an orphaned direct-form callback: the instruction ends, nothing waits or runs.
        again = asyncio.run(asyncio.wait_for(adapter.process(event(setup)), 5))
        assert not allowed(again) and adapter.store.pending(adapter.session) is None
        assert not allowed(asyncio.run(adapter.process(event(setup), answer=(old, "approved"))))
        assert releases(adapter) == []
        reasons = [e["data"].get("reason") for e in adapter.store.history(adapter.session) if e["kind"] == "canceled"]
        assert "orphaned callback" in reasons
    finally:
        adapter.close()


@pytest.mark.parametrize(
    "harness,responses,outcome",
    [
        ("claude", {"approval": types.ElicitResult(action="accept", content={})}, "approved"),
        ("claude", {"approval": types.ElicitResult(action="accept")}, "approved"),
        ("claude", {"approval": types.ElicitResult(action="decline")}, "denied"),
        ("claude", {"approval": types.ElicitResult(action="cancel")}, "dismissed"),
        ("claude", {"approval": types.ElicitResult(action="accept", content={"x": "y"})}, None),
        ("codex", {"approval": types.ElicitResult(action="accept", content={"decision": "Approve once"})}, "approved"),
        ("codex", {"approval": types.ElicitResult(action="accept", content={"decision": "Deny"})}, "denied"),
        ("codex", {"approval": types.ElicitResult(action="decline")}, "denied"),
        ("codex", {"approval": types.ElicitResult(action="accept", content={"decision": True})}, None),
        ("claude", {}, None),
        (
            "claude",
            {"approval": types.ElicitResult(action="accept"), "extra": types.ElicitResult(action="accept")},
            None,
        ),
        ("claude", {"other": types.ElicitResult(action="accept")}, None),
        ("claude", {"approval": {"action": "accept"}}, None),
        ("claude", None, None),
    ],
)
def test_form_answers_map_only_exact_approval(harness, responses, outcome):
    if outcome is None:
        with pytest.raises(FirewallError, match="invalid answer"):
            mcp_approval.two_step_outcome(harness, responses)
    else:
        assert mcp_approval.two_step_outcome(harness, responses) == outcome


def test_form_request_carries_the_same_text_and_schema():
    saved = {
        "id": "batch",
        "actions": [{"name": "Bash", "arguments": {"command": "echo hi"}}],
        "recommendation": "BLOCK",
    }
    claude = mcp_approval.approval_form(saved, "claude")
    codex = mcp_approval.approval_form(saved, "codex")
    assert claude.params.requested_schema == mcp_approval.ONE_STEP_SCHEMA
    assert codex.params.requested_schema == mcp_approval.CONFIRMATION_SCHEMA
    assert claude.params.mode == "form" and "echo hi" in claude.params.message and "echo hi" in codex.params.message


def test_extra_trace_metadata_is_accepted_but_non_dict_metadata_is_refused(setup):  # noqa: F811
    accepted = mcp_approval.hook_metadata({"threadId": "native-one", "traceparent": "00-abc-def-01"})
    assert accepted["threadId"] == "native-one"
    assert mcp_approval.hook_metadata(None) == {}
    with pytest.raises(FirewallError, match="metadata"):
        mcp_approval.hook_metadata(["threadId", "native-one"])


@pytest.mark.parametrize("mode", ["2026-07-28", "legacy"])
@pytest.mark.parametrize("response,release", [("Approve once", True), ("Deny", False), ("cancel", False)])
def test_real_stdio_roundtrip_in_both_protocol_eras(setup, tmp_path, mode, response, release):  # noqa: F811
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

    server = StdioServerParameters(
        command=sys.executable,
        args=isolated.command("harnesses.codex.mcp_approval", "--config", str(config_path))[1:],
    )

    async def run():
        async with Client(server, mode=mode, elicitation_callback=answer) as client:
            result = await client.call_tool(
                "review", {"event": event(setup, tool_name="mcp__fixture__unknown")}, meta={"threadId": "native-one"}
            )
            output = json.loads(result.content[0].text)
            assert (output == {}) is release
            assert len(observed) == 1 and "Approve once" in observed[0].message

    asyncio.run(run())
    store = Store(tmp_path / "sessions.sqlite3")
    try:
        history = store.history(setup["session"])
        assert store.pending(setup["session"]) is None
        assert sum(e["kind"] == "release_attempted" for e in history) == int(release)
        transport = "mcp_input_required" if mode != "legacy" else "mcp_elicitation"
        assert any(e["kind"] == "waiting_for_user" for e in history)
        assert all(e["data"].get("transport", transport) == transport for e in history if e["kind"] == "human_answer")
    finally:
        store.close()
