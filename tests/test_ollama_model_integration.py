"""Real reviewer transport/parser through the native approval lifecycles."""

import asyncio
import json

import httpx
import pytest

from coding_agent_firewall_proxy.harnesses.codex.hook_adapter import HookAdapter
from coding_agent_firewall_proxy.harnesses.opencode.native import NativeAdapter
from coding_agent_firewall_proxy.rules import DEFAULT_RULES
from coding_agent_firewall_proxy.state import Store
from coding_agent_firewall_proxy.supervisor import OllamaSupervisor
from test_ollama_models import LocalModel


def confirmation_explained(text):
    assert "probabilities" in text or "Operator settings require confirmation" in text


async def native_flow(harness, root, reviewer, approved, rules, *, review_timeout=5):
    config = {
        "directory": str(root),
        "workspace": str(root),
        "rules": str(rules),
        "session": "fixture",
        "review_timeout": review_timeout,
        "approval_timeout": 5,
    }
    if harness == "codex":
        store = Store(root / "sessions.sqlite3")
        store.select("fixture", create=True)
        store.close()

        async def confirm(pending):
            confirmation_explained(pending["reason"])
            return approved

        adapter = HookAdapter(config, reviewer, confirm)
        event = {
            "hook_event_name": "PreToolUse",
            "session_id": "native-one",
            "turn_id": "turn-one",
            "cwd": str(root),
            "tool_use_id": "call-one",
            "tool_name": "Bash",
            "tool_input": {"command": "git status"},
        }
        try:
            await adapter.process(
                {**event, "hook_event_name": "UserPromptSubmit", "prompt": "Run git status exactly once."}
            )
            output = await adapter.process(event)
            assert (output == {}) is approved
            assert adapter.store.pending(adapter.session) is None
            return adapter.store.history(adapter.session)
        finally:
            adapter.close()
    adapter = NativeAdapter(config, "native-one", reviewer)
    try:
        await adapter.process({"operation": "prompt", "messageID": "user-one", "text": "Run git status exactly once."})
        event = {"operation": "review", "tool": "shell", "input": {"command": "git status"}, "id": "call-one"}
        output = await adapter.process(event)
        if output["effect"] == "ask":
            confirmation_explained(output["reason"])
            output = await adapter.process(
                {
                    "operation": "answer",
                    "batch": output["batch"],
                    "action": event,
                    "reply": "once" if approved else "reject",
                }
            )
        assert output["effect"] == ("allow" if approved else "deny")
        assert adapter.store.pending(adapter.session) is None
        return adapter.store.history(adapter.session)
    finally:
        adapter.close()


@pytest.mark.parametrize("harness", ["codex", "opencode"])
@pytest.mark.parametrize("routing", ["review_approve", "review_reject", "allow", "deny"])
def test_selectable_model_respects_rules_and_exact_human_release(tmp_path, monkeypatch, harness, routing):
    fixture = LocalModel()
    bucket = routing if routing in ("allow", "deny") else None
    approved = routing in ("review_approve", "allow")
    rules = tmp_path / "rules.json"
    content = {**DEFAULT_RULES}
    if bucket:
        content[bucket] = [
            {
                "tool": "shell" if harness == "opencode" else "Bash",
                "kind": "function",
                "arguments": {"command": "git status"},
            }
        ]
    rules.write_text(json.dumps(content))

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(fixture)) as client:
            reviewer = OllamaSupervisor(client, "http://local", "llama3.2:1b")
            history = await native_flow(harness, tmp_path, reviewer, approved, rules)
            released = [event for event in history if event["kind"] == "release_attempted"]
            assert len(released) == int(approved)
            if released:
                assert released[0]["data"]["actions"][0]["arguments"] == {"command": "git status"}
            assert sum(r.url.path == "/api/chat" for r in fixture.requests) == (0 if bucket else 1)

    asyncio.run(run())
