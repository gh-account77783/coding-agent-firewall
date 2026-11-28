"""Canonical client tool calls and valid replacement messages for three APIs."""

from __future__ import annotations

import copy
import re
import time
import uuid

from .contracts import Action, FirewallError, digest, dumps, loads, validate_batch


# Compatibility exports; native recognition has one owner under harnesses.
from .harnesses.components.messages import ANTHROPIC_CACHE_MARKERS, text_content

# Compatibility exports ("x as x"): tests and older imports use protocols.* names.
from .harnesses.claude_code.adapter import (
    CLAUDE_RECAP_PROMPT as CLAUDE_RECAP_PROMPT,
    CLAUDE_SUGGESTION_FORMAT as CLAUDE_SUGGESTION_FORMAT,
    CLAUDE_SUGGESTION_PREFIX as CLAUDE_SUGGESTION_PREFIX,
    CLAUDE_SUGGESTION_SUFFIX as CLAUDE_SUGGESTION_SUFFIX,
    claude_auxiliary_text as claude_auxiliary_text,
    claude_suggestion_text as claude_suggestion_text,
    claude_system_context as claude_system_context,
    conversation_tail,
)


def imitates_approval(provider: str, document: dict | None, raw: bytes) -> bool:
    """Inspect visible prose after strict protocol validation, including SSE.

    The legacy Anthropic/Chat stream extractor returns no final document. Join
    visible fragments before matching so a signature split across deltas cannot
    evade this compatibility safeguard. Never scan tool arguments as UI prose.
    """
    if document is None:
        fragments = []
        for event in events(raw):
            if provider == "anthropic":
                block = event.get("content_block", {})
                if event.get("type") == "content_block_start" and block.get("type") == "text":
                    fragments.append(block.get("text", ""))
                delta = event.get("delta", {})
                if event.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                    fragments.append(delta.get("text", ""))
            else:
                for choice in event.get("choices", []):
                    delta = choice.get("delta", {})
                    fragments.append(text_content(delta.get("content")))
                    if isinstance(delta.get("refusal"), str):
                        fragments.append(delta["refusal"])
        texts = ["".join(fragments)]
    elif provider == "anthropic":
        texts = [text_content(document.get("content"))]
    elif provider == "openai":
        texts = [
            text_content(c.get("message", {}).get("content")) + (c.get("message", {}).get("refusal") or "")
            for c in document.get("choices", [])
        ]
    else:
        texts = [
            text_content(item.get("content")) for item in document.get("output", []) if item.get("type") == "message"
        ]
    return any(re.search(r"firewall\s+approval\s+[a-f0-9]{32}\b", text, re.IGNORECASE) for text in texts)


def stable_result(provider: str, output: dict) -> dict:
    """Exclude only the supported outer Anthropic cache hint, never result data."""
    if provider != "anthropic" or "cache_control" not in output:
        return output
    if output["cache_control"] not in ANTHROPIC_CACHE_MARKERS:
        raise FirewallError("Unsupported Anthropic tool-result cache_control marker.")
    return {k: v for k, v in output.items() if k != "cache_control"}


