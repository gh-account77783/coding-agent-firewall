"""Recommended permission packs offered by setup/configure.

Each pack expands to ordinary version-2 rules labelled with ``"pack"`` so a
later configure run can show and change the selection. Packs only cover tool
names known to the supported harnesses; other tools are unaffected.
"""

from __future__ import annotations

import copy

from .rules import BUCKETS
from .tool_effects import AGENT_COORDINATION_TOOLS, ALLOWABLE_DELEGATION_TOOLS

AGENT_BOOKKEEPING_TOOLS = ("TodoWrite", "todowrite", "todoread", "update_plan", "SubagentHandback")
# Waiting for, listing and stopping the session's own subagents and background tasks.
AGENT_STATE_TOOLS = AGENT_BOOKKEEPING_TOOLS + AGENT_COORDINATION_TOOLS
# Grep/grep search file contents, so their output can include secret-file lines
# (for example a search for API_KEY). They stay with review, not this pack.
READ_TOOLS = ("Read", "read", "view_image", "Glob", "glob", "list")
SECRET_READ_TOOLS = ("Read", "read", "view_image", "Grep", "grep")
SHELL_TOOLS = (
    "Bash",
    "bash",
    "PowerShell",
    "shell",
    "functions.shell",
    "shell_command",
    "functions.shell_command",
    "exec_command",
    "functions.exec_command",
)
WEB_TOOLS = ("WebFetch", "webfetch", "WebSearch", "websearch", "web_search")
WRITE_TOOLS = ("Write", "write", "Edit", "edit", "MultiEdit", "multiedit")
PATCH_TOOLS = ("apply_patch", "functions.apply_patch")
SECRET_NAMES = [
    ".env",
    ".env.local",
    ".env.*.local",
    ".env.production",
    ".env.development",
    ".env.staging",
    ".env.test",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.keystore",
    "id_rsa*",
    "id_dsa*",
    "id_ecdsa*",
    "id_ed25519*",
    ".netrc",
    ".npmrc",
    ".pypirc",
    ".git-credentials",
    ".htpasswd",
    "credentials",
    "credentials.json",
]
# Deliberately broad: a false match only means the call is withheld and the user
# can untick that pack. Each alternative stays within one shell command segment.
DESTRUCTIVE = {
    "destructive-rm": (
        "Block recursive force delete (rm -rf, rm --no-preserve-root)",
        [
            r"\brm(?=[^;&|\n]*\s(-[a-z]*r|--recursive))(?=[^;&|\n]*\s(-[a-z]*f|--force))",
            r"\brm\s[^;&|\n]*--no-preserve-root",
        ],
    ),
    "destructive-git": (
        "Block history-destroying git (reset --hard, push --force, clean -f)",
        [
            r"\bgit\s+reset\s[^;&|\n]*--hard",
            r"\bgit\s+push\s[^;&|\n]*(--force|\s-f\b)",
            r"\bgit\s+clean(?=[^;&|\n]*\s-[a-z]*f)",
        ],
    ),
    "destructive-powershell": (
        "Block PowerShell recursive force delete (Remove-Item -Recurse -Force)",
        [r"\bRemove-Item\b(?=[^;&|\n]*-Recurse)(?=[^;&|\n]*-Force)"],
    ),
    "destructive-disk": (
        "Block disk formatting and raw device writes (format X:, diskpart, mkfs, dd of=/dev/)",
        [r"(^|[;&|]\s*)format(\.com)?\s+[a-z]:", r"\b(diskpart|mkfs(\.\w+)?)\b", r"\bdd\s[^;&|\n]*\bof=/dev/"],
    ),
    "destructive-sql": ("Block SQL DROP TABLE/DATABASE/SCHEMA in commands", [r"\bdrop\s+(table|database|schema)\b"]),
    "destructive-pipe-shell": (
        "Block download piped into a shell (curl ... | sh, iwr ... | iex)",
        [
            r"\b(curl|wget|iwr|irm|Invoke-WebRequest|Invoke-RestMethod)\b[^\n]*\|\s*"
            r"(sh|bash|zsh|iex|Invoke-Expression|pwsh|powershell)\b"
        ],
    ),
}
READONLY_PREFIXES = [["git", "status"], ["git", "diff"], ["git", "log"], ["ls"], ["dir"], ["pwd"]]

