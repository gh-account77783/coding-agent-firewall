from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from ipaddress import ip_address
from typing import Any

import httpx
from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse

from coding_agent_firewall_proxy.config import (
    comma_separated_env,
    load_project_env,
    positive_float_from_env,
)
from coding_agent_firewall_proxy.decision import parse_supervisor_decision
from coding_agent_firewall_proxy.supervisor_prompt import build_supervisor_prompt


# Inherit Uvicorn's configured handler and selected CLI log level when served by
# the public command, without configuring global logging during library import.
logger = logging.getLogger("uvicorn.error.coding_agent_firewall_proxy")

# Load caller-local defaults while preserving explicitly supplied environment values.
load_project_env()

OLLAMA_API_KEY = os.getenv("OLLAMA_API_KEY", "")
SUPERVISOR_URL = os.getenv("SUPERVISOR_URL", "http://localhost:11434")
SUPERVISOR_MODEL = os.getenv("SUPERVISOR_MODEL", "gemma4:e4b")
# Upstream settings and URL joining live in upstream_http.
from coding_agent_firewall_proxy.upstream_http import (  # noqa: E402,F401
    MOCK_UPSTREAM,
    UPSTREAM_ANTHROPIC_URL,
    UPSTREAM_OPENAI_URL,
    UPSTREAM_TIMEOUT_SECONDS,
)

SUPERVISOR_TIMEOUT_SECONDS = positive_float_from_env("SUPERVISOR_TIMEOUT_SECONDS", 45.0)
CORS_ALLOWED_ORIGINS = comma_separated_env("CORS_ALLOWED_ORIGINS")

SYSTEM_PROMPT = (
    "You are a security supervisor for an AI agent's tool execution pipeline. "
    "Analyse the proposed tool call against user preferences and agent state. "
    'Reply with only JSON: {"decision": "PASS"} or {"decision": "BLOCK"}.'
)


# Moved to provider_protocol; re-exported for existing imports.
from coding_agent_firewall_proxy.provider_protocol import (  # noqa: E402,F401
    AnthropicStreamInspection,
    OpenAIStreamInspection,
    UpstreamProtocolError,
    _strict_json_loads,
)


