"""Bounded JSON transport shared by local and hosted reviewer backends."""

from ..contracts import loads

# For every httpx client: HTTP_PROXY and similar settings do not apply to this computer, so a session checked by a
# local model is never handed to a proxy. Online services still use the proxy the user configured.
DIRECT = {"all://127.0.0.1": None, "all://localhost": None, "all://[::1]": None}


async def read_json(client, method, url, *, limit, timeout, payload=None, headers=None):
    async with client.stream(
        method,
        url,
        json=payload,
        headers={"Accept-Encoding": "identity", **(headers or {})},
        timeout=timeout,
        follow_redirects=False,
        auth=None,
    ) as response:
        response.raise_for_status()
        if response.headers.get("content-encoding", "identity").strip().lower() != "identity":
            raise ValueError("Compressed supervisor responses are unsupported.")
        declared = response.headers.get("content-length")
        if declared is not None and (int(declared) < 0 or int(declared) > limit):
            raise ValueError("Supervisor response exceeds its body limit.")
        chunks, size = [], 0
        async for chunk in response.aiter_bytes():
            size += len(chunk)
            if size > limit:
                raise ValueError("Supervisor response exceeds its body limit.")
            chunks.append(chunk)
    data = loads(b"".join(chunks))
    if not isinstance(data, dict):
        raise ValueError("Supervisor response must be a JSON object.")
    return data


def safe_route(path):
    return next(
        (
            route
            for route in ("/api/version", "/api/tags", "/api/show", "/api/chat", "/chat/completions", "/v1/messages")
            if path.endswith(route)
        ),
        "other",
    )