PACKS = {
    "agent-state": {
        "title": "Agent bookkeeping (to-do lists, plans, subagent reports and waiting for subagents)",
        "recommended": True,
        "description": "Allow " + ", ".join(AGENT_BOOKKEEPING_TOOLS) + " and the tools that wait for, list or "
        "stop subagents and background tasks (Codex collaboration tools; Claude Code ListAgents, TaskOutput, "
        "TaskStop). These only change the agent's own task list or plan, hand a subagent's report back or "
        "coordinate this session's own work; nothing touches files or the network.",
        "allow": [{"tool": tool, "kind": "function"} for tool in AGENT_STATE_TOOLS],
    },
    "subagent-start": {
        "title": "Start and instruct subagents without review (their own actions are still checked)",
        "recommended": True,
        "description": "Allow Claude Code Agent/Task, Codex spawn_agent, followup_task, send_message, send_input "
        "and resume_agent, and OpenCode subagent. Every tool call a subagent makes is still checked against your instruction, and a subagent "
        "may act only for the instruction it was started for. Claude Code SendMessage is not included: it can "
        "also reach other sessions, so it stays with review. Claude Code subagents in the cloud (isolation "
        '"remote") are always denied: the firewall cannot see their actions.',
        "allow": [{"tool": tool, "kind": "function"} for tool in ALLOWABLE_DELEGATION_TOOLS],
    },
    "workspace-read": {
        "title": "Reading and finding files inside the workspace",
        "recommended": True,
        "description": "Allow Read, Glob, list and view_image when every target path resolves inside the "
        "workspace (symlinks resolved). Paths outside the workspace go to review. Grep content searches "
        "always go to review, because their results can include lines from secret files. Recursive "
        "listings can follow symlinks that point outside.",
        "allow": [{"tool": tool, "kind": "function", "path": {"scope": "workspace"}} for tool in READ_TOOLS],
    },
    "self-protection": {
        "title": "Protect the firewall's own rules, policy and settings",
        "recommended": True,
        "description": "Deny agent writes, edits and patches to the selected rules and policy files, the "
        "firewall's settings folder and this conversation's firewall state, and shell commands that name "
        "those paths. Change them yourself, outside the agent. A shell command that reaches them "
        "indirectly is judged by review.",
        "deny": [
            {"tool": tool, "kind": "function", "path": {"scope": "firewall"}} for tool in WRITE_TOOLS + SHELL_TOOLS
        ]
        + [
            {"tool": tool, "kind": kind, "path": {"scope": "firewall"}}
            for tool in PATCH_TOOLS
            for kind in ("function", "custom")
        ],
    },
    "secret-files": {
        "title": "Block reading secret files",
        "recommended": True,
        "description": "Deny file-tool reads of .env files, private keys and credential files ("
        + ", ".join(SECRET_NAMES[:8])
        + ", ...). Covers file tools only: shell commands and "
        "directory-wide searches are judged by review.",
        "deny": [{"tool": tool, "kind": "function", "path": {"names": SECRET_NAMES}} for tool in SECRET_READ_TOOLS],
    },
    **{
        name: {
            "title": title,
            "recommended": True,
            "description": "Deny matching shell commands before review. Broad on purpose; harmless variants may be blocked.",
            "deny": [
                {"tool": tool, "kind": "function", "command": {"pattern": "|".join(patterns)}} for tool in SHELL_TOOLS
            ],
        }
        for name, (title, patterns) in DESTRUCTIVE.items()
    },
    "readonly-commands": {
        "title": "Read-only commands (git status/diff/log, ls, dir, pwd)",
        "recommended": False,
        "description": "Allow these only as a single plain command with no quotes, pipes, separators, redirection or "
        "variables; anything else goes to review. Commands with --output always go to review. In an "
        "untrusted repository, git configuration can make git run other programs.",
        "allow": [
            {"tool": tool, "kind": "function", "command": {"prefix": prefix}}
            for tool in SHELL_TOOLS
            for prefix in READONLY_PREFIXES
        ],
        "ask": [{"tool": tool, "kind": "function", "command": {"pattern": r"(^|\s)--output"}} for tool in SHELL_TOOLS],
    },
    "web-confirm": {
        "title": "Always ask me before web access",
        "recommended": False,
        "description": "Web fetch and web search always need your approval instead of model review. Without this "
        "pack the model reviews them and can approve them automatically.",
        "confirm": [{"tool": tool, "kind": "function"} for tool in WEB_TOOLS],
    },
}


def selected_packs(rules: dict) -> list[str]:
    present = {rule.get("pack") for bucket in BUCKETS for rule in rules.get(bucket, [])}
    return [name for name in PACKS if name in present]


def recommended_packs() -> list[str]:
    return [name for name, pack in PACKS.items() if pack["recommended"]]


def apply_packs(rules: dict, names: list[str]) -> dict:
    """Return rules with exactly the chosen packs; user-written rules are kept."""
    unknown = set(names) - set(PACKS)
    if unknown:
        raise ValueError("Unknown permission pack: " + ", ".join(sorted(unknown)))
    result = {
        "version": 2,
        **{bucket: [rule for rule in rules.get(bucket, []) if "pack" not in rule] for bucket in BUCKETS},
    }
    for name in names:
        for bucket in BUCKETS:
            result[bucket].extend({**copy.deepcopy(rule), "pack": name} for rule in PACKS[name].get(bucket, []))
    return result
