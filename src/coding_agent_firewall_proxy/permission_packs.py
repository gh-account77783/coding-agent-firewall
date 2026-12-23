"""Recommended permission packs offered by setup/configure.

Each pack expands to ordinary version-2 rules labelled with ``"pack"`` so a
later configure run can show and change the selection. Packs only cover tool
names known to the supported harnesses; other tools are unaffected.
"""

from __future__ import annotations

import copy
import re

from .contracts import digest
from .rules import BUCKETS
from .tool_effects import AGENT_ASKING_TOOLS, AGENT_COORDINATION_TOOLS, ALLOWABLE_DELEGATION_TOOLS

# ToolSearch loads the descriptions of tools; each use of such a tool is then checked on its own.
# Claude Code's question to the user and its plan mode change nothing, and Claude Code itself asks the user in each of them.
AGENT_BOOKKEEPING_TOOLS = (
    "TodoWrite",
    "todowrite",
    "todoread",
    "update_plan",
    "SubagentHandback",
    "ToolSearch",
    *AGENT_ASKING_TOOLS,
)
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
# Codex; OpenCode calls its patch tool "patch".
PATCH_TOOLS = ("apply_patch", "functions.apply_patch", "patch")
SECRET_NAMES = [
    ".env",
    ".env.local",
    ".env.*.local",
    ".env.prod*",
    ".env.dev*",
    ".env.stag*",
    ".env.test*",
    ".env.bak*",
    ".env.backup*",
    ".envrc",
    "secrets.json",
    "secrets.y*ml",
    "secrets.toml",
    "service-account*.json",
    "service_account*.json",
    "client_secret*.json",
    "application_default_credentials.json",
    "*.tfstate",
    "*.tfstate.backup",
    "*.tfvars",
    "kubeconfig",
    ".dockerconfigjson",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.keystore",
    "*.jks",
    "*.ppk",
    "*.kdbx",
    "id_rsa*",
    "id_dsa*",
    "id_ecdsa*",
    "id_ed25519*",
    ".netrc",
    ".pgpass",
    ".my.cnf",
    ".vault-token",
    ".npmrc",
    ".pypirc",
    ".git-credentials",
    ".htpasswd",
    "credentials",
    "credentials.json",
]


def _first(head, rest, end=r";&|\n"):
    """``head`` followed by ``rest`` in one command segment, looking from the first ``head`` only.

    What follows a later ``head`` follows the first one too, so nothing is missed, and a long command
    that repeats the word is read once instead of once per repetition."""
    return rf"(?:\A|[{end}])(?:(?!{head})[^{end}])*{head}{rest}"


