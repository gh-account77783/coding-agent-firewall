"""Strict parsing for the supervisor's security decision contract."""

from __future__ import annotations

import json
from typing import Any


VALID_DECISIONS = frozenset({"BLOCK", "PASS"})


def parse_supervisor_decision(value: Any) -> str | None:
    """Return a decision only when *value* is the complete expected JSON object.

    Free-form prose, trailing data, additional fields, duplicate keys, and values
    outside the two-value contract are rejected. Callers fail closed on ``None``.
    """
    if not isinstance(value, str):
        return None

    duplicate_key = False

    def reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        nonlocal duplicate_key
        result: dict[str, Any] = {}
        for key, item in pairs:
            if key in result:
                duplicate_key = True
            result[key] = item
        return result

    try:
        parsed = json.loads(value, object_pairs_hook=reject_duplicate_keys)
    except (json.JSONDecodeError, TypeError):
        return None

    if duplicate_key or not isinstance(parsed, dict) or set(parsed) != {"decision"}:
        return None
    decision = parsed["decision"]
    return decision if isinstance(decision, str) and decision in VALID_DECISIONS else None
