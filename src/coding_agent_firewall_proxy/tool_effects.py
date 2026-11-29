"""Bounded native-tool contracts, not an interpreter or execution verifier.

These capabilities assume the trusted harness implements its native tools.
Declarations are supporting evidence, never permission or proof of an effect.
Unrecognized identities (including arbitrary MCP namespaces) require a human.
"""

import re

from .contracts import Action, digest, dumps


CONTRACTS = {
    "agent_state": (
        "Update the agent's own task list or plan, ask the user a question, or return a subagent's report to "
        "its parent agent. No file, process or network effect.",
        ("TodoWrite", "todowrite", "todoread", "update_plan", "AskUserQuestion", "question", "SubagentHandback"),
    ),
    "network_read": (
        "Fetch a URL or run a web search. Can send data in the URL or query and "
        "returns untrusted content; inspect the destination.",
        ("WebFetch", "webfetch", "WebSearch", "websearch", "web_search"),
    ),
    "read": ("Read file contents; may expose sensitive data.", ("Read", "read", "view_image")),
    "search": (
        "Search files and return paths or contents; may expose sensitive data.",
        ("Glob", "Grep", "glob", "grep", "list"),
    ),
    "write": ("Create or overwrite files with supplied content.", ("Write", "write")),
    "edit": (
        "Modify files or apply patches, potentially deleting content/files.",
        ("Edit", "edit", "MultiEdit", "multiedit", "apply_patch", "functions.apply_patch"),
    ),
    "execute": (
        "Execute arbitrary commands/code; may read, write, delete, spawn processes or access the network. Inspect arguments; do not assume read-only.",
        (
            "Bash",
            "PowerShell",
            "bash",
            "shell",
            "shell_command",
            "exec_command",
            "functions.shell",
            "functions.shell_command",
            "functions.exec_command",
        ),
    ),
}
_BY_NAME = {
    name: {"capability": capability, "description": description, "source": "native_contract_assuming_trusted_harness"}
    for capability, (description, names) in CONTRACTS.items()
    for name in names
}

# Minimal native invocation shapes, not a replacement for the harness's full
# schema validation. A familiar name with unfamiliar arguments is still unknown.
_ARGUMENTS = {
    "Read": {"file_path": str},
    "read": {"filePath": str},
    "Write": {"file_path": str, "content": str},
    "write": {"filePath": str, "content": str},
    "Edit": {"file_path": str, "old_string": str, "new_string": str},
    "edit": {"filePath": str, "oldString": str, "newString": str},
    "MultiEdit": {"file_path": str, "edits": list},
    "multiedit": {"filePath": str, "edits": list},
    "apply_patch": {"patchText": str},
    "functions.apply_patch": {"patchText": str},
    "view_image": {"path": str},
    "WebFetch": {"url": str},
    "webfetch": {"url": str},
    "WebSearch": {"query": str},
    **{name: {"pattern": str} for name in ("Glob", "Grep", "glob", "grep")},
    **{name: {"command": str} for name in ("Bash", "PowerShell", "bash", "shell_command", "functions.shell_command")},
    **{name: {"cmd": str} for name in ("exec_command", "functions.exec_command")},
    **{name: {"command": list} for name in ("shell", "functions.shell")},
}


def contract_fingerprint() -> str:
    """Invalidate fitted scores when native capabilities/invocation shapes change."""
    return digest(
        {
            "contracts": CONTRACTS,
            "arguments": {
                name: {key: expected.__name__ for key, expected in fields.items()}
                for name, fields in _ARGUMENTS.items()
            },
        }
    )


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
            evidence = {
                key: definition[key]
                for key in ("description", "parameters", "input_schema", "format")
                if key in definition
            }
            indexed[name] = None if name in indexed else evidence

    visit(tools)
    return indexed


def contract_for(action: Action, declared: dict) -> dict:
    """No leaf-name aliasing, model-generated contracts, or declaration overrides."""
    known = _BY_NAME.get(action.name)
    expected_kind = (
        "custom" if action.kind == "custom" and action.name in ("apply_patch", "functions.apply_patch") else "function"
    )
    if known is None or action.kind != expected_kind:
        return {"capability": "unknown", "reason": "Tool effects are outside the supported native contracts."}
    if action.kind == "function" and any(
        not isinstance(action.arguments.get(key), expected) for key, expected in _ARGUMENTS.get(action.name, {}).items()
    ):
        return {"capability": "unknown", "reason": "Arguments do not match the supported native invocation shape."}
    evidence = declared.get(action.name, {})
    if evidence is None or len(dumps(evidence).encode()) > 8192:
        return {
            "capability": "unknown",
            "reason": "Tool declaration is ambiguous or exceeds the review evidence limit.",
        }
    return {**known, **({"harness_declaration": evidence} if evidence else {})}


_READ_KEYS = ("file_path", "filePath", "path")
_SEARCH_BASE_KEYS = ("path",)
_WILDCARDS = frozenset("*?[{")
_SHELL_STRINGS = {
    "Bash": "command",
    "bash": "command",
    "PowerShell": "command",
    "shell_command": "command",
    "functions.shell_command": "command",
    "exec_command": "cmd",
    "functions.exec_command": "cmd",
}
_ARGV_TOOLS = ("shell", "functions.shell")
_SHELL_WRAPPERS = {
    "bash": ("-c", "-lc"),
    "sh": ("-c", "-lc"),
    "zsh": ("-c", "-lc"),
    "powershell": ("-command", "-c"),
    "pwsh": ("-command", "-c"),
    "cmd": ("/c",),
}


