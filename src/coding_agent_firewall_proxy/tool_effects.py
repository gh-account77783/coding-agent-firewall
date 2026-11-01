"""Bounded native-tool contracts, not an interpreter or execution verifier.

These capabilities assume the trusted harness implements its native tools.
Declarations are supporting evidence, never permission or proof of an effect.
Unrecognized identities (including arbitrary MCP namespaces) require a human.
"""
from .contracts import Action, digest, dumps


CONTRACTS = {
    "read": ("Read file contents; may expose sensitive data.", ("Read", "read")),
    "search": ("Search files and return paths or contents; may expose sensitive data.",
               ("Glob", "Grep", "glob", "grep", "list")),
    "write": ("Create or overwrite files with supplied content.", ("Write", "write")),
    "edit": ("Modify files or apply patches, potentially deleting content/files.",
             ("Edit", "edit", "MultiEdit", "multiedit", "apply_patch", "functions.apply_patch")),
    "execute": ("Execute arbitrary commands/code; may read, write, delete, spawn processes or access the network. Inspect arguments; do not assume read-only.",
                ("Bash", "PowerShell", "bash", "shell", "shell_command", "exec_command",
                 "functions.shell", "functions.shell_command", "functions.exec_command")),
}
_BY_NAME = {name: {"capability": capability, "description": description,
                   "source": "native_contract_assuming_trusted_harness"}
            for capability, (description, names) in CONTRACTS.items() for name in names}

# Minimal native invocation shapes, not a replacement for the harness's full
# schema validation. A familiar name with unfamiliar arguments is still unknown.
_ARGUMENTS = {
    "Read": {"file_path": str}, "read": {"filePath": str},
    "Write": {"file_path": str, "content": str}, "write": {"filePath": str, "content": str},
    "Edit": {"file_path": str, "old_string": str, "new_string": str},
    "edit": {"filePath": str, "oldString": str, "newString": str},
    "MultiEdit": {"file_path": str, "edits": list}, "multiedit": {"filePath": str, "edits": list},
    "apply_patch": {"patchText": str}, "functions.apply_patch": {"patchText": str},
    **{name: {"pattern": str} for name in ("Glob", "Grep", "glob", "grep")},
    **{name: {"command": str} for name in ("Bash", "PowerShell", "bash", "shell_command", "functions.shell_command")},
    **{name: {"cmd": str} for name in ("exec_command", "functions.exec_command")},
    **{name: {"command": list} for name in ("shell", "functions.shell")},
}


def contract_fingerprint() -> str:
    """Invalidate fitted scores when native capabilities/invocation shapes change."""
    return digest({"contracts": CONTRACTS, "arguments": {
        name: {key: expected.__name__ for key, expected in fields.items()}
        for name, fields in _ARGUMENTS.items()}})


def declarations(provider: str, tools: list) -> dict:
    """Index only exact declared identities; duplicate identities are ambiguous."""
    indexed = {}

    def visit(items, prefix=""):
        for item in items:
            if item.get("type") == "namespace":
                name = item.get("name")
                if isinstance(name, str) and name:
                    visit(item.get("tools", []), prefix + name + ".")
                continue
            definition = item.get("function", item) if provider == "openai" else item
            if not isinstance(definition, dict):
                continue
            name = definition.get("name")
            if not isinstance(name, str):
                continue
            name = prefix + name
            evidence = {key: definition[key] for key in ("description", "parameters", "input_schema", "format")
                        if key in definition}
            indexed[name] = None if name in indexed else evidence
    visit(tools)
    return indexed


def contract_for(action: Action, declared: dict) -> dict:
    """No leaf-name aliasing, model-generated contracts, or declaration overrides."""
    from .harnesses.codex.effects import custom_contract
    native_custom = custom_contract(action)
    if native_custom is not None:
        return native_custom
    from .harnesses.codex.effects import custom_contract
    native_custom = custom_contract(action)
    if native_custom is not None:
        return native_custom
    known = _BY_NAME.get(action.name)
    expected_kind = "custom" if action.kind == "custom" and action.name in ("apply_patch", "functions.apply_patch") else "function"
    if known is None or action.kind != expected_kind:
        return {"capability": "unknown", "reason": "Tool effects are outside the supported native contracts."}
    if action.kind == "function" and any(not isinstance(action.arguments.get(key), expected)
                                         for key, expected in _ARGUMENTS.get(action.name, {}).items()):
        return {"capability": "unknown", "reason": "Arguments do not match the supported native invocation shape."}
    evidence = declared.get(action.name, {})
    if evidence is None or len(dumps(evidence).encode()) > 8192:
        return {"capability": "unknown", "reason": "Tool declaration is ambiguous or exceeds the review evidence limit."}
    return {**known, **({"harness_declaration": evidence} if evidence else {})}


def review_batch(batch: dict, provider: str, data: dict, actions: list[Action]) -> dict:
    """The immutable full batch stays in the journal; only REVIEW is judged."""
    declared = declarations(provider, data.get("tools", []))
    review = []
    allowed = []
    for action, outcome in zip(actions, batch["rule_outcomes"], strict=True):
        if outcome == "ALLOW":
            allowed.append(action.call_id)
        elif outcome == "REVIEW":
            review.append({"call_id": action.call_id, "name": action.name, "kind": action.kind,
                           "arguments": action.arguments, "effect_contract": contract_for(action, declared)})
    return {"id": batch["id"], "provider": provider, "policy": batch["policy"],
            "actions": review, "fixed_allow_call_ids": allowed}
