"""Native-chat advisory profile for local models outside the qualified Gemma profile."""
from dataclasses import dataclass

from ..contracts import ContextFull, FirewallError, INPUT_TOKEN_LIMIT, OUTPUT_RESERVE, Review, digest, loads
from ..token_count import OLLAMA_VERSION, conservative_count


ADVISORY_NOTE = ("Advisory only: this model has no qualified automatic-approval profile. "
                 "Human confirmation is required regardless of its recommendation or score.")
# These request controls must not silently disappear on an unknown runtime.
ADVISORY_VERSIONS = frozenset({OLLAMA_VERSION})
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


class CompatibilityError(ValueError):
    """An operator-facing compatibility explanation containing no response bodies."""


def is_remote_model(model: dict, info: dict) -> bool:
    return any(item.get(key) for item in (model, info) for key in ("remote_model", "remote_host"))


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


def advisory_profile(version: str, info: dict) -> tuple[dict, ByteBudget]:
    if version not in ADVISORY_VERSIONS:
        raise CompatibilityError("Selected Ollama runtime has not been checked for native no-truncation review.")
    caps = info.get("capabilities")
    if not isinstance(caps, list) or "completion" not in caps or any(not isinstance(c, str) for c in caps):
        raise CompatibilityError("Selected Ollama model does not advertise text completion.")
    metadata = info["model_info"]
    architecture = metadata.get("general.architecture")
    contexts = [v for k, v in metadata.items() if k.endswith(".context_length") and type(v) is int and v > 0]
    # Prefer the actual text architecture; never pick a larger vision context.
    context = metadata.get(str(architecture) + ".context_length")
    if type(context) is not int or context <= 0:
        context = min(contexts) if contexts else 0
    num_ctx = min(context, INPUT_TOKEN_LIMIT + OUTPUT_RESERVE)
    if num_ctx <= OUTPUT_RESERVE + 1024:
        raise CompatibilityError("Selected model has insufficient advertised text context.")
    think = None
    if "thinking" in caps:
        values = info.get("thinking", {}).get("values") if isinstance(info.get("thinking", {}), dict) else None
        # Some reasoning models cannot turn thinking off. Let the model's native
        # default apply, keep output bounded, and parse only message.content.
        if values is None or isinstance(values, list) and any(v is False for v in values):
            think = False
    counter = ByteBudget(num_ctx - OUTPUT_RESERVE)
    return {"context": context, "num_ctx": num_ctx, "input_token_limit": counter.limit,
            "output_reserve": OUTPUT_RESERVE, "template_hash": digest(info.get("template", "")),
            "accounting_mode": "conservative_bytes", "tokenizer_profile": counter.profile,
            "think": think, "temperature": 0, "shift": False,
            "probability_semantics": "not_qualified", "verified": False, "metadata_verified": True,
            "output_contract": "json-advisory-v1",
            "mode": "advisory", "auto_approval_eligible": False, "status_reason": ADVISORY_NOTE}, counter
