"""Focused subscription gateway boundaries; all credentials are synthetic."""
import asyncio
import json
from unittest.mock import patch

import httpx
import pytest

from coding_agent_firewall_proxy import middleware, protocols
from coding_agent_firewall_proxy.contracts import FirewallError, Review
from coding_agent_firewall_proxy.harnesses.codex.transport import (
    KEY_HEADER, PREFIX, UPSTREAM, SubscriptionTransport,
)
from coding_agent_firewall_proxy.runtime import Firewall
from coding_agent_firewall_proxy.state import Store

KEY = "synthetic-local-key-01234567890123456789"
HEADERS = {KEY_HEADER: KEY, "authorization": "Bearer synthetic-native-token", "chatgpt-account-id": "synthetic-account",
           "thread-id": "native-one", "session-id": "native-one"}


class AskReviewer:
    deployment = {"verified": False}

    async def review(self, messages):
        return Review(None, "Synthetic reviewer requires confirmation.")


def test_auth_gate_models_and_exact_route(tmp_path):
    async def scenario():
        seen = []
        def upstream(request):
            seen.append(request)
            return httpx.Response(200, json={"models": []})
        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            store = Store(tmp_path / "journal.sqlite3")
            fw = Firewall(client, store=store, supervisor=AskReviewer())
            fw.subscription = SubscriptionTransport(KEY)
            with patch.object(middleware.app.state, "http_client", client, create=True), \
                 patch.object(middleware.app.state, "firewall", fw, create=True), \
                 patch.object(middleware.app.state, "codex_transport", fw.subscription, create=True):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=middleware.app), base_url="http://local") as caller:
                    assert (await caller.get(PREFIX + "/models")).status_code == 401
                    assert (await caller.post("/v1/responses", headers=HEADERS, json={})).status_code == 404
                    assert (await caller.get(PREFIX + "/models", headers={KEY_HEADER: KEY})).status_code == 401
                    headers = {**HEADERS, "cookie": "do-not-forward", "x-other-secret": "do-not-forward"}
                    response = await caller.get(PREFIX + "/models?client_version=0.164.0", headers=headers)
                    assert response.json() == {"models": []}
            assert len(seen) == 1
            assert str(seen[0].url) == UPSTREAM + "/models?client_version=0.164.0"
            assert seen[0].headers["authorization"] == HEADERS["authorization"]
            assert seen[0].headers["chatgpt-account-id"] == "synthetic-account"
            assert KEY_HEADER not in seen[0].headers and "cookie" not in seen[0].headers
            assert "x-other-secret" not in seen[0].headers
            assert store.history(store.selected) == []  # Catalog is not a user turn.
            store.close()
    asyncio.run(scenario())


def test_native_custom_ca_precedence(monkeypatch):
    from coding_agent_firewall_proxy.harnesses.codex.transport import tls_context
    monkeypatch.setenv("CODEX_CA_CERTIFICATE", "native-bundle.pem")
    monkeypatch.setenv("SSL_CERT_FILE", "fallback-bundle.pem")
    with patch("ssl.create_default_context") as create:
        context = tls_context()
        assert context is create.return_value
        context.load_verify_locations.assert_called_once_with(cafile="native-bundle.pem")


