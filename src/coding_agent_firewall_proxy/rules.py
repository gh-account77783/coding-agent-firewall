"""Declarative exact-match rules. No shell parsing, globs, regexes or code execution."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .contracts import Action, FirewallError, MAX_CONFIG, digest, dumps, loads

DEFAULT_RULES = {"version": 1, "allow": [], "ask": [], "deny": []}


def read_small(path: Path, *, label="Policy/rules") -> str:
    try:
        with path.open("rb") as source:
            raw = source.read(MAX_CONFIG + 1)
        if len(raw) > MAX_CONFIG:
            raise FirewallError(f"{label} file exceeds 64 KiB.")
        return raw.decode("utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise FirewallError(f"Cannot read the selected {label.lower()} file.") from exc


@dataclass(frozen=True)
class Policy:
    rules: dict
    text: str
    version: str

    @classmethod
    def load(cls, rules_path: Path | None, policy_path: Path | None) -> Policy:
        rules = loads(read_small(rules_path)) if rules_path is not None else DEFAULT_RULES
        text = read_small(policy_path) if policy_path is not None else ""
        validate_rules(rules)
        return cls(rules, text, digest({"rules": rules, "policy": text}))

    def decide(self, action: Action) -> str:
        for bucket, outcome in (("deny", "DENY"), ("ask", "REVIEW"), ("allow", "ALLOW")):
            if any(matches(rule, action) for rule in self.rules[bucket]):
                return outcome
        return "REVIEW"


def validate_rules(rules: dict) -> None:
    if (not isinstance(rules, dict) or set(rules) != set(DEFAULT_RULES)
            or type(rules["version"]) is not int or rules["version"] != 1):
        raise FirewallError("Rules require version: 1 and allow, ask, deny arrays only.")
    for bucket in ("allow", "ask", "deny"):
        if not isinstance(rules[bucket], list) or len(rules[bucket]) > 256:
            raise FirewallError("Rule buckets must be arrays of at most 256 rules.")
        for rule in rules[bucket]:
            if (not isinstance(rule, dict) or not {"tool", "kind"} <= rule.keys()
                    or not set(rule) <= {"tool", "kind", "arguments", "constraints"}
                    or not isinstance(rule["tool"], str) or not rule["tool"].strip()
                    or rule["kind"] not in ("function", "custom")):
                raise FirewallError("A rule requires exact tool and kind, with optional arguments or constraints.")
            if "arguments" in rule and "constraints" in rule:
                raise FirewallError("Use either exact whole arguments or field constraints, not both.")
            if "arguments" in rule and not isinstance(rule["arguments"], dict if rule["kind"] == "function" else str):
                raise FirewallError("Rule argument type does not match tool kind.")
            if "constraints" in rule:
                constraints = rule["constraints"]
                if rule["kind"] != "function" or not isinstance(constraints, dict) or not constraints:
                    raise FirewallError("Field constraints require a nonempty function-argument object.")
                for value in constraints.values():
                    if not isinstance(value, dict) or len(value) != 1 or next(iter(value)) not in ("equals", "one_of"):
                        raise FirewallError("Constraint operators are equals and one_of only.")
                    if "one_of" in value and (not isinstance(value["one_of"], list) or not value["one_of"]):
                        raise FirewallError("one_of requires a nonempty array.")


def matches(rule: dict, action: Action) -> bool:
    if rule["tool"] != action.name or rule["kind"] != action.kind:
        return False
    if "arguments" in rule:
        return dumps(rule["arguments"]) == dumps(action.arguments)
    for key, condition in rule.get("constraints", {}).items():
        if key not in action.arguments:
            return False
        candidates = condition.get("one_of", [condition.get("equals")])
        if not any(dumps(action.arguments[key]) == dumps(item) for item in candidates):
            return False
    return True
