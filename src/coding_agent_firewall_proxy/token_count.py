"""Text-only token accounting for the locally validated Gemma deployment.

Vocabulary comes from local Ollama metadata, never a bundled model or HF download.
This is deliberately a pinned adapter, not a generic chat-template interpreter.
"""

from __future__ import annotations

from .contracts import digest

MODEL_DIGEST = "c6eb396dbd5992bbe3f5cdb947e8bbc0ee413d7c17e2beaae69f5d569cf982eb"
# Historical reference measurements only; these values are not runtime permission gates.
OLLAMA_VERSION = "0.40.16"
VALIDATED_OLLAMA_VERSIONS = frozenset({"0.33.2", "0.33.3", "0.40.13", OLLAMA_VERSION})
RUNNER_BUILDS = {
    "0.33.2": "b1-d222767c7",
    "0.33.3": "b1-0f3a71be1",
    "0.40.13": "b1-39febd2ad",
    "0.40.16": "b1-6c01da627",
}
TOKENIZER_HASH = "29ad10434e2ea977998a02228a409e289c83e480a4d90009ff94c91fd94c7274"
PROFILE = "gemma4-e4b-ollama-text-v1"


def conservative_count(messages: list[dict]) -> int:
    """Existing byte-based fallback; never describe it as exact tokens."""
    return sum(len(m["content"].encode()) for m in messages) + 1024


def render_gemma(messages: list[dict]) -> str:
    # Only the proxy's two-message, text-only, think:false contract is supported.
    if (
        len(messages) != 2
        or [m.get("role") for m in messages] != ["system", "user"]
        or any(
            set(m) != {"role", "content"}
            or not isinstance(m["content"], str)
            or not m["content"].isascii()
            or not m["content"].strip()
            for m in messages
        )
    ):
        raise ValueError("Unsupported supervisor message shape for the validated tokenizer.")
    # ASCII strip matches Go strings.TrimSpace here except the four ASCII control
    # separators Python also strips. Do not normalize any internal whitespace.
    system, user = (m["content"].strip(" \t\n\r\v\f") for m in messages)
    return "<bos><|turn>system\n" + system + "<turn|>\n<|turn>user\n" + user + "<turn|>\n<|turn>model\n"


class GemmaCounter:
    profile = PROFILE

    def __init__(self, model_info: dict):
        metadata = {k: v for k, v in model_info.items() if k.startswith("tokenizer.")}
        if digest(metadata) != TOKENIZER_HASH:
            raise ValueError("Installed tokenizer differs from the validated Gemma profile.")
        # Imported lazily: deterministic rules retain the conservative guard if
        # local metadata is unavailable. No model inference is used for counting.
        from tokenizers import AddedToken, Regex, Tokenizer, models, normalizers, pre_tokenizers

        tokens = metadata["tokenizer.ggml.tokens"]
        types = metadata["tokenizer.ggml.token_type"]
        merges = metadata["tokenizer.ggml.merges"]
        self.tokenizer = Tokenizer(
            models.BPE(
                vocab={piece: i for i, piece in enumerate(tokens)},
                merges=[tuple(pair.split(" ", 1)) for pair in merges],
                unk_token="<unk>",
                byte_fallback=True,
            )
        )
        self.tokenizer.normalizer = normalizers.Replace(" ", "\u2581")
        self.tokenizer.pre_tokenizer = pre_tokenizers.Split(Regex(r"[^\n]+|[\n]+"), "isolated")
        self.tokenizer.add_special_tokens(
            [
                AddedToken(piece, normalized=False, special=True)
                for piece, kind in zip(tokens, types, strict=True)
                if kind in (3, 4)
            ]
        )
        # tokenizers 1.0 encodes only through a compiled copy, made after all settings above.
        self.encode = self.tokenizer.compile().encode if hasattr(self.tokenizer, "compile") else self.tokenizer.encode
        self.counted = ("", 0)

    def count(self, messages: list[dict]) -> int:
        # Exactly one BOS: Ollama removes the renderer BOS and llama.cpp adds it
        # back. Encoding the complete rendered text without automatic specials
        # reproduces that path. Never add another BOS or enable truncation.
        text = render_gemma(messages)
        if text != self.counted[0]:  # Every review counts the same text twice: for the budget and before sending.
            self.counted = (text, len(self.encode(text, add_special_tokens=False).ids))
        return self.counted[1]