@pytest.mark.parametrize("answer,released", [("Y", True), ("N", False)])
def test_native_approval_and_session_binding(tmp_path, answer, released):
    async def scenario():
        seen = []
        wire = {"type": "function_call", "id": "item_fixture", "call_id": "call_fixture", "name": "exec_command",
                "arguments": json.dumps({"cmd": "Get-Content fixture.txt"}), "status": "completed"}
        document = protocols.replacement("responses", "fixture-model")
        document["output"] = [wire]
        def upstream(request):
            seen.append(request)
            return httpx.Response(200, content=protocols.render("responses", document, True), headers={"content-type": "text/event-stream"})
        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            store = Store(tmp_path / "journal.sqlite3")
            fw = Firewall(client, store=store, supervisor=AskReviewer())
            fw.subscription = SubscriptionTransport(KEY)
            with patch.object(middleware.app.state, "firewall", fw, create=True), \
                 patch.object(middleware.app.state, "codex_transport", fw.subscription, create=True):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=middleware.app), base_url="http://local") as caller:
                    body = {"model": "fixture-model", "input": [{"role": "user", "content": "Read the fixture."}], "stream": True}
                    response = await caller.post(PREFIX + "/responses", headers=HEADERS, json=body)
                    assert response.status_code == 200
                    _, saved = protocols.extract("responses", response.content, True)
                    pending = store.pending(store.selected)
                    assert pending is not None
                    assert not any(e["kind"] == "release_attempted" for e in store.history(store.selected))
                    body["input"] += saved["output"] + [{"role": "user", "content": answer}]
                    response = await caller.post(PREFIX + "/responses", headers=HEADERS, json=body)
                    calls, _ = protocols.extract("responses", response.content, True)
                    assert bool(calls) == released
                    assert len(seen) == 1  # Y/N releases/cancels saved calls without coding-model inference.
                    mismatch = {**body, "input": body["input"] + [{"role": "user", "content": "Next task"}]}
                    bad = await caller.post(PREFIX + "/responses", headers={**HEADERS, "thread-id": "another-thread"}, json=mismatch)
                    assert bad.status_code == 409
                    bad = await caller.post(PREFIX + "/responses", headers={**HEADERS, "chatgpt-account-id": "another-account"}, json=mismatch)
                    assert bad.status_code == 409
            assert str(seen[0].url) == UPSTREAM + "/responses"
            audit = json.dumps(store.history(store.selected))
            assert "synthetic-native-token" not in audit and "synthetic-account" not in audit
            assert KEY not in audit
            store.close()
    asyncio.run(scenario())


def test_code_mode_is_arbitrary_execution_without_nested_rule_inference():
    from coding_agent_firewall_proxy.contracts import Action
    from coding_agent_firewall_proxy.tool_effects import contract_for
    source = 'await tools.exec_command({cmd:"Get-Content fixture.txt"})'
    native = Action("cell1", "exec", "custom", source, {})
    assert contract_for(native, {})["capability"] == "execute"
    assert contract_for(Action("cell2", "other.exec", "custom", source, {}), {})["capability"] == "unknown"
    assert contract_for(Action("cell3", "exec", "function", {"cmd": "read"}, {}), {})["capability"] == "unknown"


def test_guardian_lane_is_parent_bound_text_only(tmp_path):
    async def scenario():
        seen = []
        content = protocols.replacement("responses", "fixture-model", text='{"outcome":"allow"}')
        def upstream(request):
            seen.append(request)
            return httpx.Response(200, content=protocols.render("responses", content, True))
        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            store = Store(tmp_path / "journal.sqlite3")
            fw = Firewall(client, store=store, supervisor=AskReviewer())
            fw.subscription = SubscriptionTransport(KEY)
            with store.transaction():
                from starlette.requests import Request
                native = Request({"type": "http", "headers": [(k.encode(), v.encode()) for k, v in HEADERS.items()]})
                fw.subscription.bind(store, store.selected, native)
            before = store.history(store.selected)
            meta = {"thread_source": "guardian_review", "subagent_kind": "guardian", "turn_trigger": "guardian_review",
                    "thread_id": "guardian-one", "parent_thread_id": "native-one"}
            raw = json.dumps(meta)
            headers = {**HEADERS, "thread-id": "guardian-one", "x-codex-turn-metadata": raw}
            body = {"model": "fixture-model", "stream": True, "input": [{"role": "user", "content": "Native safety evidence"}],
                    "client_metadata": {"x-openai-subagent": "guardian", "x-codex-parent-thread-id": "native-one",
                                        "x-codex-turn-metadata": raw}}
            with patch.object(middleware.app.state, "firewall", fw, create=True), \
                 patch.object(middleware.app.state, "codex_transport", fw.subscription, create=True):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=middleware.app), base_url="http://local") as caller:
                    response = await caller.post(PREFIX + "/responses", headers=headers, json=body)
                    assert response.status_code == 200
                    assert store.history(store.selected) == before
                    # Even an authenticated native reviewer cannot release a tool.
                    content["output"] = [{"type": "function_call", "name": "exec_command", "call_id": "not-released",
                                          "arguments": '{"cmd":"write"}', "status": "completed"}]
                    response = await caller.post(PREFIX + "/responses", headers=headers, json=body)
                    assert response.status_code == 502
                    assert store.history(store.selected) == before
                    # A general subagent cannot inherit the reviewer lane.
                    body["client_metadata"]["x-openai-subagent"] = "general-purpose"
                    response = await caller.post(PREFIX + "/responses", headers=headers, json=body)
                    assert response.status_code == 409
                    assert len(seen) == 2
            store.close()
    asyncio.run(scenario())
