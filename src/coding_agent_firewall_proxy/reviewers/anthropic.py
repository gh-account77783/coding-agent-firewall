"""Claude models through Anthropic's Messages API, over the same bounded transport as every other online service.

The API returns no token probabilities, so there is never a score: the user is asked about every action, or has
decided in setup that this model's yes is enough.
"""

import httpx

from ..contracts import Review
from .advisory import CompatibilityError
from .hosted import ANTHROPIC_HOST, HostedSupervisor, token_usage
from .scoring import parse_review

ADDRESS = f"https://{ANTHROPIC_HOST}/v1"
VERSION = "2023-06-01"
# Current models think before they answer, and what they think counts as output.
OUTPUT_LIMIT = 4096
# These models refuse the effort setting; they do not think unless they are asked to.
WITHOUT_EFFORT = (
    "claude-3",
    "claude-haiku-4-5",
    "claude-sonnet-4-5",
    "claude-sonnet-4-2",
    "claude-opus-4-1",
    "claude-opus-4-2",
)
# A session only grows at its end. Cut into blocks, everything before the newest actions can be read from the cache.
BLOCK_CHARACTERS = 8000


def blocks(content):
    """The text in pieces that stay the same while the session grows; the last one that does is marked for caching."""
    stable = content.rfind(',"CURRENT_INSTRUCTION":')
    pieces, start = [], 0
    while (cut := content.find("},{", start + BLOCK_CHARACTERS, max(stable, 0))) != -1:
        pieces.append({"type": "text", "text": content[start : cut + 2]})
        start = cut + 2
    if pieces:
        pieces[-1]["cache_control"] = {"type": "ephemeral"}
    return [*pieces, {"type": "text", "text": content[start:]}]


class AnthropicSupervisor(HostedSupervisor):
    path = "/messages"

    def __init__(self, client, **choices):
        super().__init__(client, **{**choices, "output_format": "text", "request_scores": False})
        self.deployment.update(output_contract="pass-block-text", probability_semantics="none")

    def check_address(self):
        if httpx.URL(self.url).host != ANTHROPIC_HOST:
            raise CompatibilityError(f"The Anthropic option works only with {ADDRESS}.")

    def headers(self, key):
        return {"x-api-key": key, "anthropic-version": VERSION}

    def request(self, messages):
        system, user = messages
        payload = {
            "model": self.model,
            "max_tokens": OUTPUT_LIMIT,
            "system": system["content"],
            "messages": [{"role": "user", "content": blocks(user["content"])}],
        }
        if not self.model.startswith(WITHOUT_EFFORT):
            payload["output_config"] = {"effort": "low"}
        return messages, payload

    def usage(self, data):
        usage = data.get("usage")
        if not isinstance(usage, dict):
            return None
        # What came from the cache or went into it is not part of input_tokens.
        read = [usage.get("input_tokens")]
        read += [usage.get(name) or 0 for name in ("cache_creation_input_tokens", "cache_read_input_tokens")]
        if any(type(count) is not int or count < 0 for count in read):
            return None
        return token_usage(sum(read), usage.get("output_tokens"), OUTPUT_LIMIT)

    def answer(self, data):
        content, stopped = data.get("content"), data.get("stop_reason")
        if (
            stopped != "end_turn"
            or data.get("role") != "assistant"
            or not isinstance(content, list)
            or any(not isinstance(block, dict) for block in content)
            or any(block.get("type") not in ("text", "thinking", "redacted_thinking") for block in content)
        ):
            reason = "the model refused to answer" if stopped == "refusal" else "the model gave no complete answer"
            return Review(None, f"Not reviewed: {reason}.", auto_approval_eligible=False)
        texts = [block.get("text") for block in content if block["type"] == "text"]
        if len(texts) != 1 or not isinstance(texts[0], str):
            return Review(None, "Not reviewed: the model gave no single answer.", auto_approval_eligible=False)
        return parse_review(
            {"done": True, "done_reason": "stop", "message": {"role": "assistant", "content": texts[0]}},
            allow_unscored=True,
        )
