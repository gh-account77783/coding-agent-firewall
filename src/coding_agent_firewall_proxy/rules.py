"""Declarative permission rules. No shell execution, interpreters or code.

Version 1 rules match exact tool identities and argument values. Version 2 adds
workspace-scoped path rules, file-name patterns, simple command prefixes and
command patterns. Path and command targets come from the shared native tool
knowledge in ``tool_effects``; unknown tools or undeterminable targets never
match, so they fall through to review.
"""

from __future__ import annotations

import fnmatch
import functools
import os
import posixpath
import re
from dataclasses import dataclass
from pathlib import Path

from .contracts import Action, FirewallError, MAX_CONFIG, MAX_RULES, digest, dumps, loads
from .tool_effects import action_command, action_paths, action_write_paths, names_tool

DEFAULT_RULES = {"version": 1, "allow": [], "ask": [], "deny": []}
# Version 2 adds an optional "confirm" list: always ask the human, skipping model review.
BUCKETS = ("allow", "ask", "deny", "confirm")
RULE_KEYS = {
    1: {"tool", "kind", "arguments", "constraints"},
    2: {"tool", "kind", "arguments", "constraints", "path", "command", "pack"},
}
SCOPES = ("arguments", "constraints", "path", "command")
MAX_PATTERN = 4096
# A command prefix applies only to one plain command: no quoting, escaping,
# variables, redirection, pipes, separators or substitution in any shell.
SIMPLE_COMMAND = re.compile(r"[A-Za-z0-9_\-./:=+ \t]+")
TOKEN = re.compile(r"[A-Za-z0-9_\-./:=+]+")
# Agents often start a command with "cd <project folder> &&". The path is absolute and has no character that a shell
# would change; a quoted one may contain spaces and, on Windows, backslashes.
GO_TO_FOLDER = re.compile(
    r"""cd +(?:"((?:[A-Za-z]:|/)[\w ./\\:+=()-]*)"|'((?:[A-Za-z]:|/)[\w ./\\:+=()-]*)'|((?:[A-Za-z]:|/)[\w./:+=-]*)) *(?:&&|;) *"""
)


