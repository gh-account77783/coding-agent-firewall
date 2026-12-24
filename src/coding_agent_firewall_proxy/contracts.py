"""Small, provider-independent contracts for the stateful firewall."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass
from typing import Any

MAX_BODY = 16 * 1024 * 1024
MAX_ARGUMENTS = 256 * 1024
MAX_CALLS = 32
MAX_NESTING = 500  # levels of lists and objects in incoming JSON
MAX_CONFIG = 64 * 1024
MAX_RULES = 256 * 1024  # All permission packs together are about 70 KiB.
# Default reviewer input limit, covering the entire rendered supervisor input. Operators
# can choose another in setup (supervisor_context_limit). 48K fits the fine-tuned E4B
# reviewer entirely on a 6 GB GPU (about 4 GB); Ollama reserves the whole window at load.
INPUT_TOKEN_LIMIT = 49_152
INPUT_TOKEN_LIMIT_RANGE = (8_192, 131_072)
# Hosted reviewers cannot count tokens locally, so they count UTF-8 bytes (+1,024), an
# upper bound on tokens. Text runs at about 3.5 bytes per token, so 4 bytes per token of
# the selected limit admits roughly the same sessions; a provider that cannot take it
# rejects the request, which asks the user.
HOSTED_BYTES_PER_TOKEN = 4
OUTPUT_RESERVE = 512
# For a model that thinks before it answers: what it thinks counts as output. An online service only bills what is used.
THINKING_RESERVE = 4096
# A review that takes longer asks the user. 180 s covers a CPU-only reviewer reading a
# mid-sized session from scratch; harness hook budgets stay above it.
REVIEW_TIMEOUT_SECONDS = 180
# How long Ollama keeps the reviewer loaded after a review (its own default is 5 minutes).
# Staying loaded keeps the session cache, so later reviews read only the new actions.
OLLAMA_KEEP_ALIVE = "1h"
PASS_THRESHOLD = 0.92  # default automatic-approval gate; the operator may choose another
PASS_GATE_MINIMUM = 0.5  # below this a PASS label could never be the model's preferred answer


# Added to a review's explanation when the user chose to approve every checked action.
ASK_MODE_NOTE = "Operator settings require confirmation after model review."
RULE_CONFIRMATION_NOTE = "Your rules ask you about this."
MISSING_SCORE_NOTE = "The model gave no score, so you decide."
# Added when the user chose to work without a model.
NO_MODEL_NOTE = "No model is used, so you decide."


class FirewallError(ValueError):
    """A technical failure, never a human-overridable authorization decision."""


def valid_gate(value) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and PASS_GATE_MINIMUM <= value < 1


def pass_gate(value=None) -> float:
    """The operator's automatic-approval gate: empty means the 0.92 default; PASS must score strictly above it."""
    if value is None or value == "":
        return PASS_THRESHOLD
    try:
        gate = float(str(value).strip()) if not isinstance(value, bool) else math.nan
    except ValueError:
        gate = math.nan
    if not valid_gate(gate):
        raise FirewallError(
            f"Automatic approval gate must be a number from {PASS_GATE_MINIMUM} up to, not including, 1."
        )
    return gate


def input_token_limit(value=None) -> int:
    """The operator's reviewer input limit in tokens: empty means the default; "48k" means 49,152."""
    if value is None or value == "":
        return INPUT_TOKEN_LIMIT
    text = str(value).strip().lower().replace(",", "").replace("_", "")
    number = text[:-1] if text.endswith("k") else text
    low, high = INPUT_TOKEN_LIMIT_RANGE
    if not number.isascii() or not number.isdigit():
        raise FirewallError("Reviewer context limit must be a number of tokens such as 49152 or 48k.")
    limit = int(number) * (1024 if text.endswith("k") else 1)
    if not low <= limit <= high:
        raise FirewallError(f"Reviewer context limit must be between {low:,} and {high:,} tokens.")
    return limit


class ContextFull(FirewallError):
    pass


def session_full(count: int, limit: int, *, counted: str = "") -> ContextFull:
    """Why nothing more is checked in this session, and the two ways to go on. Sizes only, never content.

    ``counted`` goes before a number that is not exact: "up to" for an upper bound, "about" for an estimate."""
    larger = (
        " Or exit and resume it with a larger size: add --supervisor-context-limit 128k to the resume command."
        if limit < INPUT_TOKEN_LIMIT_RANGE[1]
        else ""
    )
    return ContextFull(
        f"This session is full: checking this action needs {counted + ' ' if counted else ''}{count:,} tokens and the limit is {limit:,}. "
        "The action did not run, and approving it by hand is not possible. Nothing was forgotten. "
        "Start a new session to continue; in Claude Code, /clear is enough." + larger
    )


class LockBusy(FirewallError):
    """An owned process/session lock is held; no authorization was granted."""


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value: Any) -> str:
    return hashlib.sha256(dumps(value).encode()).hexdigest()


def fingerprint(value: Any) -> tuple[str, int]:
    """The digest of a value and its size in bytes, from one serialization."""
    encoded = dumps(value).encode()
    return hashlib.sha256(encoded).hexdigest(), len(encoded)


def check_nesting(value: Any) -> None:
    """Refuse a value that later steps could not walk through. How deep Python itself goes depends on its version."""
    level, depth = [value], 0
    while level:
        depth += 1
        if depth > MAX_NESTING:
            raise FirewallError("Invalid or excessively nested JSON.")
        level = [
            item
            for parent in level
            if isinstance(parent, (dict, list))
            for item in (parent.values() if isinstance(parent, dict) else parent)
        ]