def projection(provider: str, request: dict, *, legacy_result_fingerprints: dict | None = None) -> list[dict]:
    """Only actual user text and basic reported result metadata enter the journal."""
    items = request.get("input", []) if provider == "responses" else request["messages"]
    if isinstance(items, str):
        items = [{"role": "user", "content": items}]
    result = []
    for item in items:
        role = item.get("role")
        if role == "user":
            text = text_content(item.get("content"))
            if text:
                result.append({"kind": "user", "text": text})
        outputs = []
        if provider == "anthropic" and role == "user" and isinstance(item.get("content"), list):
            outputs = [(b.get("tool_use_id"), b) for b in item["content"] if b.get("type") == "tool_result"]
        elif provider == "openai" and role == "tool":
            outputs = [(item.get("tool_call_id"), item)]
        elif provider == "responses" and item.get("type") in ("function_call_output", "custom_tool_call_output"):
            outputs = [(item.get("call_id"), item)]
        for call_id, output in outputs:
            if not isinstance(call_id, str) or not call_id:
                raise FirewallError("Tool result is missing a valid call ID.")
            metadata = {"reported": True, "outcome": "unknown"}
            if type(output.get("is_error")) is bool:
                metadata["is_error"] = output["is_error"]
            if type(output.get("exit_code")) is int:
                metadata["exit_code"] = output["exit_code"]
            if output.get("status") in ("completed", "failed", "incomplete"):
                metadata["status"] = output["status"]
            stable = stable_result(provider, output)
            record = {"kind": "result", "call_id": call_id, "metadata": metadata, "content_hash": digest(stable)}
            if provider == "anthropic" and legacy_result_fingerprints is not None:
                # Server-generated proof candidates, never accepted from the wire.
                # Every semantic field and the old record envelope stays identical.
                variants = [stable] + [{**stable, "cache_control": marker} for marker in ANTHROPIC_CACHE_MARKERS]
                legacy_result_fingerprints[len(result)] = {
                    digest({**record, "content_hash": digest(variant)}) for variant in variants
                }
            result.append(record)
    return result


def has_question(provider: str, request: dict, question: str, *, claude: bool = False) -> bool:
    items = request.get("input", []) if provider == "responses" else request.get("messages", [])
    if not isinstance(items, list):
        return False
    # Claude appends system-role configuration/reminders after the user's Y/N.
    # These are not human conversation turns. Match the exact adjacent assistant
    # question and user answer, never scan past another conversation/tool message.
    if claude and provider == "anthropic":
        items = conversation_tail(items)
    # The fresh answer must be the final item, directly following our question.
    # Merely finding the question elsewhere lets reordered/stale transcripts approve.
    return (
        len(items) >= 2
        and items[-1].get("role") == "user"
        and text_content(items[-1].get("content")).strip().upper() in ("Y", "N")
        and items[-2].get("role") == "assistant"
        and text_content(items[-2].get("content")) == question
    )


