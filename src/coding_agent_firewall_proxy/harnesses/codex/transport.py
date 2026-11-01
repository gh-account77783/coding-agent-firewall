"""Native subscription gateway. Codex owns credentials; this adapter never loads them."""
from __future__ import annotations

import asyncio
import hmac
import os
import ssl

from fastapi import HTTPException
from fastapi.responses import Response

from ...contracts import FirewallError, digest, loads
from ...upstream_http import buffered_request

UPSTREAM = "https://chatgpt.com/backend-api/codex"
PREFIX = "/backend-api/codex"
KEY_HEADER = "x-firewall-key"
KEY_ENV = "FIREWALL_CODEX_RUN_KEY"
PROVIDER = "coding_agent_firewall"
ROUTES = {PREFIX + "/responses", PREFIX + "/models", "/firewall/status"}
FORWARDED_HEADERS = {
    "authorization", "chatgpt-account-id", "accept", "content-type", "user-agent",
    "originator", "session-id", "thread-id", "x-client-request-id",
    "x-codex-turn-metadata", "x-codex-beta-features", "x-codex-window-id",
    "x-openai-internal-codex-responses-lite", "openai-beta",
}


def tls_context():
    """Honor native corporate CA precedence without disabling verification."""
    context = ssl.create_default_context()
    bundle = os.getenv("CODEX_CA_CERTIFICATE") or os.getenv("SSL_CERT_FILE")
    if bundle:
        context.load_verify_locations(cafile=bundle)
    return context


class SubscriptionTransport:
    def __init__(self, key: str):
        if len(key) < 32:
            raise ValueError("Subscription gateway requires an ephemeral local run key.")
        self.key = key
        self.requests = 0
        self.completed = 0

    @classmethod
    def from_environment(cls):
        return cls(os.getenv(KEY_ENV, "")) if os.getenv("FIREWALL_CODEX_SUBSCRIPTION") == "1" else None

    def accepts(self, request):
        return hmac.compare_digest(request.headers.get(KEY_HEADER, "").encode(), self.key.encode())

    def headers(self, request):
        if not request.headers.get("authorization", "").startswith("Bearer "):
            raise HTTPException(401, "Native Codex subscription login is required. Run codex login.")
        # Never forward the local key, cookies, Host, or arbitrary client headers.
        return {k: v for k, v in request.headers.items() if k.lower() in FORWARDED_HEADERS}

    def bind(self, store, session, request):
        native = request.headers.get("thread-id") or request.headers.get("session-id")
        if not native:
            raise FirewallError("Codex did not supply a native conversation ID; no tools released.")
        store.bind_harness(session, "codex", native)
        account = digest(request.headers.get("chatgpt-account-id", ""))
        previous = next((e["data"] for e in store.history(session) if e["kind"] == "codex_account_binding"), None)
        current = {"account_hash": account}
        if previous is not None and current != previous:
            raise FirewallError("Codex account/workspace changed. Start a new firewall conversation.")
        if previous is None:
            store.event(session, "codex_account_binding", current)

    def is_guardian(self, data, request, store):
        """Recognize native review metadata, never a model name or prompt alone.

        This lane returns text only and cannot authorize/release firewall calls.
        General delegated agents remain outside the single-conversation scope.
        """
        raw = request.headers.get("x-codex-turn-metadata", "")
        if not raw or len(raw) > 16384 or data.get("tools"):
            return False
        try:
            meta = loads(raw)
        except FirewallError:
            return False
        client = data.get("client_metadata", {})
        if not isinstance(meta, dict) or not isinstance(client, dict):
            return False
        if not (meta.get("thread_source") == "guardian_review" and meta.get("subagent_kind") == "guardian"
                and meta.get("turn_trigger") == "guardian_review" and client.get("x-openai-subagent") == "guardian"
                and meta.get("thread_id") == request.headers.get("thread-id")
                and meta.get("parent_thread_id") == request.headers.get("session-id")
                and client.get("x-codex-parent-thread-id") == meta.get("parent_thread_id")
                and client.get("x-codex-turn-metadata", raw) == raw):
            return False
        history = store.history(store.selected)
        binding = next((e["data"] for e in history if e["kind"] == "harness_binding"), {})
        account = next((e["data"] for e in history if e["kind"] == "codex_account_binding"), {})
        return (binding.get("harness") == "codex" and binding.get("native_session") == meta.get("parent_thread_id")
                and account.get("account_hash") == digest(request.headers.get("chatgpt-account-id", "")))

    async def responses(self, client, data, request, timeout):
        self.requests += 1
        result = await buffered_request(client, "POST", UPSTREAM + "/responses", json=data,
                                        headers=self.headers(request), timeout=timeout,
                                        params=list(request.query_params.multi_items()))
        if 200 <= result[2] < 300:
            self.completed += 1
        return result

    async def models(self, client, request, timeout):
        try:
            raw, headers, status = await asyncio.wait_for(buffered_request(
                client, "GET", UPSTREAM + "/models", headers=self.headers(request),
                params=list(request.query_params.multi_items()), timeout=timeout), timeout)
        except asyncio.TimeoutError as exc:
            raise HTTPException(504, "Codex model catalog exceeded the response deadline.") from exc
        except FirewallError as exc:
            raise HTTPException(502, str(exc)) from exc
        return Response(raw, status_code=status, headers=headers)