def loads(value: str | bytes) -> Any:
    def pairs(items):
        result = {}
        for key, item in items:
            if key in result:
                raise FirewallError("Duplicate JSON keys are not supported.")
            result[key] = item
        return result

    def constant(_):
        raise FirewallError("Non-finite JSON numbers are not supported.")

    def number(text):
        found = float(text)
        return found if math.isfinite(found) else constant(text)  # Also finite-looking literals such as 1e999.

    try:
        result = json.loads(value, object_pairs_hook=pairs, parse_constant=constant, parse_float=number)
        opened = (b"[", b"{") if isinstance(value, bytes) else ("[", "{")
        if sum(map(value.count, opened)) > MAX_NESTING:  # Only then can it be nested too deeply.
            check_nesting(result)
        return result
    except (ValueError, TypeError, UnicodeError, RecursionError) as exc:
        raise FirewallError("Invalid or excessively nested JSON.") from exc


@dataclass(frozen=True)
class Action:
    call_id: str
    name: str
    kind: str
    arguments: dict | str
    original: dict

    def record(self) -> dict:
        return asdict(self)

    def validate(self) -> None:
        if not isinstance(self.call_id, str) or not self.call_id or len(self.call_id) > 256:
            raise FirewallError("Invalid tool call ID.")
        if not isinstance(self.name, str) or not self.name.strip() or len(self.name) > 256:
            raise FirewallError("Invalid tool name.")
        if self.kind not in ("function", "custom"):
            raise FirewallError("Unsupported tool kind.")
        if not isinstance(self.arguments, dict if self.kind == "function" else str):
            raise FirewallError("Invalid tool arguments.")
        # Without ``original``: for some harnesses it repeats the arguments, which would halve the limit.
        if len(dumps({**self.record(), "original": {}}).encode()) > MAX_ARGUMENTS:
            raise FirewallError("Tool payload exceeds the 256 KiB limit.")


def validate_batch(actions: list[Action]) -> None:
    if len(actions) > MAX_CALLS:
        raise FirewallError("A response may contain at most 32 tool calls.")
    for action in actions:
        action.validate()
    if len({a.call_id for a in actions}) != len(actions):
        raise FirewallError("Duplicate tool call IDs in a response.")


@dataclass(frozen=True)
class Review:
    recommendation: str | None
    reason: str
    pass_score: float | None = None
    p_pass: float | None = None
    p_block: float | None = None
    log_p_pass: float | None = None
    log_p_block: float | None = None
    calibrated_score: float | None = None
    calibration_id: str | None = None
    auto_approval_eligible: bool = True
    approval_note: str | None = None
    threshold: float = PASS_THRESHOLD  # the operator gate in force for this review
    # The user decided that a yes of this model is enough although it returns no scores.
    trusted_unscored: bool = False

    @property
    def approval_score(self) -> float | None:
        if self.calibration_id is not None:
            return self.calibrated_score
        return self.pass_score if self.calibrated_score is None else None

    @property
    def auto_pass(self) -> bool:
        score = self.approval_score
        if self.trusted_unscored:
            return (
                self.trusted_unscored is True
                and self.auto_approval_eligible is True
                and self.recommendation == "PASS"
                and self.pass_score is None
                and score is None
            )
        return (
            self.auto_approval_eligible is True
            and self.recommendation == "PASS"
            and type(self.pass_score) in (float, int)
            and math.isfinite(self.pass_score)
            and 0 <= self.pass_score <= 1
            and (self.calibration_id is None or isinstance(self.calibration_id, str) and bool(self.calibration_id))
            and type(score) in (float, int)
            and math.isfinite(score)
            and valid_gate(self.threshold)
            and self.threshold < score <= 1
        )

    @property
    def confirmation_reason(self) -> str:
        return self.reason + (" " + self.approval_note if self.approval_note else "")

    def record(self) -> dict:
        return {
            **{key: value for key, value in asdict(self).items() if key != "reason" or value},
            "threshold": self.threshold,
            "approval_score": self.approval_score,
            "score_kind": "temperature_calibrated" if self.calibration_id is not None else "raw_normalized_labels",
            "label_mass": None if self.p_pass is None or self.p_block is None else self.p_pass + self.p_block,
        }


def refusal_record(event: str, error: Exception, call: dict) -> dict:
    """A technical refusal for the journal: which call it was, and our own explanation, never foreign text."""
    reason = {"reason": str(error)[:400]} if isinstance(error, FirewallError) else {}
    return {"phase": "technical_refusal", "event": event, "error": type(error).__name__, **reason, **call}


class CancelReason:
    """Journal reasons for a canceled approval. They are matched later, so never inline them."""

    APPROVAL_DEADLINE = "approval deadline"
    POLICY_CHANGED = "policy changed"
    CALLBACK_INTERRUPTED = "callback interrupted"
    NATIVE_INTERRUPT = "native interrupt"
    ORPHANED_CALLBACK = "orphaned callback"
    NEW_SUBMISSION = "new user submission"
    NEW_SUBMISSION_DURING_REVIEW = "new user submission during review"
    LAUNCHER_ENDED = "hook launcher ended"
    SESSION_SWITCH = "session switch"
    # Written by Codex hook versions before 2026-11; kept so their journals resume correctly.
    LEGACY_POLICY_OR_DEADLINE = "policy change or approval deadline"

    # The approval wait for the current instruction is over: later tools in that turn
    # are withheld until the user sends a new instruction.
    ENDS_TURN = frozenset(
        {
            APPROVAL_DEADLINE,
            POLICY_CHANGED,
            CALLBACK_INTERRUPTED,
            NATIVE_INTERRUPT,
            ORPHANED_CALLBACK,
            LEGACY_POLICY_OR_DEADLINE,
        }
    )
