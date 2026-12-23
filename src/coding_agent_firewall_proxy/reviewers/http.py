"""Bounded JSON transport shared by local and hosted reviewer backends."""

import re

from ..contracts import loads

# How Ollama says that a model does not fit; its text is never shown.
NO_MEMORY = re.compile(
    rb"out[- ]of[- ]memory|requires [^\"]{0,80}(?:available|memory)|unable to allocate", re.IGNORECASE
)
# With very little memory Ollama does not get that far: the process that loads the model ends.
NOT_LOADED = re.compile(
    rb"process has terminated|runner (?:process )?(?:has )?(?:terminated|exited|crashed)|(?:error|failed|unable) (?:to )?load(?:ing)? "
    rb"(?:the )?model|model (?:runner )?(?:failed|has unexpectedly stopped)",
    re.IGNORECASE,
)


class ModelNotLoaded(ValueError):
    """Ollama could not load the model and does not say why; nearly always too little free memory."""


class ModelTooLarge(ValueError):
    """The model could not be loaded, because this computer has too little free memory for it."""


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
        if response.is_server_error:
            start = b""
            async for chunk in response.aiter_bytes():
                start += chunk
                if len(start) > 16 * 1024:
                    break
            if NO_MEMORY.search(start):
                raise ModelTooLarge
            if NOT_LOADED.search(start):
                raise ModelNotLoaded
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