def read_small(path: Path, *, label="Policy/rules", limit=MAX_CONFIG) -> str:
    try:
        with path.open("rb") as source:
            raw = source.read(limit + 1)
        if len(raw) > limit:
            raise FirewallError(f"{label} file exceeds {limit // 1024} KiB.")
        return raw.decode("utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise FirewallError(f"Cannot read the selected {label.lower()} file.") from exc


def read_rules(path: Path) -> str:
    return read_small(path, label="Rules", limit=MAX_RULES)


@dataclass(frozen=True)
class Policy:
    rules: dict
    text: str
    version: str
    workspace: str | None = None  # Real path; not part of the policy version.
    cwd: str | None = None  # Harness working directory when verified, else None.
    # Real paths of the firewall's own rules, policy, settings and session state.
    protected: tuple[str, ...] = ()

    @classmethod
    def load(
        cls,
        rules_path: Path | None,
        policy_path: Path | None,
        *,
        workspace: str | Path | None = None,
        cwd: str | Path | None = None,
        protect: tuple = (),
    ) -> Policy:
        text = read_small(policy_path) if policy_path is not None else ""
        rules, version = _parsed(read_rules(rules_path) if rules_path is not None else dumps(DEFAULT_RULES), text)
        return cls(
            rules,
            text,
            version,
            os.path.realpath(workspace) if workspace else None,
            os.path.realpath(cwd) if cwd else None,
            _protected(workspace, rules_path, policy_path, *protect),
        )

    def decide(self, action: Action) -> str:
        return self.explain(action)[0]

    def explain(self, action: Action) -> tuple[str, dict | None]:
        """(outcome, the rule that decided it, if one did)."""
        for bucket, outcome in (("deny", "DENY"), ("confirm", "CONFIRM"), ("ask", "REVIEW"), ("allow", "ALLOW")):
            for rule in self.rules.get(bucket, []):
                if matches(
                    rule,
                    action,
                    workspace=self.workspace,
                    cwd=self.cwd,
                    strict=bucket == "allow",
                    protected=self.protected,
                ):
                    return outcome, rule
        return "REVIEW", None


@functools.lru_cache(maxsize=8)
def _parsed(rules_text: str, policy_text: str) -> tuple[dict, str]:
    """(rules, version) of these exact file contents. The files themselves are read for every decision."""
    from .permission_packs import current_packs  # It builds its packs from this module's rule format.

    rules = loads(rules_text)
    validate_rules(rules)
    rules = current_packs(rules)
    return rules, digest({"rules": rules, "policy": policy_text})


def validate_rules(rules: dict) -> None:
    if (
        not isinstance(rules, dict)
        or "version" not in rules
        or type(rules["version"]) is not int
        or rules["version"] not in RULE_KEYS
        or not set(DEFAULT_RULES) <= set(rules)
        or not set(rules) <= set(DEFAULT_RULES) | ({"confirm"} if rules["version"] == 2 else set())
    ):
        raise FirewallError(
            "Rules require version 1 or 2 with allow, ask and deny arrays (version 2 may add a confirm array)."
        )
    allowed = RULE_KEYS[rules["version"]]
    for bucket in BUCKETS:
        if bucket not in rules:
            continue
        if not isinstance(rules[bucket], list) or len(rules[bucket]) > 256:
            raise FirewallError("Rule buckets must be arrays of at most 256 rules.")
        for rule in rules[bucket]:
            if (
                not isinstance(rule, dict)
                or not {"tool", "kind"} <= rule.keys()
                or not set(rule) <= allowed
                or not isinstance(rule["tool"], str)
                or not rule["tool"].strip()
                or rule["kind"] not in ("function", "custom")
            ):
                raise FirewallError(
                    "A rule requires exact tool and kind, with at most one supported match scope"
                    + (" (version 2 adds path, command and pack)." if rules["version"] == 1 else ".")
                )
            if sum(key in rule for key in SCOPES) > 1:
                raise FirewallError("Use only one of arguments, constraints, path or command in a rule.")
            if "pack" in rule and (not isinstance(rule["pack"], str) or not 0 < len(rule["pack"]) <= 64):
                raise FirewallError("A rule pack label must be a short string.")
            if "arguments" in rule and not isinstance(rule["arguments"], dict if rule["kind"] == "function" else str):
                raise FirewallError("Rule argument type does not match tool kind.")
            if ("path" in rule or "command" in rule) and rule["kind"] != "function" and not _patch_rule(rule):
                raise FirewallError("Path and command rules apply to function tools only.")
            if "constraints" in rule:
                validate_constraints(rule)
            if "path" in rule:
                validate_path(rule["path"])
            if "command" in rule:
                validate_command(rule["command"])


def validate_constraints(rule: dict) -> None:
    constraints = rule["constraints"]
    if rule["kind"] != "function" or not isinstance(constraints, dict) or not constraints:
        raise FirewallError("Field constraints require a nonempty function-argument object.")
    for value in constraints.values():
        if not isinstance(value, dict) or len(value) != 1 or next(iter(value)) not in ("equals", "one_of"):
            raise FirewallError("Constraint operators are equals and one_of only.")
        if "one_of" in value and (not isinstance(value["one_of"], list) or not value["one_of"]):
            raise FirewallError("one_of requires a nonempty array.")


def validate_path(spec) -> None:
    if not isinstance(spec, dict) or not spec or not set(spec) <= {"scope", "names"}:
        raise FirewallError('A path rule uses "scope": "workspace" and/or "names": [file-name patterns].')
    if "scope" in spec and spec["scope"] not in ("workspace", "firewall", "plans"):
        raise FirewallError('Path scopes are "workspace", "firewall" and "plans".')
    if spec.get("scope") in ("firewall", "plans") and "names" in spec:
        raise FirewallError(f'The "{spec["scope"]}" scope cannot be combined with names.')
    names = spec.get("names", [])
    if (
        not isinstance(names, list)
        or len(names) > 64
        or ("names" in spec and not names)
        or any(not isinstance(n, str) or not 0 < len(n) <= 128 or "/" in n or "\\" in n for n in names)
    ):
        raise FirewallError("Path name patterns are 1-64 file-name globs without directory separators.")


def validate_command(spec) -> None:
    if not isinstance(spec, dict) or len(spec) != 1 or next(iter(spec)) not in ("prefix", "pattern"):
        raise FirewallError('A command rule uses exactly one of "prefix": [tokens] or "pattern": "regex".')
    if "prefix" in spec:
        prefix = spec["prefix"]
        if (
            not isinstance(prefix, list)
            or not 0 < len(prefix) <= 16
            or any(not isinstance(t, str) or not TOKEN.fullmatch(t) for t in prefix)
        ):
            raise FirewallError("A command prefix is 1-16 plain tokens (letters, digits and _-./:=+).")
    else:
        pattern = spec["pattern"]
        if not isinstance(pattern, str) or not 0 < len(pattern) <= MAX_PATTERN:
            raise FirewallError(f"A command pattern is a regular expression of at most {MAX_PATTERN:,} characters.")
        try:
            _compiled(pattern)
        except re.error as exc:
            raise FirewallError("Invalid command pattern: " + str(exc)) from exc


@functools.lru_cache(maxsize=512)
def _compiled(pattern: str) -> re.Pattern:
    return re.compile(pattern, re.IGNORECASE)


def matches(
    rule: dict,
    action: Action,
    *,
    workspace: str | None = None,
    cwd: str | None = None,
    strict: bool = False,
    protected: tuple[str, ...] = (),
) -> bool:
    """strict (ALLOW rules): a file-name pattern must hold for every name a target could resolve to."""
    if not names_tool(rule["tool"], action.name) or rule["kind"] != action.kind:
        return False
    if "arguments" in rule:
        return dumps(rule["arguments"]) == dumps(action.arguments)
    if "path" in rule:
        if rule["path"].get("scope") == "firewall":
            return touches_firewall(action, protected, cwd)
        if rule["path"].get("scope") == "plans":
            return writes_own_plan(action, cwd)
        return path_matches(rule["path"], action, workspace, cwd, strict=strict)
    if "command" in rule:
        return command_matches(rule["command"], action, workspace if strict else None)
    for key, condition in rule.get("constraints", {}).items():
        if key not in action.arguments:
            return False
        candidates = condition.get("one_of", [condition.get("equals")])
        if not any(dumps(action.arguments[key]) == dumps(item) for item in candidates):
            return False
    return True


def _resolve(value: str, base: str | None, cwd: str | None) -> str | None:
    if base is not None and not os.path.isabs(base):
        if cwd is None:
            return None
        base = os.path.join(cwd, base)
    root = base if base is not None else cwd
    if not os.path.isabs(value):
        if root is None:
            return None
        value = os.path.join(root, value)
    return os.path.realpath(value)


def _protected(workspace, *paths) -> tuple[str, ...]:
    """Firewall-owned locations. A folder that is the workspace or contains it is skipped,
    so protecting it can never deny ordinary project work."""
    from .settings import config_directory

    real = {os.path.realpath(p) for p in (*paths, config_directory()) if p}
    if workspace:
        ws = os.path.realpath(workspace)
        real = {p for p in real if not _inside(ws, p)}
    return tuple(sorted(real))


def _patch_rule(rule: dict) -> bool:
    return (
        rule["tool"] in ("apply_patch", "functions.apply_patch", "patch")
        and rule.get("path", {}).get("scope") == "firewall"
    )


def _norm(text: str) -> str:
    text = text.replace("\\", "/")
    return text.lower() if os.name == "nt" else text


def writes_own_plan(action: Action, cwd: str | None) -> bool:
    """Claude Code in plan mode writes its plan to a text file in a folder of its own, and shows it to the user."""
    home = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    folder = os.path.realpath(os.path.join(home, "plans"))
    targets = [_resolve(value, None, cwd) for value in action_write_paths(action) or []]
    return bool(targets) and all(
        path is not None and path.lower().endswith(".md") and _inside(path, folder) for path in targets
    )


def touches_firewall(action: Action, protected: tuple[str, ...], cwd: str | None) -> bool:
    """A write, edit or patch whose target resolves into a protected location, or a shell
    command that names one (best effort: an indirect reference goes to review instead)."""
    if not protected:
        return False
    for value in action_write_paths(action) or []:
        resolved = _resolve(value, None, cwd)
        if resolved is not None and any(
            _inside(resolved, root) or os.path.normcase(resolved) == os.path.normcase(root) for root in protected
        ):
            return True
    command = action_command(action)
    if command is not None:
        text = _norm(command[0])
        return any(_norm(root) in text for root in protected)
    return False


def _inside(path: str, workspace: str) -> bool:
    path, workspace = os.path.normcase(path), os.path.normcase(workspace)
    try:
        return os.path.commonpath([path, workspace]) == workspace
    except ValueError:  # Different drives or mixed absolute/relative paths.
        return False


def _names(value: str, base: str | None, cwd: str | None) -> set[str]:
    """Every file name a target could open: as written, normalized, through symlinks and Windows aliases.

    `.env/.`, `.env.`, `.env ` and `.env::$DATA` all open `.env` on Windows, and a symlink
    opens its target, so a file-name rule must consider each of these spellings.
    """
    written = value.replace("\\", "/")
    paths = [written.rstrip("/"), posixpath.normpath(written)]
    resolved = _resolve(value, base, cwd)
    if resolved is not None:
        paths.append(resolved.replace("\\", "/"))
    names = set()
    for path in paths:
        name = posixpath.basename(path).lower()
        names.update({name, name.split(":", 1)[0].rstrip(". ")})
    return names - {"", ".", ".."}


def path_matches(spec: dict, action: Action, workspace: str | None, cwd: str | None, *, strict: bool = False) -> bool:
    """Every condition must hold. Symlinks are resolved; unknown targets never match.

    A name pattern matches when any name of any target matches, or, when strict, when every
    name of every target matches, so aliases can widen a deny but never an allow.
    """
    targets = action_paths(action)
    if not targets:
        return False
    if "names" in spec:
        patterns = [pattern.lower() for pattern in spec["names"]]
        hits = [
            [any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns) for name in _names(value, base, cwd)]
            for value, base in targets
        ]
        if not (all(all(h) and h for h in hits) if strict else any(any(h) for h in hits)):
            return False
    if "scope" in spec:
        if workspace is None:
            return False
        for value, base in targets:
            resolved = _resolve(value, base, cwd)
            if resolved is None or not _inside(resolved, workspace):
                return False
    return True