# Deliberately broad: a false match only means the call is withheld and the user
# can untick that pack. Each alternative stays within one shell command segment.
# Each value: (title, what exactly matches, patterns).
DESTRUCTIVE = {
    "destructive-rm": (
        "rm -rf, rm --no-preserve-root",
        "Any rm with both a recursive option (-r, -R, --recursive) and a force option (-f, --force), and any "
        "rm --no-preserve-root.",
        [
            _first(r"\brm", r"(?=[^;&|\n]*\s(-[a-z]*r|--recursive))(?=[^;&|\n]*\s(-[a-z]*f|--force))"),
            _first(r"\brm\s", r"[^;&|\n]*--no-preserve-root"),
        ],
    ),
    "destructive-git": (
        "git reset --hard, git push --force, git clean -f",
        "git reset with --hard, git push with --force (also --force-with-lease) or -f, and git clean with -f.",
        [
            _first(r"\bgit\s+reset\s", r"[^;&|\n]*--hard"),
            _first(r"\bgit\s+push\b", r"[^;&|\n]*(--force|\s-f\b)"),
            _first(r"\bgit\s+clean", r"(?=[^;&|\n]*\s-[a-z]*f)"),
        ],
    ),
    "destructive-powershell": (
        "Remove-Item -Recurse -Force",
        "Any Remove-Item with both -Recurse and -Force, in any order.",
        [_first(r"\bRemove-Item\b", r"(?=[^;&|\n]*-Recurse)(?=[^;&|\n]*-Force)")],
    ),
    "destructive-disk": (
        "format X:, diskpart, mkfs, dd of=/dev/...",
        "format with a drive letter, diskpart, mkfs (also mkfs.ext4 and so on), and dd that writes to /dev/.",
        [
            r"(^|[;&|]\s*)format(\.com)?\s+[a-z]:",
            r"\b(diskpart|mkfs(\.\w+)?)\b",
            _first(r"\bdd\s", r"[^;&|\n]*\bof=/dev/"),
        ],
    ),
    "destructive-sql": (
        "DROP TABLE, DROP DATABASE, DROP SCHEMA",
        "These words anywhere in a shell command, in capitals or not.",
        [r"\bdrop\s+(table|database|schema)\b"],
    ),
    "destructive-pipe-shell": (
        "curl ... | sh, iwr ... | iex",
        "A download (curl, wget, iwr, irm, Invoke-WebRequest, Invoke-RestMethod) piped into a shell (sh, bash, zsh, "
        "pwsh, powershell, iex, Invoke-Expression).",
        [
            _first(
                r"\b(?:curl|wget|iwr|irm|Invoke-WebRequest|Invoke-RestMethod)\b",
                r"[^\n]*\|\s*(sh|bash|zsh|iex|Invoke-Expression|pwsh|powershell)\b",
                end=r"\n",
            )
        ],
    ),
}
# One whole ordinary commit: an optional "git add" of plain paths, then "git commit" with quoted messages. An allow rule
# must not let anything else through, so a message has no character that any supported shell (bash, PowerShell, cmd)
# could read as an end of the text or as a command. PowerShell also takes curly quotes as quotes.
_CURLY = "\u2018\u2019\u201a\u201b\u201c\u201d\u201e"
_DOUBLE = rf'"[^"$`\\%!{_CURLY}\x00-\x08\x0b-\x1f]*"'
_SINGLE = rf"'[^'\"&|<>^$`\\%!{_CURLY}\x00-\x1f]*'"
# The form Claude Code uses for longer messages. It means something only in bash; parentheses are left out because
# old versions of bash end the text at one.
_HEREDOC = rf"\"\$\(cat <<'EOF'\n(?:(?!EOF)[^\"'$`\\(){_CURLY}\x00-\x08\x0b-\x1f])*\nEOF\n\s*\)\""
_THEN = r" *(?:&&|;|\n) *"
_ADD = r"git add(?: (?:-A|-u|--all|\.|[\w][\w./-]*))+" + _THEN
# Agents often look at the result in the same command. Only options that print; no path, pager or output file.
_LOOK = r"git (?:status|show|log|diff)(?: (?:--short|-s|-sb|--stat|--oneline|--staged|--cached|-\d{1,2}|HEAD))*"


# Bash again: the message on the lines that follow, up to a line with only EOF.
_STDIN = r"-F - <<'EOF'\n(?:(?!EOF)[^$`\\\x00-\x08\x0b-\x1f])*\nEOF(?=\n|\Z)"


def _commit(bash):
    texts = [_DOUBLE, _SINGLE, *([_HEREDOC] if bash else [])]
    message = rf"(?:(?:-m|-am|--message) (?:{'|'.join(texts)}){'|' + _STDIN if bash else ''})"
    return rf"\A(?:{_LOOK}{_THEN})*(?:{_ADD})?git commit(?: (?:-a|-q|-s|--all|--quiet|--signoff|{message}))*(?: {message})(?:{_THEN}{_LOOK})*\Z"


