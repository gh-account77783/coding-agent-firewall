"""Strict provider request validation, header policy and response/stream parsing.

Shared by the HTTP app (``middleware``) and the stateful runtime. Nothing here
imports the app or runtime, so these modules form no import cycle.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any

import httpx
from fastapi import HTTPException, Request, status
from fastapi.responses import JSONResponse, Response


class UpstreamProtocolError(ValueError):
    """The upstream response could not be safely interpreted."""


@dataclass(frozen=True)
class AnthropicStreamInspection:
    tool_calls: tuple[tuple[str, dict[str, Any]], ...]
    stop_reason: str


@dataclass(frozen=True)
class OpenAIStreamInspection:
    tool_calls: tuple[tuple[str, dict[str, Any]], ...]
    finish_reasons: tuple[tuple[int, str], ...]


def _strict_json_loads(value: str | bytes, label: str) -> Any:
    """Parse JSON while rejecting duplicate keys and non-finite numbers."""
    def reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, item in pairs:
            if key in result:
                raise UpstreamProtocolError(f"{label} contains duplicate JSON keys")
            result[key] = item
        return result

    def reject_constant(_: str) -> None:
        raise UpstreamProtocolError(f"{label} contains a non-finite number")

    try:
        parsed = json.loads(
            value,
            object_pairs_hook=reject_duplicate_keys,
            parse_constant=reject_constant,
        )
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise UpstreamProtocolError(f"{label} is not valid JSON") from exc

    def reject_non_finite_numbers(item: Any) -> None:
        if isinstance(item, float) and not math.isfinite(item):
            raise UpstreamProtocolError(f"{label} contains a non-finite number")
        if isinstance(item, dict):
            for child in item.values():
                reject_non_finite_numbers(child)
        elif isinstance(item, list):
            for child in item:
                reject_non_finite_numbers(child)

    reject_non_finite_numbers(parsed)
    return parsed


def _request_headers(request: Request, provider: str) -> dict[str, str]:
    common = {"accept", "authorization", "content-type", "user-agent"}
    provider_headers = {
        "anthropic": {"anthropic-beta", "anthropic-version", "x-api-key"},
        "openai": {"idempotency-key", "openai-organization", "openai-project"},
    }[provider]
    allowed = common | provider_headers
    return {name: value for name, value in request.headers.items() if name.lower() in allowed}


def _response_headers(headers: httpx.Headers) -> dict[str, str]:
    """Preserve useful end-to-end metadata while omitting framing headers."""
    exact = {"content-type", "request-id", "retry-after", "x-request-id"}
    prefixes = ("anthropic-ratelimit-", "openai-", "x-ratelimit-")
    return {
        name: value
        for name, value in headers.items()
        if name.lower() in exact or name.lower().startswith(prefixes)
    }


def _raw_upstream_response(response: httpx.Response) -> Response:
    return Response(
        content=response.content,
        status_code=response.status_code,
        headers=_response_headers(response.headers),
    )


def _protocol_error_response(provider: str) -> JSONResponse:
    message = f"Upstream {provider} response failed security validation."
    if provider == "Anthropic":
        return JSONResponse(
            status_code=status.HTTP_502_BAD_GATEWAY,
            content={"type": "error", "error": {"type": "api_error", "message": message}},
        )
    return JSONResponse(
        status_code=status.HTTP_502_BAD_GATEWAY,
        content={"error": {"message": message, "type": "upstream_protocol_error"}},
    )


async def _read_request_json(request: Request) -> dict[str, Any]:
    from coding_agent_firewall_proxy.contracts import MAX_BODY
    chunks = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY:
            raise HTTPException(status_code=413, detail="Request exceeds the 16 MiB limit.")
        chunks.append(chunk)
    try:
        value = _strict_json_loads(b"".join(chunks), "request body")
    except (UpstreamProtocolError, RecursionError) as exc:
        raise HTTPException(status_code=400, detail="Request body must be valid JSON.") from exc
    if not isinstance(value, dict):
        raise HTTPException(status_code=400, detail="Request body must be a JSON object.")
    return value


def _validate_content(content: Any, field: str) -> None:
    if content is None or isinstance(content, str):
        return
    if not isinstance(content, list):
        raise HTTPException(status_code=400, detail=f"{field} must be text, null, or a list of blocks.")
    for block in content:
        if not isinstance(block, dict) or not isinstance(block.get("type"), str):
            raise HTTPException(status_code=400, detail=f"Every {field} block must have a string type.")


def _validate_request(req_data: dict[str, Any], provider: str) -> None:
    stream = req_data.get("stream", False)
    if not isinstance(stream, bool):
        raise HTTPException(status_code=400, detail="stream must be a boolean.")

    model = req_data.get("model")
    if not isinstance(model, str) or not model.strip():
        raise HTTPException(status_code=400, detail="model must be a non-empty string.")

    messages = req_data.get("messages")
    if not isinstance(messages, list):
        raise HTTPException(status_code=400, detail="messages must be a list.")
    for index, message in enumerate(messages):
        if not isinstance(message, dict):
            raise HTTPException(status_code=400, detail=f"messages[{index}] must be an object.")
        role = message.get("role")
        if not isinstance(role, str) or not role.strip():
            raise HTTPException(status_code=400, detail=f"messages[{index}].role must be a non-empty string.")
        content = message.get("content")
        _validate_content(content, f"messages[{index}].content")
        tool_calls = message.get("tool_calls")
        if tool_calls is not None and not isinstance(tool_calls, list):
            raise HTTPException(status_code=400, detail=f"messages[{index}].tool_calls must be a list.")
        if provider == "openai" and tool_calls:
            for call_index, tool_call in enumerate(tool_calls):
                field = f"messages[{index}].tool_calls[{call_index}]"
                if not isinstance(tool_call, dict) or tool_call.get("type") != "function":
                    raise HTTPException(status_code=400, detail=f"{field} must be a function call.")
                function = tool_call.get("function")
                if not isinstance(function, dict):
                    raise HTTPException(status_code=400, detail=f"{field}.function must be an object.")
                if not isinstance(function.get("name"), str) or not function["name"].strip():
                    raise HTTPException(status_code=400, detail=f"{field}.function.name must be non-empty.")
                if not isinstance(function.get("arguments"), str):
                    raise HTTPException(status_code=400, detail=f"{field}.function.arguments must be a string.")
                try:
                    arguments = _strict_json_loads(
                        function["arguments"],
                        f"{field}.function.arguments",
                    )
                except UpstreamProtocolError as exc:
                    raise HTTPException(
                        status_code=400,
                        detail=f"{field}.function.arguments must be valid JSON.",
                    ) from exc
                if not isinstance(arguments, dict):
                    raise HTTPException(
                        status_code=400,
                        detail=f"{field}.function.arguments must encode an object.",
                    )
        if provider == "anthropic" and isinstance(content, list):
            for block_index, block in enumerate(content):
                if block["type"] == "tool_use":
                    field = f"messages[{index}].content[{block_index}]"
                    if not isinstance(block.get("name"), str) or not block["name"].strip():
                        raise HTTPException(status_code=400, detail=f"{field}.name must be non-empty.")
                    if not isinstance(block.get("input"), dict):
                        raise HTTPException(status_code=400, detail=f"{field}.input must be an object.")

    if provider == "anthropic":
        system = req_data.get("system", "")
        if not isinstance(system, (str, list)):
            raise HTTPException(status_code=400, detail="system must be text or a list of blocks.")
        if isinstance(system, list):
            for block in system:
                if (
                    not isinstance(block, dict)
                    or block.get("type") != "text"
                    or not isinstance(block.get("text"), str)
                ):
                    raise HTTPException(status_code=400, detail="Every system block must be a text block.")


def format_tool_call(name: str, arguments: Any) -> str:
    """Format a validated tool name and argument object for the current guard."""
    if isinstance(arguments, dict):
        args_str = ", ".join(f"{key}={value!r}" for key, value in arguments.items())
    elif isinstance(arguments, list):
        args_str = ", ".join(repr(value) for value in arguments)
    else:
        args_str = repr(arguments)
    return f"{name}({args_str})"


def _validated_tool_call(name: Any, arguments: Any, field: str) -> tuple[str, dict[str, Any]]:
    if not isinstance(name, str) or not name.strip():
        raise UpstreamProtocolError(f"{field} has no valid tool name")
    if not isinstance(arguments, dict):
        raise UpstreamProtocolError(f"{field} arguments must be a JSON object")
    return name, arguments


def extract_anthropic_tool_calls(response: Any) -> tuple[tuple[str, dict[str, Any]], ...]:
    """Validate a complete Anthropic message and return every client tool call."""
    if not isinstance(response, dict):
        raise UpstreamProtocolError("Anthropic response must be an object")
    content = response.get("content")
    if not isinstance(content, list):
        raise UpstreamProtocolError("Anthropic response content must be a list")
    stop_reason = response.get("stop_reason")
    if stop_reason is not None and not isinstance(stop_reason, str):
        raise UpstreamProtocolError("Anthropic stop_reason must be a string or null")

    calls: list[tuple[str, dict[str, Any]]] = []
    for index, block in enumerate(content):
        if not isinstance(block, dict) or not isinstance(block.get("type"), str):
            raise UpstreamProtocolError(f"Anthropic content[{index}] is malformed")
        if block["type"] == "tool_use":
            if not isinstance(block.get("id"), str) or not block["id"]:
                raise UpstreamProtocolError(f"Anthropic content[{index}] has no tool id")
            calls.append(_validated_tool_call(block.get("name"), block.get("input"), f"content[{index}]"))

    if stop_reason == "tool_use" and not calls:
        raise UpstreamProtocolError("Anthropic declared tool use without a valid tool call")
    if calls and stop_reason != "tool_use":
        raise UpstreamProtocolError("Anthropic returned a tool call without tool_use stop_reason")
    return tuple(calls)


def extract_openai_tool_calls(response: Any) -> tuple[tuple[str, dict[str, Any]], ...]:
    """Validate a complete OpenAI chat completion and return every function call."""
    if not isinstance(response, dict):
        raise UpstreamProtocolError("OpenAI response must be an object")
    choices = response.get("choices")
    if not isinstance(choices, list) or not choices:
        raise UpstreamProtocolError("OpenAI response choices must be a non-empty list")

    calls: list[tuple[str, dict[str, Any]]] = []
    for choice_index, choice in enumerate(choices):
        if not isinstance(choice, dict):
            raise UpstreamProtocolError(f"OpenAI choice[{choice_index}] is malformed")
        message = choice.get("message")
        if not isinstance(message, dict):
            raise UpstreamProtocolError(f"OpenAI choice[{choice_index}].message is malformed")
        if message.get("function_call") is not None:
            raise UpstreamProtocolError("Legacy OpenAI function_call responses are not supported")

        tool_calls = message.get("tool_calls", [])
        if tool_calls is None:
            tool_calls = []
        if not isinstance(tool_calls, list):
            raise UpstreamProtocolError(f"OpenAI choice[{choice_index}].tool_calls is malformed")

        choice_calls: list[tuple[str, dict[str, Any]]] = []
        for call_index, tool_call in enumerate(tool_calls):
            field = f"choices[{choice_index}].tool_calls[{call_index}]"
            if not isinstance(tool_call, dict) or tool_call.get("type") != "function":
                raise UpstreamProtocolError(f"{field} is not a supported function call")
            if not isinstance(tool_call.get("id"), str) or not tool_call["id"]:
                raise UpstreamProtocolError(f"{field} has no tool id")
            function = tool_call.get("function")
            if not isinstance(function, dict) or not isinstance(function.get("arguments"), str):
                raise UpstreamProtocolError(f"{field}.function is malformed")
            arguments = _strict_json_loads(function["arguments"], f"{field} arguments")
            choice_calls.append(_validated_tool_call(function.get("name"), arguments, field))

        finish_reason = choice.get("finish_reason")
        if finish_reason == "tool_calls" and not choice_calls:
            raise UpstreamProtocolError("OpenAI declared tool calls without a valid call")
        if choice_calls and finish_reason != "tool_calls":
            raise UpstreamProtocolError("OpenAI returned tool calls without tool_calls finish_reason")
        calls.extend(choice_calls)
    return tuple(calls)


def inspect_openai_stream(sse_body: str) -> OpenAIStreamInspection:
    """Strictly validate a complete OpenAI chat-completions SSE response."""
    choices: dict[int, dict[str, Any]] = {}
    data_lines: list[str] = []
    saw_done = False

    def process_event() -> None:
        nonlocal saw_done
        if not data_lines:
            return
        raw_data = "\n".join(data_lines)
        if raw_data == "[DONE]":
            if saw_done:
                raise UpstreamProtocolError("OpenAI stream contains duplicate DONE markers")
            saw_done = True
            return
        if saw_done:
            raise UpstreamProtocolError("OpenAI stream contains data after its DONE marker")

        chunk = _strict_json_loads(raw_data, "OpenAI stream event")
        if not isinstance(chunk, dict):
            raise UpstreamProtocolError("OpenAI stream event must be an object")
        chunk_choices = chunk.get("choices")
        if not isinstance(chunk_choices, list):
            raise UpstreamProtocolError("OpenAI stream event choices must be a list")

        for choice_fragment in chunk_choices:
            if not isinstance(choice_fragment, dict):
                raise UpstreamProtocolError("OpenAI stream choice is malformed")
            choice_index = choice_fragment.get("index")
            if not isinstance(choice_index, int) or choice_index < 0:
                raise UpstreamProtocolError("OpenAI stream choice has no valid index")
            state = choices.setdefault(
                choice_index,
                {"finish_reason": None, "tool_calls": {}},
            )
            delta = choice_fragment.get("delta")
            if not isinstance(delta, dict):
                raise UpstreamProtocolError("OpenAI stream choice delta is malformed")

            finish_reason = choice_fragment.get("finish_reason")
            if finish_reason is not None:
                if not isinstance(finish_reason, str) or not finish_reason:
                    raise UpstreamProtocolError("OpenAI stream finish_reason is malformed")
                if state["finish_reason"] is not None:
                    raise UpstreamProtocolError("OpenAI stream choice has multiple finish reasons")
                state["finish_reason"] = finish_reason

            if delta.get("function_call") is not None:
                raise UpstreamProtocolError("Legacy streamed OpenAI function_call is not supported")
            tool_fragments = delta.get("tool_calls")
            if tool_fragments is None:
                continue
            if state["finish_reason"] is not None:
                raise UpstreamProtocolError("OpenAI stream changed a tool call after finishing")
            if not isinstance(tool_fragments, list):
                raise UpstreamProtocolError("OpenAI stream tool_calls delta is malformed")

            for tool_fragment in tool_fragments:
                if not isinstance(tool_fragment, dict):
                    raise UpstreamProtocolError("OpenAI stream tool-call fragment is malformed")
                tool_index = tool_fragment.get("index")
                if not isinstance(tool_index, int) or tool_index < 0:
                    raise UpstreamProtocolError("OpenAI stream tool-call fragment has no valid index")
                tool_state = state["tool_calls"].setdefault(
                    tool_index,
                    {"id": None, "type": None, "name": None, "arguments": ""},
                )

                for field in ("id", "type"):
                    value = tool_fragment.get(field)
                    if value is None:
                        continue
                    if not isinstance(value, str) or not value:
                        raise UpstreamProtocolError(f"OpenAI stream tool {field} is malformed")
                    if tool_state[field] is not None and tool_state[field] != value:
                        raise UpstreamProtocolError(f"OpenAI stream tool {field} changed")
                    tool_state[field] = value

                function = tool_fragment.get("function")
                if function is None:
                    continue
                if not isinstance(function, dict):
                    raise UpstreamProtocolError("OpenAI stream tool function is malformed")
                name = function.get("name")
                if name is not None:
                    if not isinstance(name, str) or not name:
                        raise UpstreamProtocolError("OpenAI stream tool name is malformed")
                    if tool_state["name"] is not None and tool_state["name"] != name:
                        raise UpstreamProtocolError("OpenAI stream tool name changed")
                    tool_state["name"] = name
                arguments = function.get("arguments")
                if arguments is not None:
                    if not isinstance(arguments, str):
                        raise UpstreamProtocolError("OpenAI stream tool arguments are malformed")
                    tool_state["arguments"] += arguments

    for line in sse_body.splitlines():
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
        elif not line.strip():
            process_event()
            data_lines = []
        elif line.startswith(("event:", "id:", "retry:", ":")):
            continue
        else:
            raise UpstreamProtocolError("OpenAI stream contains a malformed SSE field")
    process_event()

    if not saw_done or not choices:
        raise UpstreamProtocolError("OpenAI stream ended before completion")

    calls: list[tuple[str, dict[str, Any]]] = []
    finish_reasons: list[tuple[int, str]] = []
    for choice_index in sorted(choices):
        state = choices[choice_index]
        finish_reason = state["finish_reason"]
        if not isinstance(finish_reason, str):
            raise UpstreamProtocolError("OpenAI stream choice has no finish reason")
        finish_reasons.append((choice_index, finish_reason))

        choice_calls: list[tuple[str, dict[str, Any]]] = []
        for tool_index in sorted(state["tool_calls"]):
            tool_state = state["tool_calls"][tool_index]
            if tool_state["type"] != "function":
                raise UpstreamProtocolError("OpenAI stream contains an unsupported tool type")
            if not isinstance(tool_state["id"], str) or not tool_state["id"]:
                raise UpstreamProtocolError("OpenAI stream tool call has no id")
            arguments = _strict_json_loads(
                tool_state["arguments"],
                "OpenAI stream tool arguments",
            )
            choice_calls.append(
                _validated_tool_call(
                    tool_state["name"],
                    arguments,
                    f"stream choice {choice_index} tool {tool_index}",
                )
            )

        if finish_reason == "tool_calls" and not choice_calls:
            raise UpstreamProtocolError("OpenAI stream declared tool calls without a valid call")
        if choice_calls and finish_reason != "tool_calls":
            raise UpstreamProtocolError("OpenAI stream returned tools without tool_calls finish reason")
        calls.extend(choice_calls)

    return OpenAIStreamInspection(tuple(calls), tuple(finish_reasons))


def inspect_anthropic_stream(sse_body: str) -> AnthropicStreamInspection:
    """Strictly validate a complete Anthropic SSE message and reconstruct tools."""
    block_types: dict[int, str] = {}
    tool_blocks: dict[int, dict[str, Any]] = {}
    stopped_blocks: set[int] = set()
    data_lines: list[str] = []
    stop_reason: str | None = None
    saw_message_stop = False

    def process_event() -> None:
        nonlocal stop_reason, saw_message_stop
        if not data_lines:
            return
        raw_data = "\n".join(data_lines)
        if raw_data == "[DONE]":
            saw_message_stop = True
            return
        event = _strict_json_loads(raw_data, "Anthropic stream event")
        if not isinstance(event, dict) or not isinstance(event.get("type"), str):
            raise UpstreamProtocolError("Anthropic stream event is malformed")

        event_type = event["type"]
        index = event.get("index")
        if event_type == "error":
            raise UpstreamProtocolError("Anthropic stream contains an error event")
        if event_type == "content_block_start":
            if not isinstance(index, int) or index in block_types:
                raise UpstreamProtocolError("Anthropic stream has an invalid content block start")
            block = event.get("content_block")
            if not isinstance(block, dict) or not isinstance(block.get("type"), str):
                raise UpstreamProtocolError("Anthropic stream content block is malformed")
            block_types[index] = block["type"]
            if block["type"] == "tool_use":
                if not isinstance(block.get("id"), str) or not block["id"]:
                    raise UpstreamProtocolError("Anthropic stream tool block has no id")
                name, tool_input = _validated_tool_call(
                    block.get("name"), block.get("input"), f"content block {index}"
                )
                tool_blocks[index] = {
                    "name": name,
                    "input": tool_input,
                    "partial_json": "",
                }
            return
        if event_type == "content_block_delta":
            if not isinstance(index, int) or index not in block_types or index in stopped_blocks:
                raise UpstreamProtocolError("Anthropic stream delta has no active content block")
            delta = event.get("delta")
            if not isinstance(delta, dict) or not isinstance(delta.get("type"), str):
                raise UpstreamProtocolError("Anthropic stream delta is malformed")
            if delta["type"] == "input_json_delta":
                if index not in tool_blocks or not isinstance(delta.get("partial_json"), str):
                    raise UpstreamProtocolError("Anthropic tool input delta is malformed")
                tool_blocks[index]["partial_json"] += delta["partial_json"]
            elif index in tool_blocks:
                raise UpstreamProtocolError("Anthropic tool block contains an unsupported delta")
            return
        if event_type == "content_block_stop":
            if not isinstance(index, int) or index not in block_types or index in stopped_blocks:
                raise UpstreamProtocolError("Anthropic stream has an invalid content block stop")
            stopped_blocks.add(index)
            return
        if event_type == "message_delta":
            delta = event.get("delta")
            if not isinstance(delta, dict):
                raise UpstreamProtocolError("Anthropic message delta is malformed")
            candidate = delta.get("stop_reason")
            if candidate is not None:
                if not isinstance(candidate, str) or (stop_reason is not None and candidate != stop_reason):
                    raise UpstreamProtocolError("Anthropic stream has conflicting stop reasons")
                stop_reason = candidate
            return
        if event_type == "message_stop":
            saw_message_stop = True
            return
        if event_type in {"message_start", "ping"}:
            return
        raise UpstreamProtocolError(f"Unsupported Anthropic stream event: {event_type}")

    for line in sse_body.splitlines():
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
        elif not line.strip():
            process_event()
            data_lines = []
        elif line.startswith(("event:", "id:", "retry:", ":")):
            continue
        else:
            raise UpstreamProtocolError("Anthropic stream contains a malformed SSE field")
    process_event()

    if not saw_message_stop or stop_reason is None or stopped_blocks != set(block_types):
        raise UpstreamProtocolError("Anthropic stream ended before the message was complete")

    calls: list[tuple[str, dict[str, Any]]] = []
    for index in sorted(tool_blocks):
        block = tool_blocks[index]
        partial_json = block["partial_json"]
        tool_input = block["input"]
        if partial_json:
            if tool_input:
                raise UpstreamProtocolError("Anthropic stream supplied ambiguous tool input")
            tool_input = _strict_json_loads(partial_json, "Anthropic stream tool arguments")
        calls.append(_validated_tool_call(block["name"], tool_input, f"content block {index}"))

    if stop_reason == "tool_use" and not calls:
        raise UpstreamProtocolError("Anthropic stream declared tool use without a valid call")
    if calls and stop_reason != "tool_use":
        raise UpstreamProtocolError("Anthropic stream returned a tool call without tool_use stop_reason")
    return AnthropicStreamInspection(tuple(calls), stop_reason)


def extract_anthropic_stream_tool_calls(sse_body: str) -> list[tuple[str, dict[str, Any]]]:
    """Compatibility wrapper returning calls from a validated complete stream."""
    return list(inspect_anthropic_stream(sse_body).tool_calls)
