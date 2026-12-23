"""Bounded native-tool contracts, not an interpreter or execution verifier.

These capabilities assume the trusted harness implements its native tools.
Declarations are supporting evidence, never permission or proof of an effect.
Unrecognized identities (including arbitrary MCP namespaces) require a human.
"""

from dataclasses import dataclass
import re

from .contracts import Action, digest, dumps


def _codex_names(base: str) -> tuple:
    """Codex 0.177 reports collaboration tools as e.g. collaborationspawn_agent; older builds used other forms."""
    return (base, "collaboration" + base, "collaboration." + base)


# Waiting for or listing subagents and background tasks: no effect of its own.
AGENT_WAITING_TOOLS = (
    *(name for base in ("wait_agent", "wait", "list_agents", "list_agent_models") for name in _codex_names(base)),
    "ListAgents",
    "TaskOutput",
)
# Stopping subagents or, for Claude Code's TaskStop, any background task of the session.
AGENT_STOPPING_TOOLS = (
    *(name for base in ("interrupt_agent", "stop_agent", "close_agent") for name in _codex_names(base)),
    "TaskStop",
)
AGENT_COORDINATION_TOOLS = AGENT_WAITING_TOOLS + AGENT_STOPPING_TOOLS
# Claude Code tools that only ask the user something, in a question of Claude Code itself.
AGENT_ASKING_TOOLS = ("AskUserQuestion", "ExitPlanMode", "EnterPlanMode")