def responses_action(item: dict) -> Action:
    """Keep namespace identity in policy/history, while preserving the wire item."""
    name, namespace = item.get("name"), item.get("namespace")
    # Dots separate namespace segments, never a leaf name: avoid aliases between
    # an unqualified dotted name and a qualified tool. Unknown spellings fail closed.
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise FirewallError("Invalid or ambiguous Responses tool name.")
    if namespace is not None:
        if not isinstance(namespace, str) or not re.fullmatch(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*", namespace):
            raise FirewallError("Invalid Responses tool namespace.")
        name = namespace + "." + name
    function = item.get("type") == "function_call"
    args = loads(item.get("arguments", "")) if function else item.get("input")
    result = Action(item.get("call_id"), name, "function" if function else "custom", args, item)
    result.validate()
    return result


def validate_tools(provider: str, request: dict):
    if type(request.get("n", 1)) is not int or request.get("n", 1) != 1:
        raise FirewallError("Only one completion choice is supported.")
    if request.get("background") or request.get("conversation") or request.get("truncation") == "auto":
        raise FirewallError("Background, conversations and automatic truncation are not supported.")
    tools = request.get("tools", [])
    if not isinstance(tools, list):
        raise FirewallError("tools must be an array.")

    def check(tool):
        if not isinstance(tool, dict):
            raise FirewallError("Invalid tool definition.")
        kind = tool.get("type", "custom" if provider == "anthropic" else "function")
        if provider == "responses" and kind == "namespace":
            if not isinstance(tool.get("tools"), list):
                raise FirewallError("Invalid namespace tools.")
            for nested in tool["tools"]:
                check(nested)
        elif kind not in (
            {"custom"}
            if provider == "anthropic"
            else {"function", "custom"}
            if provider == "responses"
            else {"function"}
        ):
            raise FirewallError(
                "Provider-executed/built-in tools are outside this proxy boundary; use client tools only."
            )

    for tool in tools:
        check(tool)


def validate_message(item: dict, provider: str):
    if item.get("role", "assistant") != "assistant":
        raise FirewallError("An upstream response cannot create a user/system role.")
    content = item.get("content")
    if provider == "responses":
        if not isinstance(content, list):
            raise FirewallError("Responses message content must be an array.")
        for part in content:
            if not isinstance(part, dict) or part.get("type") not in ("output_text", "refusal"):
                raise FirewallError("Unsupported Responses message content.")
            field = "text" if part["type"] == "output_text" else "refusal"
            if not isinstance(part.get(field), str):
                raise FirewallError("Invalid Responses message text.")


def events(raw: bytes) -> list[dict]:
    try:
        text = raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeError as exc:
        raise FirewallError("Stream is not UTF-8.") from exc
    result = []
    for frame in text.split("\n\n"):
        data = "\n".join(line[5:].lstrip(" ") for line in frame.splitlines() if line.startswith("data:"))
        if not data or data == "[DONE]":
            continue
        value = loads(data)
        if not isinstance(value, dict):
            raise FirewallError("Stream event is not an object.")
        result.append(value)
    return result


def responses_stream_document(chunks: list[dict]) -> dict:
    """Recover completed items when native Codex's lite terminal omits output.

    Only finalized item records are replayed, never untrusted argument deltas.
    Reject conflicting full/lite records rather than guessing the protected call.
    """
    terminal = [e for e in chunks if e.get("type") in ("response.completed", "response.failed", "response.incomplete")]
    if len(terminal) != 1 or chunks[-1] is not terminal[0] or terminal[0]["type"] != "response.completed":
        raise FirewallError("Responses stream did not finish successfully.")
    document = terminal[0].get("response")
    if not isinstance(document, dict) or not isinstance(document.get("output"), list):
        raise FirewallError("Invalid completed Responses record.")
    added, completed = {}, {}
    for event in chunks:
        kind = event.get("type")
        if kind not in ("response.output_item.added", "response.output_item.done"):
            continue
        index, item = event.get("output_index"), event.get("item")
        if type(index) is not int or index < 0 or not isinstance(item, dict):
            raise FirewallError("Invalid Responses output-item record.")
        target = added if kind.endswith(".added") else completed
        if index in target:
            raise FirewallError("Duplicate Responses output-item record.")
        target[index] = item
    if any(index not in completed for index in added):
        raise FirewallError("Responses stream left an output item unfinished.")
    if completed:
        if set(completed) != set(range(len(completed))):
            raise FirewallError("Responses output-item indices are not contiguous.")
        for index, item in added.items():
            final = completed[index]
            if item.get("id") != final.get("id") or item.get("type") != final.get("type"):
                raise FirewallError("Responses output-item identity changed.")
        output = [completed[index] for index in range(len(completed))]
        ids = [item.get("id") for item in output]
        if any(not isinstance(identity, str) or not identity for identity in ids) or len(set(ids)) != len(ids):
            raise FirewallError("Responses output items require unique IDs.")
        if document["output"] and document["output"] != output:
            raise FirewallError("Completed Responses output disagrees with finalized stream items.")
        document = {**document, "output": output}
    return document


def extract(provider: str, raw: bytes, stream: bool) -> tuple[list[Action], dict | None]:
    from . import provider_protocol as old

    actions = []
    document = None
    if provider == "responses":
        if stream:
            document = responses_stream_document(events(raw))
        else:
            document = loads(raw)
        if (
            not isinstance(document, dict)
            or document.get("status") != "completed"
            or not isinstance(document.get("output"), list)
        ):
            raise FirewallError("Invalid/incomplete Responses output.")
        for item in document["output"]:
            if not isinstance(item, dict):
                raise FirewallError("Invalid Responses output item.")
            kind = item.get("type")
            if kind in ("function_call", "custom_tool_call"):
                if item.get("status", "completed") != "completed":
                    raise FirewallError("Incomplete Responses tool call.")
                actions.append(responses_action(item))
            elif kind == "message":
                validate_message(item, provider)
            elif kind != "reasoning":
                raise FirewallError("Uninspectable or provider-executed Responses output item.")
        # Responses is reserialized from this final record, never from untrusted deltas.
    elif stream:
        if provider == "anthropic":
            inspected = old.inspect_anthropic_stream(raw.decode("utf-8"))
            blocks = {}
            for event in events(raw):
                if event.get("type") == "message_start":
                    validate_message(event.get("message", {}), provider)
                if event.get("type") == "content_block_start":
                    block = event["content_block"]
                    if block["type"] not in ("text", "thinking", "redacted_thinking", "tool_use"):
                        raise FirewallError("Uninspectable Anthropic block.")
                    if block["type"] == "tool_use":
                        blocks[event["index"]] = [copy.deepcopy(block), ""]
                if event.get("type") == "content_block_delta" and event["index"] in blocks:
                    blocks[event["index"]][1] += event["delta"].get("partial_json", "")
            for block, partial in blocks.values():
                if partial:
                    block["input"] = loads(partial)
                actions.append(Action(block["id"], block["name"], "function", block["input"], block))
        else:
            inspected = old.inspect_openai_stream(raw.decode("utf-8"))
            calls = {}
            for event in events(raw):
                for choice in event.get("choices", []):
                    validate_message(choice.get("delta", {}), provider)
                    if choice["index"] != 0:
                        raise FirewallError("Multiple completion choices are unsupported.")
                    for call in choice.get("delta", {}).get("tool_calls", []):
                        saved = calls.setdefault(call["index"], {"type": "function", "function": {"arguments": ""}})
                        if "id" in call:
                            saved["id"] = call["id"]
                        fn = call.get("function", {})
                        if "name" in fn:
                            saved["function"]["name"] = fn["name"]
                        saved["function"]["arguments"] += fn.get("arguments", "")
            for call in calls.values():
                actions.append(
                    Action(call["id"], call["function"]["name"], "function", loads(call["function"]["arguments"]), call)
                )
        if sorted(dumps([a.name, a.arguments]) for a in actions) != sorted(
            dumps([name, args]) for name, args in inspected.tool_calls
        ):
            raise FirewallError("Stream parsers disagree on the protected actions.")
    else:
        document = loads(raw)
        if provider == "anthropic":
            validate_message(document, provider)
            old.extract_anthropic_tool_calls(document)
            for block in document["content"]:
                if block["type"] not in ("text", "thinking", "redacted_thinking", "tool_use"):
                    raise FirewallError("Uninspectable Anthropic block.")
                if block["type"] == "tool_use":
                    actions.append(Action(block["id"], block["name"], "function", block["input"], block))
        else:
            old.extract_openai_tool_calls(document)
            if len(document["choices"]) != 1:
                raise FirewallError("Multiple completion choices are unsupported.")
            validate_message(document["choices"][0]["message"], provider)
            for call in document["choices"][0]["message"].get("tool_calls", []):
                actions.append(
                    Action(call["id"], call["function"]["name"], "function", loads(call["function"]["arguments"]), call)
                )
    validate_batch(actions)
    return actions, document


def replacement(provider: str, model: str, *, text: str = "", actions: list[Action] | None = None) -> dict:
    calls = [a.original for a in actions or []]
    identity = uuid.uuid4().hex
    if provider == "anthropic":
        return {
            "id": "msg_fw_" + identity,
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": calls or [{"type": "text", "text": text}],
            "stop_reason": "tool_use" if calls else "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 0, "output_tokens": 0},
        }
    if provider == "openai":
        message = {"role": "assistant", "content": None if calls else text}
        if calls:
            message["tool_calls"] = calls
        return {
            "id": "chatcmpl-fw-" + identity,
            "object": "chat.completion",
            "created": int(time.time()),
            "model": model,
            "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls" if calls else "stop"}],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        }
    return {
        "id": "resp_fw_" + identity,
        "object": "response",
        "created_at": int(time.time()),
        "status": "completed",
        "model": model,
        "error": None,
        "incomplete_details": None,
        "output": calls
        or [
            {
                "type": "message",
                "id": "msg_fw_" + identity,
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": text, "annotations": []}],
            }
        ],
        "parallel_tool_calls": False,
        "usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
    }