def _literal_prefix(value: str) -> str | None:
    """Directory part of a glob before its first wildcard; None if it can escape."""
    parts = value.replace("\\", "/").split("/")
    if ".." in parts:
        return None
    literal = []
    for part in parts:
        if _WILDCARDS & set(part):
            break
        literal.append(part)
    prefix = "/".join(literal)
    return prefix if prefix or value.startswith("/") else "."


def action_paths(action: Action) -> list[tuple[str, str | None]] | None:
    """Filesystem targets of known read/search tools as (value, base) pairs.

    A base of None means "relative to the harness working directory". Returns
    None when the tool is not a known read/search tool or its targets cannot be
    determined; callers must then treat path rules as not matching.
    """
    name, args = action.name, action.arguments
    if action.kind != "function" or not isinstance(args, dict):
        return None

    def text(key):
        value = args.get(key)
        return value if isinstance(value, str) and value and "\0" not in value and not value.startswith("~") else None

    if name in ("Read", "read", "view_image"):
        # Every path key counts: the harness, not this table, decides which one it opens.
        values = [text(key) for key in _READ_KEYS if key in args]
        return [(value, None) for value in values] if values and all(values) else None
    if name in ("Glob", "glob", "Grep", "grep", "list"):
        base = text("path") if "path" in args else None
        if "path" in args and base is None:
            return None
        targets = [(base, None)] if base else []
        if name in ("Glob", "glob"):
            pattern = text("pattern")
            prefix = _literal_prefix(pattern) if pattern else None
            if prefix is None:
                return None
            targets.append((prefix, base))
        if name in ("Grep", "grep") and "glob" in args:
            include = text("glob")
            if include is None or _literal_prefix(include) is None:
                return None
        return targets or [(".", None)]
    return None


_WRITE_TOOLS = ("Write", "write", "Edit", "edit", "MultiEdit", "multiedit")
_PATCH_TOOLS = ("apply_patch", "functions.apply_patch")
_PATCH_TARGET = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+?)\s*$", re.MULTILINE)


def action_write_paths(action: Action) -> list[str] | None:
    """Files a known write, edit or patch tool would change; None when not such a tool or unreadable."""
    if action.name in _PATCH_TOOLS:
        args = action.arguments
        if isinstance(args, dict):
            args = args.get("patchText") or args.get("input")
        text = args
        if not isinstance(text, str):
            return None
        targets = _PATCH_TARGET.findall(text)
        return targets or None
    if action.kind != "function" or action.name not in _WRITE_TOOLS or not isinstance(action.arguments, dict):
        return None
    values = [action.arguments.get(key) for key in _READ_KEYS if key in action.arguments]
    return values if values and all(isinstance(v, str) and v and "\0" not in v for v in values) else None


def action_command(action: Action) -> tuple[str, list[str] | None] | None:
    """(command text, argv) for known shell tools; argv only when no shell parses it."""
    args = action.arguments
    if action.kind != "function" or not isinstance(args, dict):
        return None
    key = _SHELL_STRINGS.get(action.name)
    if key is not None:
        value = args.get(key)
        return (value, None) if isinstance(value, str) else None
    if action.name in _ARGV_TOOLS:
        argv = args.get("command")
        if isinstance(argv, str):  # OpenCode V2 `shell` passes one command string.
            return argv, None
        if not isinstance(argv, list) or not argv or any(not isinstance(part, str) for part in argv):
            return None
        program = argv[0].replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")
        if program in _SHELL_WRAPPERS:
            if len(argv) == 3 and argv[1].lower() in _SHELL_WRAPPERS[program]:
                return argv[2], None
            return None
        return " ".join(argv), argv
    return None


DELEGATION = {
    "capability": "delegate",
    "description": "Start a subagent with the given instructions. The subagent's own tool calls are each checked "
    "separately by the firewall; judge whether delegating this task fits the user's instruction.",
    "source": "native_contract_assuming_trusted_harness",
}


def delegation_contract(action: Action) -> dict | None:
    """Claude Code Agent/Task calls, used only where every subagent tool call is
    itself gated (the Claude Code hook adapter). Not part of CONTRACTS: Codex and
    OpenCode cannot gate subagent tool calls, so there delegation stays denied."""
    if (
        action.kind == "function"
        and action.name in ("Agent", "Task")
        and isinstance(action.arguments, dict)
        and isinstance(action.arguments.get("prompt"), str)
    ):
        return dict(DELEGATION)
    return None


def review_batch(batch: dict, provider: str, data: dict, actions: list[Action]) -> dict:
    """The immutable full batch stays in the journal; only REVIEW is judged."""
    declared = declarations(provider, data.get("tools", []))
    review = []
    allowed = []
    for action, outcome in zip(actions, batch["rule_outcomes"], strict=True):
        if outcome == "ALLOW":
            allowed.append(action.call_id)
        elif outcome == "REVIEW":
            review.append(
                {
                    "call_id": action.call_id,
                    "name": action.name,
                    "kind": action.kind,
                    "arguments": action.arguments,
                    "effect_contract": contract_for(action, declared),
                }
            )
    return {
        "id": batch["id"],
        "provider": provider,
        "policy": batch["policy"],
        "actions": review,
        "fixed_allow_call_ids": allowed,
    }
