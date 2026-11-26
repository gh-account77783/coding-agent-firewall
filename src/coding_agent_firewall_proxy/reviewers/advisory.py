"""Shared output formats, conservative admission and legacy advisory export."""
from dataclasses import dataclass

from ..contracts import ContextFull, Review
from ..token_count import conservative_count
from .scoring import MISSING_SCORE, parse_review


class CompatibilityError(ValueError):
    """An operator-facing compatibility explanation with no response bodies."""


ADVISORY_NOTE = MISSING_SCORE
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
    """Compatibility entry point: deliberately ignore scores, reuse strict parsing."""
    return parse_review({**data, "logprobs": None} if isinstance(data, dict) else data, allow_unscored=True)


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
                              "supported exact-accounting model. No history was truncated.")
        return count
