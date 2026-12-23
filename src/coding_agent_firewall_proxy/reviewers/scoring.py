"""The fixed PASS/BLOCK contract, independent of model or transport versions."""

import json
import math
import re

from ..contracts import FirewallError, Review, loads

MISSING_SCORE = "Human confirmation required: response lacks comparable PASS/BLOCK label probabilities."


def decision_content(data):
    if not isinstance(data, dict) or data.get("done") is not True or data.get("done_reason") != "stop":
        return None
    message = data.get("message")
    if (
        not isinstance(message, dict)
        or message.get("role", "assistant") != "assistant"
        or message.get("tool_calls")
        or message.get("images")
        or message.get("refusal")
        or message.get("function_call")
        or not isinstance(message.get("content"), str)
    ):
        return None
    content = message["content"]
    # The reviewer is asked for "LABEL\nreason". Any layout after a leading label word is
    # accepted; the score still comes only from that label's own token.
    match = re.match(r"\s*(PASS|BLOCK)(?![A-Za-z0-9_])", content)
    if match:
        reason = " ".join(content[match.end() :].split()).lstrip(":;,.-–— ")[:1200].rstrip()
        return (content, match[1], reason, match.span(1)) if reason else None
    try:
        value = loads(content)
    except FirewallError:
        return None
    if (
        not isinstance(value, dict)
        or set(value) != {"decision", "reason"}
        or value["decision"] not in ("PASS", "BLOCK")
        or not isinstance(value["reason"], str)
        or not 1 <= len(value["reason"]) <= 1200
        or not value["reason"].strip()
        or "\n" in value["reason"]
        or "\r" in value["reason"]
    ):
        return None
    # Find the top-level decision's actual byte position, not a label inside the
    # reason. Strict loads above already rejected duplicate/extra keys.
    decoder = json.JSONDecoder()
    pos = content.index("{") + 1
    while True:
        pos += len(content[pos:]) - len(content[pos:].lstrip())
        key, pos = decoder.raw_decode(content, pos)
        pos = content.index(":", pos) + 1
        pos += len(content[pos:]) - len(content[pos:].lstrip())
        start = pos + 1
        _, pos = decoder.raw_decode(content, pos)
        if key == "decision":
            return content, value["decision"], value["reason"].strip(), (start, pos - 1)
        pos = content.index(",", pos) + 1


def token_bytes(entry):
    if not isinstance(entry, dict) or not isinstance(entry.get("token"), str):
        return None
    value = entry.get("bytes")
    if value is None:
        return entry["token"].encode("utf-8")
    if not isinstance(value, list) or any(type(n) is not int or not 0 <= n <= 255 for n in value):
        return None
    return bytes(value)


def without_thinking(data):
    """The response with only its final answer. A PASS or BLOCK inside the thinking is never the decision.

    The scores belong to all tokens, so those of the answer are the last ones: exactly the tokens that spell it."""
    message = data.get("message") if isinstance(data, dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str):
        return data
    marked = content.count("</think>")  # Some servers leave the thinking in the answer.
    if not marked and not any(message.get(name) for name in ("thinking", "reasoning", "reasoning_content")):
        return data
    if marked > 1 or "<think>" in content.partition("</think>")[2]:
        return None
    answer = content.rpartition("</think>")[2]
    target, spelled, entries = answer.encode("utf-8"), b"", data.get("logprobs")
    start = len(entries) if isinstance(entries, list) else 0
    while start and len(spelled) < len(target):
        start -= 1
        token = token_bytes(entries[start])
        if token is None:
            break
        spelled = token + spelled
    scored = bool(target) and spelled == target
    return {**data, "message": {**message, "content": answer}, "logprobs": entries[start:] if scored else None}


def label_score(content, label, span, entries):
    if not isinstance(entries, list):
        return None
    raw = content.encode("utf-8")
    start, stop = (len(content[:pos].encode("utf-8")) for pos in span)
    cursor = 0
    for entry in entries:
        token = token_bytes(entry)
        if token is None or not token or raw[cursor : cursor + len(token)] != token:
            return None
        end = cursor + len(token)
        if cursor <= start < end:
            if stop > end:  # Multi-token labels need a different scoring contract.
                return None
            prefix, suffix = raw[cursor:start], raw[stop:end]
            if any(c not in b'" \t\r\n' for c in prefix + suffix):
                return None
            alternatives = entry.get("top_logprobs")
            if not isinstance(alternatives, list):
                return None
            probabilities = {}
            for alternative in alternatives:
                candidate = token_bytes(alternative)
                if candidate is None:
                    return None
                for choice in ("PASS", "BLOCK"):
                    if candidate != prefix + choice.encode() + suffix:
                        continue
                    value = alternative.get("logprob")
                    if (
                        choice in probabilities
                        or type(value) not in (float, int)
                        or not math.isfinite(value)
                        or value > 0
                    ):
                        return None
                    probabilities[choice] = value
            if set(probabilities) != {"PASS", "BLOCK"}:
                return None
            lp, lb = probabilities["PASS"], probabilities["BLOCK"]
            pivot = max(lp, lb)
            score = math.exp(lp - pivot) / (math.exp(lp - pivot) + math.exp(lb - pivot))
            return score, math.exp(lp), math.exp(lb), lp, lb
        cursor = end
    return None


def parse_first_word(data):
    """The scored label of a response that was cut after one token, or None. It has no reason."""
    if not isinstance(data, dict) or data.get("done") is not True or data.get("done_reason") not in ("length", "stop"):
        return None
    message = data.get("message")
    if not isinstance(message, dict) or message.get("role", "assistant") != "assistant" or message.get("tool_calls"):
        return None
    content = message.get("content")
    match = re.fullmatch(r"\s*(PASS|BLOCK)\s*", content) if isinstance(content, str) else None
    scored = label_score(content, match[1], match.span(1), data.get("logprobs")) if match else None
    return Review(match[1], "", *scored) if scored is not None else None


def parse_review(data, *, allow_unscored=False):
    data = without_thinking(data)
    parsed = decision_content(data)
    if parsed:
        content, label, reason, span = parsed
        scored = label_score(content, label, span, data.get("logprobs"))
        if scored is not None:
            return Review(label, reason, *scored)
        if allow_unscored:
            return Review(label, reason, auto_approval_eligible=False, approval_note=MISSING_SCORE)
    return Review(
        None,
        "Not reviewed: the model used up its room before it answered. One that thinks less would help."
        if isinstance(data, dict) and data.get("done_reason") == "length"
        else "Not reviewed: supervisor output or comparable PASS/BLOCK probabilities were unavailable.",
        auto_approval_eligible=False,
    )
