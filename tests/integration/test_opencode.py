"""Focused native-profile checks; shared enforcement is not duplicated."""
import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import httpx
import pytest

from coding_agent_firewall_proxy import middleware, protocols
from coding_agent_firewall_proxy.contracts import Action, Review
from coding_agent_firewall_proxy.rules import DEFAULT_RULES, Policy
from coding_agent_firewall_proxy.runtime import Firewall
from coding_agent_firewall_proxy.state import Store


@asynccontextmanager
async def endpoint(tmp_path, monkeypatch, name="read", stream=False, allow=False):
    action = Action("call_fixture", name, "function", {"filePath": "fixture.txt"},
                    {"id": "call_fixture", "type": "function", "function": {
                        "name": name, "arguments": '{"filePath":"fixture.txt"}'}})
    async def upstream(request):
        return httpx.Response(200, content=protocols.render("openai",
            protocols.replacement("openai", "fixture", actions=[action]), stream))
    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as provider:
        store = Store(tmp_path / "state.db")
        reviewer = type("Reviewer", (), {"deployment": {}, "review": AsyncMock(
            return_value=Review("BLOCK", "Fixture review"))})()
        firewall = Firewall(provider, store=store, supervisor=reviewer)
        rules = {**DEFAULT_RULES, "allow": [{"tool": name, "kind": "function"}] if allow else []}
        monkeypatch.setattr(firewall, "policy", lambda: Policy(rules, "", "fixture"))
        monkeypatch.setattr(middleware, "MOCK_UPSTREAM", False)
        monkeypatch.setattr(middleware.app.state, "firewall", firewall, raising=False)
        data = {"model": "fixture", "stream": stream, "messages": [{"role": "user", "content": "Read fixture.txt"}],
                "tools": [{"type": "function", "function": {"name": "read", "parameters": {"type": "object"}}}]}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=middleware.app), base_url="http://fixture") as client:
            try:
                yield client, store, reviewer, data
            finally:
                store.close()


@pytest.mark.parametrize("name", ["read", "Read", "undeclared"])
@pytest.mark.parametrize("stream", [False, True])
def test_exact_declared_identity_precedes_allow(tmp_path, monkeypatch, name, stream):
    async def run():
        async with endpoint(tmp_path, monkeypatch, name, stream, allow=True) as (client, store, reviewer, data):
            response = await client.post("/v1/chat/completions", headers={"x-opencode-session-id": "root"}, json=data)
            assert response.status_code == (200 if name == "read" else 409)
            assert bool([e for e in store.history("default") if e["kind"] == "release_attempted"]) == (name == "read")
            reviewer.review.assert_not_awaited()
    asyncio.run(run())


@pytest.mark.parametrize("answer", ["Y", "N"])
def test_saved_approval_and_consumed_answer(tmp_path, monkeypatch, answer):
    async def run():
        async with endpoint(tmp_path, monkeypatch) as (client, store, reviewer, data):
            headers = {"x-opencode-session-id": "root"}
            response = await client.post("/v1/chat/completions", headers=headers, json=data)
            assert response.status_code == 200
            pending = store.pending("default")
            data["messages"] += [{"role": "assistant", "content": pending["question"]}, {"role": "user", "content": answer}]
            response = await client.post("/v1/chat/completions", headers=headers, json=data)
            assert response.status_code == 200
            actions, _ = protocols.extract("openai", response.content, False)
            assert len(actions) == (1 if answer == "Y" else 0)
            if actions:
                assert actions[0].record() == pending["actions"][0]
            assert store.pending("default") is None
            reviewer.review.assert_awaited_once()
            response = await client.post("/v1/chat/completions", headers=headers, json=data)
            assert response.status_code == 409
    asyncio.run(run())


def test_root_binding_and_child_rejection(tmp_path, monkeypatch):
    async def run():
        async with endpoint(tmp_path, monkeypatch) as (client, store, reviewer, data):
            assert (await client.post("/v1/chat/completions", headers={"x-opencode-session-id": "root"}, json=data)).status_code == 200
            for headers in ({"x-opencode-session-id": "other"},
                            {"x-opencode-session-id": "root", "x-opencode-parent-session-id": "parent"},
                            {"x-opencode-session-id": "root", "x-parent-session-id": "parent"}):
                assert (await client.post("/v1/chat/completions", headers=headers, json=data)).status_code == 409
            assert store.pending("default") is not None
            reviewer.review.assert_awaited_once()
    asyncio.run(run())
