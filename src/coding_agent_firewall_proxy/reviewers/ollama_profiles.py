"""Native-chat advisory profile for local models outside the qualified Gemma profile."""
from ..contracts import INPUT_TOKEN_LIMIT, OUTPUT_RESERVE, digest
from ..token_count import OLLAMA_VERSION
# Thin exports preserve the original public imports; implementation has one owner.
from .advisory import (ADVISORY_NOTE, ADVISORY_SCHEMA, TEXT_OUTPUT, ByteBudget, CompatibilityError,
                       advisory_messages, parse_advisory)

ADVISORY_VERSIONS = frozenset({"0.40.13", OLLAMA_VERSION})


def is_remote_model(model: dict, info: dict) -> bool:
    return any(item.get(key) for item in (model, info) for key in ("remote_model", "remote_host"))


def advisory_profile(version: str, info: dict) -> tuple[dict, ByteBudget]:
    if version not in ADVISORY_VERSIONS:
        raise CompatibilityError(f"This release targets Ollama {OLLAMA_VERSION}. Use that version, or a previously validated runtime; this runtime has not been qualified for no-truncation review.")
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