def matched_part(rule: dict, action: Action) -> str:
    """The part of a command that a pattern rule is about, such as ``git push origin main`` in a longer line."""
    found = action_command(action)
    if found is None or "pattern" not in rule.get("command", {}):
        return ""
    hit = _compiled(rule["command"]["pattern"]).search(found[0])
    if hit is None:
        return ""
    named = hit.groupdict()
    if named.get("part"):
        return named["part"].strip()
    text = (named.get("command") or hit.group()).strip(" ;&|(){}`\t\r\n")
    before = found[0][: hit.end() - len(text)]
    if found[0][: hit.end()].endswith(text) and (
        named.get("command") or not re.search(r"[^\s;&|(){}`][ \t]*\Z", before)
    ):
        text += re.match(r"[^;&|\n]*", found[0][hit.end() :]).group()  # A whole command: also what follows it.
    text = re.sub(r"(?:\s*\d?>|[\s)}`]+)\Z", "", text).strip()
    # The quote that closes one opened before this part, as in bash -c "git push".
    return text[:-1] if text[-1:] in ("'", '"') and text.count(text[-1]) % 2 else text


# What a longer command may contain besides the part a rule is about without anything more happening: looking at the
# state of git, and cutting the output.
_ONLY_SHOWS = re.compile(
    r"\s*git (?:status|show|log|diff)(?: (?:--short|-s|-sb|--stat|--oneline|--staged|--cached|-\d{1,2}|HEAD))*\s*"
)
_ONLY_CUTS = re.compile(r"(?:\s*2>&1)?(?:\s*\|\s*(?:tail|head)(?:\s+(?:-n\s*)?-?\d+)?)?\s*\Z")


