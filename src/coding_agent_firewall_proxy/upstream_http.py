"""Bounded upstream buffering shared by inference and metadata transports."""
from __future__ import annotations

import httpx
from fastapi import HTTPException

from .contracts import FirewallError, MAX_BODY


async def buffered_request(client, method, url, *, headers, params=(), timeout=120, json=None, limit=MAX_BODY):
    from .middleware import _response_headers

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