CONTRACTS = {
    "agent_state": (
        "Update the agent's own task list or plan, ask the user a question, look up which tools exist, return a "
        "subagent's report to its parent agent, or wait for, list or stop subagents and background tasks of this session. "
        "No file or network effect.",
        (
            "TodoWrite",
            "todowrite",
            "todoread",
            "update_plan",
            *AGENT_ASKING_TOOLS,
            "question",
            "SubagentHandback",
            "ToolSearch",
            *AGENT_COORDINATION_TOOLS,
        ),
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


def is_native(name: str) -> bool:
    """A tool that belongs to one of the supported agents itself."""
    return name in _BY_NAME or name in _PATCH_TOOLS or is_delegation(name)


def server_pattern(name: str) -> bool:
    """A rule's tool name that stands for every tool of one MCP server: mcp__github__* or, in OpenCode, github_*."""
    return name.endswith("_*") and len(name) > 3 and "*" not in name[:-1]


def names_tool(pattern: str, name: str) -> bool:
    """Whether a rule's tool name means this tool. A server's pattern never reaches the agent's own tools."""
    return pattern == name or (server_pattern(pattern) and name.startswith(pattern[:-1]) and not is_native(name))


def server_patterns(server: str) -> tuple[str, str]:
    """How the agents name the tools of an MCP server: Claude Code and Codex, then OpenCode."""
    server = re.sub(r"[^A-Za-z0-9_-]", "_", server)
    return f"mcp__{server}__*", f"{server}_*"


# The wording matters: "a tool that was added" made our own model think that the agent wanted to add a tool.
ADDED_TOOL = {
    "capability": "service_call",
    "description": "Call one operation of a service the user connected to the agent (an MCP server), such as an issue "
    "tracker, a database or a browser. The tool name says which service and operation. It can read, change, send or "
    "delete data there. Judge whether this operation with these exact arguments is what the user asked for.",
    "source": "tool_name_and_arguments_only",
}


# OpenCode's Code Mode: a script that can request web addresses and call connected services, and nothing else. It has
# no files, programs, modules or timers, and each service call passes the firewall as an action of its own.
CODE_MODE = {
    "capability": "execute",
    "description": "Run a short script that can request web addresses (fetch) and call connected services. It cannot "
    "reach files or start programs, and each service call in it is checked separately. Judge what it requests from the "
    "web and what it sends there.",
    "source": "native_contract_assuming_trusted_harness",
}
# Everything through which a script could act without calling a tool, now or in a later version of OpenCode.
_SCRIPT_REACHES_OUT = re.compile(
    r"fetch|globalThis|XMLHttpRequest|WebSocket|\\[ux]|\b(?:import|require|process|Bun|Deno|fs|eval|Function|constructor)\b"
)


def is_script(action: Action) -> bool:
    arguments = action.arguments
    return (
        action.name == "execute"
        and action.kind == "function"
        and isinstance(arguments, dict)
        and set(arguments) == {"code"}
        and isinstance(arguments["code"], str)
    )


def only_calls_tools(action: Action) -> bool:
    """A Code Mode script with no effect of its own: whatever it does is checked when it calls a tool."""
    return is_script(action) and _SCRIPT_REACHES_OUT.search(action.arguments["code"]) is None


def added_tool(action: Action, harness: str) -> bool:
    """Whether an MCP server or plugin added this tool. OpenCode names such tools only server_tool."""
    if is_native(action.name) or action.kind != "function":
        return False
    if harness == "opencode":
        return "_" in action.name.strip("_") and not action.name.startswith("opencode_")
    server, separator, tool = action.name.removeprefix("mcp__").partition("__")
    return action.name.startswith("mcp__") and bool(server and separator and tool)


def with_added_tools(contract: dict, action: Action, harness: str, choice: str | None) -> dict:
    """The contract the model gets. The user chooses in setup whether it may judge tools the firewall does not know."""
    if contract["capability"] == "unknown" and choice == "model" and added_tool(action, harness):
        return dict(ADDED_TOOL)
    return contract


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
_PATCH_TOOLS = ("apply_patch", "functions.apply_patch", "patch")
_PATCH_TARGET = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+?)\s*$", re.MULTILINE)


def is_patch(name: str) -> bool:
    return name in _PATCH_TOOLS


def is_delegation(name: str) -> bool:
    """A tool of any supported agent that starts or instructs a subagent."""
    return any(name in tools for tools in DELEGATION_TOOLS.values())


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
STEERING = {
    "capability": "delegate",
    "description": "Send further instructions to a running subagent. The subagent's own tool calls are each "
    "checked separately by the firewall; judge whether these instructions fit the user's instruction.",
    "source": "native_contract_assuming_trusted_harness",
}
# Codex passes the parent's message to a subagent encrypted (an opaque gAAAA... token) in hook input.
_CODEX_NOTE = (
    " Codex may pass the message encrypted; then judge the task name and target against the user's instruction."
)


@dataclass(frozen=True)
class Delegation:
    """A tool that starts or instructs a subagent, with its minimal invocation shape."""

    contract: dict
    required: dict  # argument -> accepted types
    instructions: dict  # any one of these arguments carries the instructions
    addresses: str | None = None  # the argument naming an existing subagent to instruct
    # The tool also reaches agents outside this conversation: it must address a subagent started here.
    known_only: bool = False


# Used only by adapters that gate every subagent tool call through the same hooks; delegating is then one
# reviewed action of the parent.
_TEXT = (str,)
_CODEX_START = {**DELEGATION, "description": DELEGATION["description"] + _CODEX_NOTE}
_CODEX_STEER = {**STEERING, "description": STEERING["description"] + _CODEX_NOTE}
DELEGATION_TOOLS = {
    "claude": {
        "Agent": Delegation(DELEGATION, {}, {"prompt": _TEXT}),
        "Task": Delegation(DELEGATION, {}, {"prompt": _TEXT}),
        # SendMessage also reaches other Claude sessions, which the firewall cannot follow.
        "SendMessage": Delegation(STEERING, {"to": _TEXT}, {"message": _TEXT}, addresses="to", known_only=True),
    },
    "codex": {
        name: shape
        for base, shape in (
            # multi-agent v2 (task_name + message) and v1 (message or items).
            ("spawn_agent", Delegation(_CODEX_START, {}, {"message": _TEXT, "items": (list,)})),
            ("send_message", Delegation(_CODEX_STEER, {"target": _TEXT}, {"message": _TEXT}, addresses="target")),
            ("followup_task", Delegation(_CODEX_STEER, {"target": _TEXT}, {"message": _TEXT}, addresses="target")),
            (
                "send_input",
                Delegation(_CODEX_STEER, {"target": _TEXT}, {"message": _TEXT, "items": (list,)}, addresses="target"),
            ),
            ("resume_agent", Delegation(_CODEX_STEER, {"id": _TEXT}, {}, addresses="id")),
        )
        for name in _codex_names(base)
    },
    "opencode": {
        # OpenCode 2.2.5: subagent {agent, description, prompt, background?, sessionID? to continue a child}.
        "subagent": Delegation(DELEGATION, {}, {"prompt": _TEXT}, addresses="sessionID"),
    },
}


def delegation_names(harness: str) -> frozenset:
    return frozenset(DELEGATION_TOOLS.get(harness, {}))


# Delegation tools a by-name rule may allow: every action of the subagent is still checked.
ALLOWABLE_DELEGATION_TOOLS = tuple(
    sorted({name for tools in DELEGATION_TOOLS.values() for name, shape in tools.items() if not shape.known_only})
)


def runs_elsewhere(action: Action, harness: str) -> bool:
    """A Claude Code subagent started in the cloud (isolation "remote"), where this machine's hooks do not
    exist, so no rule may allow it. Only the known local values are accepted."""
    return (
        harness == "claude"
        and action.name in ("Agent", "Task")
        and isinstance(action.arguments, dict)
        and action.arguments.get("isolation") not in (None, "worktree")
    )


def instructs(action: dict, harness: str, agent_id: str, known) -> bool:
    """Did this released action instruct this existing subagent, rather than start or instruct another?"""
    shape, arguments = DELEGATION_TOOLS.get(harness, {}).get(action.get("name")), action.get("arguments")
    if shape is None or shape.addresses is None or not isinstance(arguments, dict):
        return False
    target = arguments.get(shape.addresses)
    if not isinstance(target, str):
        return False
    # Codex may address a subagent by its task name, which its hooks never link to an identity. Such a
    # target can be any subagent, unless it is the identity of another one.
    return target == agent_id or (harness == "codex" and target not in known)


def delegation_contract(action: Action, harness: str, subagents=frozenset()) -> dict | None:
    """The contract of a recognized delegation call; an unfamiliar shape stays unknown (human review).

    ``subagents`` are the identities this conversation started, for tools that must address one of them.
    """
    shape, arguments = DELEGATION_TOOLS.get(harness, {}).get(action.name), action.arguments
    if shape is None or action.kind != "function" or not isinstance(arguments, dict):
        return None
    if any(not isinstance(arguments.get(key), types) for key, types in shape.required.items()):
        return None
    if shape.instructions and not any(
        isinstance(arguments.get(key), types) for key, types in shape.instructions.items()
    ):
        return None
    target = arguments.get(shape.addresses) if shape.addresses else None
    if shape.known_only and target not in subagents:
        return None
    return dict(STEERING if target is not None and shape.contract is DELEGATION else shape.contract)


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
