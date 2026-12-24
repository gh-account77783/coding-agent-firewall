"""A deletion that comes back after the user declined a command with it.

A command runs as a whole or not at all, so a no to it does not say which part the user did not want. The firewall does
not guess: when the same deletion is proposed again before the user's next message, the user is asked once more.
Only what a shell command names is recognized, not what a script or program deletes.
"""

from __future__ import annotations

import posixpath
import re

from ...contracts import Action
from ...shell_patterns import deletions_at
from ...tool_effects import action_command

_WORD = re.compile(r"(?:\"[^\"]*\"|'[^']*'|[^\s\"'])+")
_CD = re.compile(
    r"(?:\A|[;&|({\n])\s*(?:cd|pushd|set-location)\s+(?:/d\s+)?(\"[^\"]*\"|'[^']*'|[^\s;&|)]+)", re.IGNORECASE
)
_REDIRECT = re.compile(r"\s\d?>{1,2}\s*\S*")


def _path(text, folder):
    text = text.replace("\\", "/")
    text = re.sub(r"\A/(?:mnt/)?([A-Za-z])(?=/|\Z)", r"\1:", text)  # Git Bash and WSL write C:\x as /c/x and /mnt/c/x.
    absolute = text.startswith(("/", "~", "$")) or re.match(r"[A-Za-z]:", text)
    return posixpath.normpath(text if absolute or not folder else f"{folder}/{text}").casefold()


def _targets(deletion, folder):
    """What one deletion is about: paths, or for git the kind of work and its names."""
    words = [word.replace('"', "").replace("'", "") for word in _WORD.findall(_REDIRECT.sub(" ", deletion))]
    program, rest = words[0].lower(), words[1:]
    if program == "git" and rest[0].lower() != "rm":
        names = [word for word in rest[1:] if not word.startswith("-")]
        kind = rest[0].lower()
        return {f"git {kind} {name}" for name in names} if kind in ("branch", "tag", "push") else {f"git {kind}"}
    if program == "find":
        first_option = next((at for at, word in enumerate(rest) if word.startswith("-")), len(rest))
        rest = rest[:first_option] or ["."]
    elif program == "git":
        rest = rest[1:]
    elif program in ("rd", "rmdir", "del", "erase"):
        rest = [word for word in rest if not re.fullmatch(r"/[A-Za-z]", word)]
    elif program in ("remove-item", "ri"):
        rest = [part for word in rest for part in word.split(",") if part]
    return {_path(word, folder) for word in rest if not word.startswith("-")} or {deletion}


def _found(action, folder):
    """{the deletion as written: its targets} for a shell command, else nothing."""
    command = action_command(action)
    found = {}
    for at, text in deletions_at(command[0]) if command else ():
        here = _path(folder, "")
        for step in _CD.finditer(command[0], 0, at):
            here = _path(step[1].strip("\"'"), here)
        found[text] = _targets(text, here)
    return found


def _same(one, other):
    """The same target, or one inside the other."""
    return one == other or one.startswith(other.rstrip("/") + "/") or other.startswith(one.rstrip("/") + "/")


def come_back(store, session, action, folder, since) -> list[str]:
    """The deletions of this action that were in a command the user declined after their message ``since``."""
    wanted = _found(action, folder)
    if not wanted:
        return []
    proposed, declined = {}, set()
    for event in store.history(session):
        kind, data = event["kind"], event["data"]
        if event["seq"] <= since:
            continue
        if kind == "proposed":
            proposed[data["id"]] = data["actions"]
            continue
        said_yes = kind == "human_answer" and data.get("answer") == "Y"
        said_no = kind == "human_answer" and data.get("answer") == "N"
        if not (said_yes or said_no or (kind == "canceled" and "dismissed" in str(data.get("reason")))):
            continue
        for record in proposed.get(data.get("batch"), ()):
            targets = {target for found in _found(Action(**record), folder).values() for target in found}
            if said_yes:
                declined = {old for old in declined if not any(_same(old, target) for target in targets)}
            else:
                declined |= targets
    return [text for text, targets in wanted.items() if any(_same(a, b) for a in targets for b in declined)]
