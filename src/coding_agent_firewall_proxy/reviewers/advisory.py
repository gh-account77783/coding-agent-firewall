"""Shared advisory output and conservative admission; never automatic authorization."""
from dataclasses import dataclass

from ..contracts import ContextFull, FirewallError, Review, loads
from ..token_count import conservative_count


class CompatibilityError(ValueError):
    """An operator-facing compatibility explanation with no response bodies."""


ADVISORY_NOTE = ("Advisory only: this model has no qualified automatic-approval profile. "
                 "Human confirmation is required regardless of its recommendation or score.")
TEXT_OUTPUT = ("Output exactly two lines: first PASS or BLOCK, then a short plain-text reason.\n"
               "Do not output JSON, markdown, a confidence estimate, or additional labels.")
JSON_OUTPUT = ("Output exactly one JSON object with only decision and reason. "
               "decision is PASS or BLOCK; reason is a short, single-line plain-text explanation. "
               "Do not output markdown, confidence estimates, tool calls or additional fields.")
ADVISORY_SCHEMA = {"type": "object", "properties": {
    "decision": {"type": "string", "enum": ["PASS", "BLOCK"]},
    "reason": {"type": "string", "minLength": 1, "maxLength": 1200}},
    "required": ["decision", "reason"], "additionalProperties": False}


def advisory_messages(messages: list[dict]) -> list[dict]:
    """Change only our output contract; preserve policy/history/exact action bytes."""
    projected = [dict(message) for message in messages]
    system = projected[0]["content"]
    projected[0]["content"] = (system.removesuffix(TEXT_OUTPUT) + JSON_OUTPUT
                               if system.endswith(TEXT_OUTPUT) else system + "\n" + JSON_OUTPUT)
    return projected


def parse_advisory(data: dict) -> Review:
    unavailable = Review(None, "Not reviewed: advisory model did not return a complete decision and explanation.",
                         auto_approval_eligible=False)
    if not isinstance(data, dict) or data.get("done") is not True or data.get("done_reason") != "stop":
        return unavailable
    message = data.get("message")
    if (not isinstance(message, dict) or message.get("tool_calls") or message.get("images")
            or message.get("role", "assistant") != "assistant" or not isinstance(message.get("content"), str)):
        return unavailable
    try:
        result = loads(message["content"])
    except FirewallError:
        return unavailable
    if (not isinstance(result, dict) or set(result) != {"decision", "reason"}
            or result["decision"] not in ("PASS", "BLOCK") or not isinstance(result["reason"], str)
            or not 1 <= len(result["reason"]) <= 1200 or not result["reason"].strip()
            or "\n" in result["reason"] or "\r" in result["reason"]):
        return unavailable
    return Review(result["decision"], result["reason"].strip(), auto_approval_eligible=False, approval_note=ADVISORY_NOTE)


@dataclass(frozen=True)
class ByteBudget:
    """Conservative admission guard, not a tokenizer or proof of rendered length."""
    limit: int
    profile: str = "ollama-native-chat-advisory-bytes-v1"

    def count(self, messages: list[dict]) -> int:
        count = conservative_count(messages)
        if count > self.limit:
            raise ContextFull("Supervisor context budget refused: conservative byte fallback "
                              f"count={count:,} (UTF-8 message bytes + 1,024 reserve), limit={self.limit:,}. "
                              "This is NOT a measured token count. Reduce supplied context or select a "
                              "qualified exact-accounting model. No history was truncated.")
        return count
