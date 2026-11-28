"""Retired profiles must not silently lose their former client checks."""

import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest
from starlette.requests import Request

from coding_agent_firewall_proxy.contracts import FirewallError
from coding_agent_firewall_proxy.runtime import Firewall
from coding_agent_firewall_proxy.state import Store


@pytest.mark.parametrize("provider", ["openai", "responses", "anthropic"])
def test_old_native_header_refused_before_any_upstream_or_ingestion(tmp_path, provider):
    async def run():
        store = Store(tmp_path / "journal.sqlite3")
        reviewer = type("Reviewer", (), {"deployment": {}, "review": AsyncMock()})()
        async with httpx.AsyncClient() as client:
            firewall = Firewall(client, store=store, supervisor=reviewer)
            firewall.upstream = AsyncMock()
            request = Request({"type": "http", "headers": [(b"x-opencode-session-id", b"old-root")]})
            try:
                with pytest.raises(FirewallError, match="retired"):
                    await firewall.turn(provider, {"model": "fixture"}, request)
                firewall.upstream.assert_not_awaited()
                reviewer.review.assert_not_awaited()
                assert store.history("default") == []
            finally:
                store.close()

    asyncio.run(run())
