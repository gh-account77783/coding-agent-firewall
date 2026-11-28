"""Upstream provider settings and bounded buffering for inference and metadata."""

from __future__ import annotations

import os

import httpx
from fastapi import HTTPException

from .config import load_project_env, positive_float_from_env
from .contracts import FirewallError, MAX_BODY
from .provider_protocol import _response_headers

# Caller-local defaults never replace explicitly supplied environment values.
load_project_env()

UPSTREAM_OPENAI_URL = os.getenv("UPSTREAM_OPENAI_URL", "http://localhost:11434")
UPSTREAM_ANTHROPIC_URL = os.getenv("UPSTREAM_ANTHROPIC_URL", "https://api.anthropic.com")
MOCK_UPSTREAM = os.getenv("MOCK_UPSTREAM", "False").lower() in ("true", "1", "yes")
UPSTREAM_TIMEOUT_SECONDS = positive_float_from_env("UPSTREAM_TIMEOUT_SECONDS", 120.0)


def _join_provider_url(base_url: str, path: str) -> str:
    """Join a provider base URL without accidentally duplicating ``/v1``."""
    base = base_url.rstrip("/")
    if base.endswith("/v1") and path.startswith("/v1/"):
        return base + path[len("/v1") :]
    return base + path


async def buffered_request(client, method, url, *, headers, params=(), timeout=120, json=None, limit=MAX_BODY):
    kwargs = {"headers": headers, "params": params, "timeout": timeout}
    if json is not None:
        kwargs["json"] = json
    try:
        async with client.stream(method, url, **kwargs) as response:
            chunks, length = [], 0
            async for chunk in response.aiter_bytes():
                length += len(chunk)
                if length > limit:
                    raise FirewallError("Upstream response exceeds the 16 MiB buffer limit.")
                chunks.append(chunk)
            return b"".join(chunks), _response_headers(response.headers), response.status_code
    except httpx.HTTPError as exc:
        # Provider/client exceptions may contain credential-bearing URLs/headers.
        raise HTTPException(502, "Upstream request failed; no tool calls released.") from exc