def other_parts(rule: dict, action: Action, workspace: str | None = None) -> list[str] | None:
    """The other commands in a line of which a pattern rule names one part, in their order; empty when that part is
    all. None when it cannot be told apart: something is run inside of something else, or the command is long.

    Only for whether the model is asked too, and for the text of the question. It never decides that an action runs."""
    found = action_command(action)
    if found is None or "pattern" not in rule.get("command", {}):
        return []
    text = _ONLY_CUTS.sub("", without_cd(found[0], workspace) if workspace else found[0]).strip()
    parts = [part.strip() for part in re.split(r"&&|\|\||[;&|\n]", text)]
    parts = [part for part in parts if part and not _ONLY_SHOWS.fullmatch(part)]
    if len(parts) > 1:
        pattern = _compiled(rule["command"]["pattern"])
        others = [part for part in parts if not pattern.search(part)]
        return others or None  # Each part alone is one the rule asks about, such as two pushes.
    # A long command does not fit into a question, so nobody could see what else it does.
    return None if len(text) > 200 or re.search(r"\$\(|`|[<>]\(|[{}]", text) else []


def without_cd(text: str, workspace: str) -> str:
    """The command after a leading ``cd`` into the project folder itself, where it would run anyway."""
    found = GO_TO_FOLDER.match(text)
    if not found:
        return text
    path = next(group for group in found.groups() if group is not None)
    if os.name == "nt":  # Git Bash writes C:\\x as /c/x.
        path = re.sub(r"\A/([A-Za-z])(?=/|\Z)", r"\1:", path)
    same = os.path.normcase(os.path.realpath(path)) == os.path.normcase(os.path.realpath(workspace))
    return text[found.end() :] if same else text


def command_matches(spec: dict, action: Action, workspace: str | None = None) -> bool:
    """``workspace`` (ALLOW rules only) lets a command start by going to the project folder."""
    found = action_command(action)
    if found is None:
        return False
    text, argv = found
    if workspace is not None and argv is None:
        text = without_cd(text, workspace)
    if "pattern" in spec:
        return _compiled(spec["pattern"]).search(text) is not None
    if argv is not None:
        tokens = argv
    elif SIMPLE_COMMAND.fullmatch(text):
        tokens = text.split()
    else:
        return False
    if any(not TOKEN.fullmatch(token) for token in tokens):
        return False
    return tokens[: len(spec["prefix"])] == spec["prefix"]
