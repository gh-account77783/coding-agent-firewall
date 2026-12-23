"""Native-chat capabilities and conservative accounting for selected local models."""

from ..contracts import INPUT_TOKEN_LIMIT, OUTPUT_RESERVE, THINKING_RESERVE, digest

# Thin exports ("x as x") preserve the original public imports; implementation has one owner.
from .advisory import (
    ADVISORY_NOTE as ADVISORY_NOTE,
    ADVISORY_SCHEMA as ADVISORY_SCHEMA,
    TEXT_OUTPUT as TEXT_OUTPUT,
    ByteBudget,
    CompatibilityError,
    advisory_messages as advisory_messages,
    parse_advisory as parse_advisory,
)


def is_remote_model(model: dict, info: dict) -> bool:
    return any(item.get(key) for item in (model, info) for key in ("remote_model", "remote_host"))


def always_thinks(info: dict) -> bool:
    """Whether this model thinks before every answer, because its thinking cannot be turned off."""
    thinking = info.get("thinking")
    values = thinking.get("values") if isinstance(thinking, dict) else None
    return "thinking" in (info.get("capabilities") or []) and isinstance(values, list) and False not in values


def advisory_profile(version: str, info: dict, limit: int = INPUT_TOKEN_LIMIT) -> tuple[dict, ByteBudget]:
    caps = info.get("capabilities")
    if caps is not None and (
        not isinstance(caps, list) or "completion" not in caps or any(not isinstance(c, str) for c in caps)
    ):
        raise CompatibilityError("Selected Ollama model does not advertise text completion.")
    caps = caps or []  # Older metadata need not advertise capabilities explicitly.
    metadata = info["model_info"]
    architecture = metadata.get("general.architecture")
    contexts = [v for k, v in metadata.items() if k.endswith(".context_length") and type(v) is int and v > 0]
    # Prefer the actual text architecture; never pick a larger vision context.
    context = metadata.get(str(architecture) + ".context_length")
    if type(context) is not int or context <= 0:
        context = min(contexts) if contexts else 0
    think, reserve = None, OUTPUT_RESERVE
    if "thinking" in caps:
        if always_thinks(info):
            # It gets room for that and is asked to keep it short. Only its final answer counts.
            think, reserve = "low" if "low" in info["thinking"]["values"] else None, THINKING_RESERVE
        else:
            think = False
    num_ctx = min(context, limit + reserve)
    if num_ctx <= reserve + 1024:
        raise CompatibilityError("Selected model has insufficient advertised text context.")
    counter = ByteBudget(num_ctx - reserve)
    return {
        "context": context,
        "num_ctx": num_ctx,
        "input_token_limit": counter.limit,
        "output_reserve": reserve,
        "template_hash": digest(info.get("template", "")),
        "accounting_mode": "conservative_bytes",
        "tokenizer_profile": counter.profile,
        "think": think,
        "temperature": 0,
        "shift": False,
        "probability_semantics": "provider_reported_logprobs",
        "verified": False,
        "metadata_verified": True,
        "output_contract": "pass-block-logprobs-v1",
        "mode": "ready",
        "auto_approval_eligible": True,
        "status_reason": "Local reviewer configured. No inference performed; actual responses must supply the fixed PASS/BLOCK score. Model quality is not checked at runtime.",
    }, counter