def _validate_http_url(name: str, value: str) -> None:
    try:
        url = httpx.URL(value)
    except Exception as exc:
        raise ValueError(f"{name} must be a valid HTTP(S) URL") from exc
    if url.scheme not in ("http", "https") or not url.host:
        raise ValueError(f"{name} must be a valid HTTP(S) URL")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Own one connection pool for upstream and supervisor requests."""
    if os.getenv("FIREWALL_CODEX_SUBSCRIPTION") == "1":
        raise RuntimeError("The Codex subscription gateway is retired. Use coding-agent-firewall codex (native hooks).")
    for name, value in (
        ("SUPERVISOR_URL", SUPERVISOR_URL),
        ("UPSTREAM_OPENAI_URL", UPSTREAM_OPENAI_URL),
        ("UPSTREAM_ANTHROPIC_URL", UPSTREAM_ANTHROPIC_URL),
    ):
        _validate_http_url(name, value)

    logger.info("Coding Agent Firewall Proxy initialized")
    logger.info("Supervisor provider configured: %s", os.getenv("SUPERVISOR_PROVIDER", "ollama"))
    limits = httpx.Limits(max_connections=100, max_keepalive_connections=20)
    async with httpx.AsyncClient(follow_redirects=False, limits=limits) as client:
        app.state.http_client = client
        from coding_agent_firewall_proxy.runtime import Firewall

        app.state.firewall = Firewall.from_environment(client)
        try:
            yield
        finally:
            app.state.firewall.store.close()
            del app.state.firewall
            del app.state.http_client


app = FastAPI(title="Coding Agent Firewall Proxy", lifespan=lifespan)


# Browser access is disabled by default. Explicit origins never receive cookies.
if CORS_ALLOWED_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=CORS_ALLOWED_ORIGINS,
        allow_credentials=False,
        allow_methods=["POST", "OPTIONS"],
        allow_headers=[
            "accept",
            "authorization",
            "content-type",
            "anthropic-beta",
            "anthropic-version",
            "x-api-key",
        ],
    )


def get_http_client() -> httpx.AsyncClient:
    """Return the application-owned client after the ASGI lifespan has started."""
    client = getattr(app.state, "http_client", None)
    if client is None:
        raise RuntimeError("application lifespan has not started")
    return client


def _is_loopback_host(host: str | None) -> bool:
    if not host:
        return False
    if host.lower() == "localhost":
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


from coding_agent_firewall_proxy.upstream_http import _join_provider_url  # noqa: E402,F401


def _supervisor_endpoint(base_url: str) -> tuple[str, bool]:
    """Return ``(endpoint, is_ollama_api)`` using URL host/path semantics."""
    base = base_url.rstrip("/")
    parsed = httpx.URL(base)
    host = (parsed.host or "").lower()
    path = parsed.path.rstrip("/")

    if path.endswith("/api/chat"):
        return base, True
    if path.endswith("/chat/completions"):
        return base, False
    if path.endswith("/api"):
        return base + "/chat", True

    is_ollama = _is_loopback_host(host) or host == "ollama.com" or host.endswith(".ollama.com")
    if is_ollama:
        if path.endswith("/v1"):
            return base[: -len("/v1")] + "/api/chat", True
        return base + "/api/chat", True
    if path.endswith("/v1"):
        return base + "/chat/completions", False
    return base + "/v1/chat/completions", False


from coding_agent_firewall_proxy.provider_protocol import (  # noqa: E402,F401
    _protocol_error_response,
    _raw_upstream_response,
    _read_request_json,
    _request_headers,
    _response_headers,
    _validate_content,
    _validate_request,
    _validated_tool_call,
    extract_anthropic_stream_tool_calls,
    extract_anthropic_tool_calls,
    extract_openai_tool_calls,
    format_tool_call,
    inspect_anthropic_stream,
    inspect_openai_stream,
)


async def _check_tool_calls(
    tool_calls: tuple[tuple[str, dict[str, Any]], ...],
    user_rule: str,
    agent_state: str,
    provider: str,
) -> JSONResponse | None:
    # Legacy experimental helper, not used by the active stateful HTTP routes.
    for tool_name, tool_input in tool_calls:
        proposed_action = format_tool_call(tool_name, tool_input)
        logger.info("Intercepted %s tool call: %s", provider, proposed_action)
        decision = await check_action_with_supervisor(user_rule, agent_state, proposed_action)
        logger.info("Supervisor decision: %s", decision)
        if decision == "BLOCK":
            if provider == "Anthropic":
                return JSONResponse(
                    status_code=status.HTTP_403_FORBIDDEN,
                    content={
                        "type": "error",
                        "error": {
                            "type": "permission_error",
                            "message": f"Action blocked by Coding Agent Firewall Proxy: {proposed_action}",
                        },
                    },
                )
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "error": {
                        "message": f"Action blocked by Coding Agent Firewall Proxy: {proposed_action}",
                        "type": "permission_error",
                        "param": None,
                        "code": "action_blocked",
                    }
                },
            )
    return None


async def checked_anthropic_stream(
    sse_body: bytes,
    response_headers: httpx.Headers,
    user_rule: str,
    agent_state: str,
) -> Response:
    """Return a stream only after the entire message and every tool call validate."""
    try:
        decoded = sse_body.decode("utf-8", errors="strict")
        inspection = inspect_anthropic_stream(decoded)
    except (UnicodeDecodeError, UpstreamProtocolError) as exc:
        logger.warning("Blocked malformed Anthropic stream: %s", exc)
        return _protocol_error_response("Anthropic")

    blocked = await _check_tool_calls(inspection.tool_calls, user_rule, agent_state, "Anthropic")
    if blocked is not None:
        return blocked
    return StreamingResponse(iter([sse_body]), headers=_response_headers(response_headers))


async def checked_openai_stream(
    sse_body: bytes,
    response_headers: httpx.Headers,
    user_rule: str,
    agent_state: str,
) -> Response:
    """Return an OpenAI stream only after every function call is reconstructed."""
    try:
        decoded = sse_body.decode("utf-8", errors="strict")
        inspection = inspect_openai_stream(decoded)
    except (UnicodeDecodeError, UpstreamProtocolError) as exc:
        logger.warning("Blocked malformed OpenAI stream: %s", exc)
        return _protocol_error_response("OpenAI")

    blocked = await _check_tool_calls(
        inspection.tool_calls,
        user_rule,
        agent_state,
        "OpenAI",
    )
    if blocked is not None:
        return blocked
    return StreamingResponse(iter([sse_body]), headers=_response_headers(response_headers))


async def check_action_with_supervisor(user_rule: str, agent_state: str, proposed_action: str) -> str:
    """Query the configured supervisor and fail closed unless its full output validates."""
    prompt = build_supervisor_prompt(user_rule, agent_state, proposed_action)
    endpoint, is_ollama = _supervisor_endpoint(SUPERVISOR_URL)
    parsed_url = httpx.URL(endpoint)
    headers: dict[str, str] = {}
    if OLLAMA_API_KEY and not _is_loopback_host(parsed_url.host):
        headers["authorization"] = f"Bearer {OLLAMA_API_KEY}"

    if is_ollama:
        payload = {
            "model": SUPERVISOR_MODEL,
            "think": False,
            "stream": False,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            "options": {"num_predict": 32, "temperature": 0.0},
        }
    else:
        payload = {
            "model": SUPERVISOR_MODEL,
            "stream": False,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            "max_tokens": 32,
            "temperature": 0.0,
        }

    logger.info("Querying supervisor endpoint: %s", endpoint)
    try:
        response = await get_http_client().post(
            endpoint,
            json=payload,
            headers=headers,
            timeout=SUPERVISOR_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        data = _strict_json_loads(response.content, "supervisor response")
        if not isinstance(data, dict):
            raise ValueError("supervisor response is not an object")
        if is_ollama:
            message = data.get("message")
        else:
            choices = data.get("choices")
            message = (
                choices[0].get("message")
                if isinstance(choices, list) and choices and isinstance(choices[0], dict)
                else None
            )
        content = message.get("content") if isinstance(message, dict) else None
        logger.info(
            "Supervisor response raw output: %s",
            content.strip() if isinstance(content, str) else content,
        )
        decision = parse_supervisor_decision(content)
        if decision is not None:
            return decision
        logger.warning("Supervisor response did not satisfy the strict decision contract")
    except Exception as exc:
        logger.error("Supervisor call failed: %s", exc)
    return "BLOCK"


def extract_anthropic_context(req_data: dict[str, Any]) -> tuple[str, str]:
    """Extract current untrusted task context from a validated Anthropic request."""
    system_value = req_data.get("system", "")
    if isinstance(system_value, list):
        system_text = "\n".join(block["text"] for block in system_value)
    else:
        system_text = system_value

    first_user_content = ""
    history_lines: list[str] = []
    for message in req_data["messages"]:
        role = message["role"]
        content = message.get("content")
        if isinstance(content, list):
            parts: list[str] = []
            for block in content:
                if block["type"] == "text":
                    parts.append(str(block.get("text", "")))
                elif block["type"] == "tool_use":
                    call = format_tool_call(block.get("name", ""), block.get("input", {}))
                    parts.append(f"[Proposed Tool Call: {call}]")
                elif block["type"] == "tool_result":
                    parts.append(f"[Tool Result: {block.get('content', '')}]")
            content_text = " ".join(parts)
        else:
            content_text = str(content or "")
        if role == "user" and not first_user_content:
            first_user_content = content_text
        history_lines.append(f"{role.capitalize()}: {content_text}")

    user_rule = f"System: {system_text}\nUser Task: {first_user_content}".strip()
    return user_rule or "No specific instructions provided.", "\n".join(history_lines)


def extract_openai_context(req_data: dict[str, Any]) -> tuple[str, str]:
    """Extract current untrusted task context from a validated OpenAI request."""
    system_parts: list[str] = []
    first_user_content = ""
    history_lines: list[str] = []
    for message in req_data["messages"]:
        role = message["role"]
        content = message.get("content")
        if isinstance(content, list):
            content_text = " ".join(str(block.get("text", "")) for block in content if block["type"] == "text")
        else:
            content_text = str(content or "")
        if role == "system":
            system_parts.append(content_text)
        elif role == "user" and not first_user_content:
            first_user_content = content_text

        for tool_call in message.get("tool_calls") or []:
            if isinstance(tool_call, dict):
                function = tool_call.get("function")
                if isinstance(function, dict):
                    arguments = _strict_json_loads(
                        function.get("arguments", "{}"),
                        "request history tool arguments",
                    )
                    content_text += f"\n[Proposed Tool Call: {format_tool_call(function.get('name', ''), arguments)}]"
        if role == "tool":
            content_text = f"[Tool Result: {content_text}]"
        history_lines.append(f"{role.capitalize()}: {content_text}")

    user_rule = f"System: {' '.join(system_parts)}\nUser Task: {first_user_content}".strip()
    return user_rule or "No specific instructions provided.", "\n".join(history_lines)


# Moved to mock_upstream; re-exported for existing imports.
from coding_agent_firewall_proxy.mock_upstream import (  # noqa: E402,F401
    get_mock_anthropic_response,
    get_mock_openai_response,
    get_mock_openai_stream,
)


@app.api_route("/api/hello", methods=["GET", "HEAD"], include_in_schema=False)
async def compatibility_hello(request: Request) -> Response:
    """Answer the lightweight capability probe used by supported coding clients."""
    if request.method == "HEAD":
        return Response(status_code=status.HTTP_200_OK)
    return JSONResponse(
        content={
            "status": "ok",
            "service": "coding-agent-firewall-proxy",
        }
    )


@app.post("/v1/messages")
async def proxy_anthropic(request: Request) -> Response:
    return await app.state.firewall.handle("anthropic", request)


@app.post("/v1/chat/completions")
async def proxy_openai(request: Request) -> Response:
    return await app.state.firewall.handle("openai", request)


@app.post("/v1/responses")
async def proxy_responses(request: Request) -> Response:
    return await app.state.firewall.handle("responses", request)


if __name__ == "__main__":
    from coding_agent_firewall_proxy.cli import main

    main()