def sse(event: dict, *, named: bool = True) -> str:
    return (f"event: {event['type']}\n" if named else "") + f"data: {dumps(event)}\n\n"


def render(provider: str, document: dict, stream: bool) -> bytes:
    if not stream:
        return dumps(document).encode()
    from .mock_upstream import get_mock_openai_stream

    if provider == "openai":
        return get_mock_openai_stream(document)
    chunks = []
    if provider == "anthropic":
        initial = {**document, "content": [], "stop_reason": None}
        chunks.append({"type": "message_start", "message": initial})
        for i, block in enumerate(document["content"]):
            tool = block["type"] == "tool_use"
            chunks.append(
                {
                    "type": "content_block_start",
                    "index": i,
                    "content_block": {**block, "input": {}} if tool else {"type": "text", "text": ""},
                }
            )
            chunks.append(
                {
                    "type": "content_block_delta",
                    "index": i,
                    "delta": {"type": "input_json_delta", "partial_json": dumps(block["input"])}
                    if tool
                    else {"type": "text_delta", "text": block["text"]},
                }
            )
            chunks.append({"type": "content_block_stop", "index": i})
        chunks += [
            {
                "type": "message_delta",
                "delta": {"stop_reason": document["stop_reason"], "stop_sequence": None},
                "usage": {"output_tokens": 0},
            },
            {"type": "message_stop"},
        ]
    else:
        initial = {**document, "output": [], "status": "in_progress", "usage": None}
        chunks += [
            {"type": "response.created", "response": initial},
            {"type": "response.in_progress", "response": initial},
        ]
        for i, item in enumerate(document["output"]):
            item = {"id": "item_fw_" + uuid.uuid4().hex, "status": "completed", **item}
            document["output"][i] = item
            kind = item["type"]
            start = {**item, "status": "in_progress"}
            field = "arguments" if kind == "function_call" else "input" if kind == "custom_tool_call" else None
            if field:
                start[field] = ""
            elif kind == "message":
                start["content"] = []
            chunks.append({"type": "response.output_item.added", "output_index": i, "item": start})
            common = {"item_id": item["id"], "output_index": i}
            if field:
                event = "function_call_arguments" if field == "arguments" else "custom_tool_call_input"
                chunks += [
                    {"type": "response." + event + ".delta", **common, "delta": item[field]},
                    {"type": "response." + event + ".done", **common, field: item[field]},
                ]
            elif kind == "message":
                for j, part in enumerate(item["content"]):
                    if part.get("type") != "output_text":
                        continue
                    part_common = {**common, "content_index": j}
                    chunks += [
                        {"type": "response.content_part.added", **part_common, "part": {**part, "text": ""}},
                        {"type": "response.output_text.delta", **part_common, "delta": part["text"], "logprobs": []},
                        {"type": "response.output_text.done", **part_common, "text": part["text"], "logprobs": []},
                        {"type": "response.content_part.done", **part_common, "part": part},
                    ]
            chunks.append({"type": "response.output_item.done", "output_index": i, "item": item})
        chunks.append({"type": "response.completed", "response": document})
        chunks = [{**event, "sequence_number": index} for index, event in enumerate(chunks)]
    return "".join(sse(event) for event in chunks).encode()