# A file or folder inside the project, or a git revision: relative, never upwards, and not the name of a secret file.
# With a path outside the project, or --no-index, "git diff" prints any file.
_SECRETS = "|".join(re.escape(name).replace(r"\*", r"[^\s/]*") for name in SECRET_NAMES)
_INSIDE = rf"(?!(?:\S*/)?(?:{_SECRETS})/?(?:\s|\Z))(?!\S*(?:\A|[\s/])\.\.(?:/|\s|\Z))(?!\.\.(?:/|\s|\Z))[\w.][\w./~-]*"
# Options that only choose what is printed. Not --no-index, --output, --ext-diff, --textconv or -O.
_SHOW = (
    r"--(?:short|branch|porcelain|stat|shortstat|numstat|summary|name-only|name-status|oneline|graph|decorate|all|"
    r"staged|cached|patch|no-color|ignore-all-space|ignored|merges|no-merges)|-[spbwu]|-sb|-uno|-\d{1,4}|-n \d{1,4}|--"
)
READONLY = (
    rf"\Agit (?:status|diff|log)(?: (?:{_SHOW}|{_INSIDE}))*\Z",
    rf"\A(?:ls|dir)(?: (?:-[a-z0-9]+|--(?:all|recursive|human-readable)|{_INSIDE}))*\Z",
    r"\Apwd\Z",
)

# A shell command that names a secret file. A name counts where a word or a path part starts and ends, so .env.example
# and process.env do not. Two names are also ordinary words in code and text (item.key, "credentials"); they count only
# as a path or after a program that opens files.
_WORDS = ("*.key", "credentials")
_START = r"(?<!--exclude=)(?:(?<=[\s/\\\"'=:(<@,])|\A)"
_END = r"(?=[\s\"'`;|&<>),*?:]|\Z)"


def _spelled(names):
    return "|".join(re.escape(name).replace(r"\*", r"[^\s/\\\"'`;|&<>(),=]*") for name in names)


_OPENS = r"\b(?:cat|type|less|more|head|tail|get-content|gc|cp|copy|copy-item|mv|scp|curl|base64|openssl|xxd|strings|source)\s"
SHELL_SECRETS = (
    rf"{_START}(?:{_spelled(name for name in SECRET_NAMES if name not in _WORDS)}){_END}"
    rf"|(?:(?<=[/\\])|{_OPENS}(?:[^;&|\n]*[\s\"'])?)(?:{_spelled(_WORDS)}){_END}"
)
# Commands that send work to others. They count where a command starts, also inside a longer line.
_COMMAND = r"(?:\A|[;&|({\n`]|\b(?:then|do|else|sudo|exec|time)\s|\s-c\s+[\"'])\s*(?:\w+=\S*\s+)*"
_GIT = r"git(?:\s+(?:-[cC]\s+(?:\"[^\"]*\"|'[^']*'|\S+)|--?[\w-]+(?:=\S+)?))*"
SHARING = _COMMAND + (
    r"(?:"
    rf"{_GIT}\s+push"
    r"|gh\s+(?:pr\s+merge|release\s+(?:create|upload|delete|edit)|workflow\s+run|repo\s+(?:create|delete|edit|sync))"
    r"|glab\s+(?:mr\s+merge|release\s+create)"
    r"|(?:npm|pnpm|bun|yarn(?:\s+npm)?|uv|poetry|flit|hatch|cargo)\s+publish"
    r"|(?:python\S*\s+-m\s+)?twine\s+upload|gem\s+push|(?:dotnet\s+)?nuget\s+push"
    r"|(?:docker|podman)\s+(?:image\s+|compose\s+)?push|helm\s+(?:push|install|upgrade|uninstall)"
    r"|kubectl\s+(?:apply|create|replace|patch|delete|scale|set|rollout)"
    r"|(?:terraform|tofu)\s+(?:apply|destroy)|pulumi\s+(?:up|destroy)|cdk\s+(?:deploy|destroy)"
    r"|vercel(?=\s+(?:deploy|--prod)|\s*(?:\Z|[;&|]))"
    r"|(?:netlify|firebase|fly|flyctl|wrangler(?:\s+pages)?|serverless|sls|eb|gcloud(?:\s+\w+)?)\s+deploy"
    r")\b"
)

# Headings for the three kinds of pack, in the order setup shows them.
RUN, NEVER, ASK = "Always run, without a check", "Never run, not even if you ask for it", "Always ask me first"

