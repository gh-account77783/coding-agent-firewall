"""Real reviewer transport/parser through shared proxy and native approval lifecycles."""

import asyncio
import json

import httpx
import pytest

from coding_agent_firewall_proxy import middleware, protocols, upstream_http
from coding_agent_firewall_proxy.contracts import Action
from coding_agent_firewall_proxy.harnesses.codex.hook_adapter import HookAdapter
from coding_agent_firewall_proxy.harnesses.opencode.native import NativeAdapter
from coding_agent_firewall_proxy.rules import DEFAULT_RULES
from coding_agent_firewall_proxy.runtime import Firewall
from coding_agent_firewall_proxy.state import Store
from coding_agent_firewall_proxy.supervisor import OllamaSupervisor
from test_ollama_models import LocalModel


def confirmation_explained(text):
    assert "probabilities" in text or "Operator settings require confirmation" in text


async def proxy_flow(root, reviewer, approved, rules, monkeypatch):
    call = Action(
        "call-one",
        "Bash",
        "function",
        {"command": "git status"},
        {"type": "tool_use", "id": "call-one", "name": "Bash", "input": {"command": "git status"}},
    )

    async def upstream(request):
        return httpx.Response(200, json=protocols.replacement("anthropic", "fixture", actions=[call]))

    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as provider:
        store = Store(root / "state.db")
        firewall = Firewall(provider, store=store, supervisor=reviewer, rules_path=rules)
        monkeypatch.setattr(upstream_http, "MOCK_UPSTREAM", False)
        monkeypatch.setattr(middleware.app.state, "firewall", firewall, raising=False)
        data = {
            "model": "fixture",
            "tools": [{"name": "Bash", "input_schema": {"type": "object"}}],
            "messages": [{"role": "user", "content": "Run git status exactly once."}],
        }
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=middleware.app), base_url="http://test"
            ) as client:
                response = await client.post("/v1/messages", json=data)
                assert response.status_code == 200, response.text
                pending = store.pending("default")
                if pending:
                    confirmation_explained(pending["question"])
                    assert protocols.extract("anthropic", response.content, False)[0] == []
                    data["messages"] += [
                        {"role": "assistant", "content": pending["question"]},
                        {"role": "user", "content": "Y" if approved else "N"},
                    ]
                    response = await client.post("/v1/messages", json=data)
                    assert response.status_code == 200, response.text
                assert len(protocols.extract("anthropic", response.content, False)[0]) == int(approved)
                assert store.pending("default") is None
                return store.history("default")
        finally:
            store.close()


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


@pytest.mark.parametrize("harness", ["claude_proxy", "codex", "opencode"])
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
            if harness == "claude_proxy":
                history = await proxy_flow(tmp_path, reviewer, approved, rules, monkeypatch)
            else:
                history = await native_flow(harness, tmp_path, reviewer, approved, rules)
            released = [event for event in history if event["kind"] == "release_attempted"]
            assert len(released) == int(approved)
            if released:
                assert released[0]["data"]["actions"][0]["arguments"] == {"command": "git status"}
            assert sum(r.url.path == "/api/chat" for r in fixture.requests) == (0 if bucket else 1)

    asyncio.run(run())
