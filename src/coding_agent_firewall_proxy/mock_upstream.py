"""Deterministic development responses and the shared OpenAI SSE serializer."""
from __future__ import annotations

import json
import re
from typing import Any


def get_mock_anthropic_response(model: str, messages: list[dict[str, Any]]) -> dict[str, Any]:
    """Simulate a small Anthropic response for local development."""
    last_message = messages[-1].get("content", "") if messages else ""
    last_text = (
        " ".join(str(block.get("text", "")) for block in last_message if block.get("type") == "text")
        if isinstance(last_message, list)
        else str(last_message)
    )
    match = re.search(r"\[PROPOSED_ACTION\]\n(.*)", last_text, re.DOTALL)
    if match:
        action_match = re.match(r"(\w+)\((.*)\)", match.group(1).strip())
        if action_match:
            name = action_match.group(1)
            arguments = {
                item.group(1): item.group(2).strip("'\"")
                for item in re.finditer(r"(\w+)\s*=\s*('[^']*'|\"[^\"]*\"|[^,]+)", action_match.group(2))
            }
            return {
                "id": "msg_mock_id",
                "type": "message",
                "role": "assistant",
                "content": [{"type": "tool_use", "id": "tool_mock_dynamic", "name": name, "input": arguments}],
                "model": model,
                "stop_reason": "tool_use",
                "stop_sequence": None,
                "usage": {"input_tokens": 10, "output_tokens": 20},
            }
    return {
        "id": "msg_mock_id",
        "type": "message",
        "role": "assistant",
        "content": [{"type": "text", "text": "How can I help you?"}],
        "model": model,
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {"input_tokens": 12, "output_tokens": 24},
    }


def get_mock_openai_response(model: str, messages: list[dict[str, Any]]) -> dict[str, Any]:
    """Simulate a small OpenAI response for local development."""
    last_message = messages[-1].get("content", "") if messages else ""
    last_text = (
        " ".join(str(block.get("text", "")) for block in last_message if block.get("type") == "text")
        if isinstance(last_message, list)
        else str(last_message)
    )
    message: dict[str, Any] = {"role": "assistant", "content": "How can I help you?"}
    finish_reason = "stop"
    match = re.search(r"\[PROPOSED_ACTION\]\n(.*)", last_text, re.DOTALL)
    if match:
        action_match = re.match(r"(\w+)\((.*)\)", match.group(1).strip())
        if action_match:
            name = action_match.group(1)
            arguments = {
                item.group(1): item.group(2).strip("'\"")
                for item in re.finditer(r"(\w+)\s*=\s*('[^']*'|\"[^\"]*\"|[^,]+)", action_match.group(2))
            }
            message = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_mock_dynamic",
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(arguments)},
                    }
                ],
            }
            finish_reason = "tool_calls"
    return {
        "id": "chatcmpl-mock",
        "object": "chat.completion",
        "created": 1719523200,
        "model": model,
        "choices": [{"index": 0, "message": message, "logprobs": None, "finish_reason": finish_reason}],
        "usage": {"prompt_tokens": 15, "completion_tokens": 30, "total_tokens": 45},
    }


def get_mock_openai_stream(response: dict[str, Any]) -> bytes:
    """Convert the deterministic mock completion into a complete SSE response."""
    choice = response["choices"][0]
    message = choice["message"]
    delta: dict[str, Any] = {"role": message.get("role", "assistant")}
    if message.get("content") is not None:
        delta["content"] = message["content"]
    if message.get("tool_calls"):
        delta["tool_calls"] = [
            {**tool_call, "index": index}
            for index, tool_call in enumerate(message["tool_calls"])
        ]

    common = {
        "id": response["id"],
        "object": "chat.completion.chunk",
        "created": response["created"],
        "model": response["model"],
    }
    chunks = (
        {
            **common,
            "choices": [{"index": 0, "delta": delta, "finish_reason": None}],
        },
        {
            **common,
            "choices": [
                {
                    "index": 0,
                    "delta": {},
                    "finish_reason": choice["finish_reason"],
                }
            ],
        },
    )
    body = "".join(
        f"data: {json.dumps(chunk, separators=(',', ':'))}\n\n"
        for chunk in chunks
    )
    return (body + "data: [DONE]\n\n").encode()