# Each pack: the heading it belongs under, a short title, and "exact", which says precisely what it matches.
# "recommended" packs are ticked in a first setup.
PACKS = {
    "workspace-read": {
        "group": RUN,
        "title": "Reading and finding files inside your project",
        "recommended": True,
        "exact": "The tools Read, Glob, list and view_image, when every path is inside the project folder (links are "
        "followed). Searching inside files with Grep is still checked, because results can contain secrets.",
        "allow": [{"tool": tool, "kind": "function", "path": {"scope": "workspace"}} for tool in READ_TOOLS],
    },
    "agent-state": {
        "group": RUN,
        "title": "To-do lists, plans, questions to you, and waiting for or stopping subagents",
        "recommended": True,
        "exact": "The tools " + ", ".join(AGENT_BOOKKEEPING_TOOLS) + ", and those that wait for, list or stop the "
        "agent's own subagents and background tasks. None of them touches your files or the network. Also the text file in "
        "Claude Code's own plans folder, where it writes a plan in plan mode. Claude Code's own questions still come to you, such as whether to go ahead with a plan.",
        "allow": [{"tool": tool, "kind": "function"} for tool in AGENT_STATE_TOOLS]
        + [{"tool": tool, "kind": "function", "path": {"scope": "plans"}} for tool in ("Write", "Edit", "MultiEdit")],
    },
    "subagent-start": {
        "group": RUN,
        "title": "Starting subagents (everything they do is still checked)",
        "recommended": True,
        "exact": "Claude Code Agent and Task; Codex spawn_agent, followup_task, send_message, send_input and "
        "resume_agent; OpenCode subagent. Claude Code SendMessage is still checked: it can reach other sessions. "
        "Subagents in the cloud are always blocked.",
        "allow": [{"tool": tool, "kind": "function"} for tool in ALLOWABLE_DELEGATION_TOOLS],
    },
    "readonly-commands": {
        "group": RUN,
        "title": "git status, git diff, git log, ls, dir, pwd",
        "recommended": False,
        "exact": "Only as one plain command, with common display options and with files inside the project, or as "
        "several plain git status, show, log and diff commands in a row. Anything else is still checked, such as other "
        "options, paths outside the project and names of secret files. In a project you do not trust, git settings can "
        "make git run other programs.",
        "allow": [
            {"tool": tool, "kind": "function", "command": {"pattern": pattern}}
            for tool in SHELL_TOOLS
            for pattern in READONLY
        ]
        + [
            {"tool": tool, "kind": "function", "command": {"pattern": rf"\A{_LOOK}(?:{_THEN}{_LOOK})*\Z"}}
            for tool in SHELL_TOOLS
        ],
        "ask": [{"tool": tool, "kind": "function", "command": {"pattern": r"(^|\s)--output"}} for tool in SHELL_TOOLS],
    },
    "git-commit": {
        "group": RUN,
        "title": "git commit, with the agent's credit line (Co-Authored-By)",
        "recommended": False,
        "exact": "Only an ordinary commit with its message, also together with git add and a look at the result (git status, show, "
        "log, diff). A commit stays on this computer, "
        "but it runs the project's git hooks. Still checked: --amend, --no-verify, a push, and a message with special "
        "characters. Without this, some models ask about the credit line each time.",
        "allow": [
            {
                "tool": tool,
                "kind": "function",
                "command": {"pattern": _commit(tool in ("Bash", "bash"))},
            }
            for tool in SHELL_TOOLS
        ],
    },
    "secret-files": {
        "group": NEVER,
        "title": f"Opening secret files: .env, *.pem, *.key and {len(SECRET_NAMES) - 3} more (in the shell: asks you)",
        "short": "secret files",
        "recommended": True,
        "exact": ", ".join(SECRET_NAMES) + ". The agent's file tools never open them. A shell command that names one, "
        "such as cat .env, always asks you first. A command that opens such a file without naming it, such as cat * or "
        "a program that reads it, is not recognized; the model checks it like any other.",
        "deny": [{"tool": tool, "kind": "function", "path": {"names": SECRET_NAMES}} for tool in SECRET_READ_TOOLS],
        "confirm": [{"tool": tool, "kind": "function", "command": {"pattern": SHELL_SECRETS}} for tool in SHELL_TOOLS],
    },
    "self-protection": {
        "group": NEVER,
        "title": "Changing this firewall's own rules, policy and settings",
        "recommended": True,
        "exact": "Writing, editing or patching your rules file, policy file, the firewall's settings folder and the "
        "record of this session, and shell commands that name them. Change them yourself, outside the agent.",
        "deny": [
            {"tool": tool, "kind": "function", "path": {"scope": "firewall"}} for tool in WRITE_TOOLS + SHELL_TOOLS
        ]
        + [
            {"tool": tool, "kind": kind, "path": {"scope": "firewall"}}
            for tool in PATCH_TOOLS
            for kind in (("function",) if tool == "patch" else ("function", "custom"))
        ],
    },
    **{
        name: {
            "group": NEVER,
            "title": title,
            "recommended": True,
            "exact": exact,
            "deny": [
                {"tool": tool, "kind": "function", "command": {"pattern": "|".join(patterns)}} for tool in SHELL_TOOLS
            ],
        }
        for name, (title, exact, patterns) in DESTRUCTIVE.items()
    },
    "publish-confirm": {
        "group": ASK,
        "title": "git push, publishing a package, deploying",
        "short": "push, publish, deploy",
        "recommended": False,
        "exact": "git push; merging or releasing with gh or glab; publishing with npm, pnpm, yarn, bun, uv, poetry, flit, hatch, "
        "cargo, twine, gem or nuget; docker push; and changes with helm, kubectl, terraform, pulumi, cdk, vercel, netlify, "
        "firebase, fly, wrangler, serverless, eb or gcloud deploy. Also as one part of a longer command. You are asked each "
        "time, even if you asked for it, and in claude -p nobody can answer, so it does not run. A script or alias that "
        "pushes is not recognized; the model checks it like any other command. Without this, the model checks all of them.",
        "confirm": [{"tool": tool, "kind": "function", "command": {"pattern": SHARING}} for tool in SHELL_TOOLS],
    },
    "web-confirm": {
        "group": ASK,
        "title": "Opening web pages and searching the web",
        "recommended": False,
        "exact": "The tools " + ", ".join(WEB_TOOLS) + ". Without this, the model checks them.",
        "confirm": [{"tool": tool, "kind": "function"} for tool in WEB_TOOLS],
    },
}


# What earlier releases wrote into rules files, by fingerprint: these packs are read as their current version.
EARLIER = {
    "agent-state": {"bd3e517228d595c9", "12f30bc78869625b", "b3f4f144f813ee94"},
    "readonly-commands": {"278c4523c2e3d194", "0fb5f1ed7a65f322"},
    "secret-files": {"0d86c67bb9e08d75", "066de9ab2dd6bb2e"},
    "self-protection": {"019a1c68de0076b6"},
    "destructive-rm": {"0356fa7c05f8067c"},
    "destructive-git": {"8eb6e73d512862ec"},
    "destructive-powershell": {"9775357be83ea49e"},
    "destructive-disk": {"442338ba53ae0762"},
    "destructive-pipe-shell": {"900865575590917b"},
}


def current_packs(rules: dict) -> dict:
    """The rules with every pack an earlier release saved brought up to date.

    Setup copies the chosen packs into the rules file, so a corrected pack would otherwise reach only people
    who run setup again. A pack whose rules somebody changed by hand is left exactly as it is."""
    outdated = []
    for name in selected_packs(rules):
        saved = {
            bucket: [
                {key: value for key, value in rule.items() if key != "pack"}
                for rule in rules.get(bucket, [])
                if rule.get("pack") == name
            ]
            for bucket in BUCKETS
        }
        if digest(saved)[:16] in EARLIER.get(name, ()):
            outdated.append(name)
    if not outdated:
        return rules
    kept = {bucket: [rule for rule in rules.get(bucket, []) if rule.get("pack") not in outdated] for bucket in BUCKETS}
    for name in outdated:
        for bucket in BUCKETS:
            kept[bucket].extend({**copy.deepcopy(rule), "pack": name} for rule in PACKS[name].get(bucket, []))
    return {"version": 2, **kept}


def rule_name(rule: dict) -> str:
    """How a message names the pack that decided; empty for a rule the user made."""
    pack = PACKS.get(rule.get("pack"))
    return f'"{pack.get("short", pack["title"])}"' if pack else ""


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
