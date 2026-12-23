"""One approval headline for every harness form.

Every firewall form starts with the same two lines: what will run, and what the
reviewer (or an always-ask rule) said. Claude Code shows only about three lines
of a form, so it stops there plus the choice; Codex and OpenCode show the whole
text, so the full details follow. Only display text is built here; the exact
action stays authoritative in the journal.
"""

from __future__ import annotations

import json
from pathlib import Path
import re

from ...contracts import ASK_MODE_NOTE, dumps

SUMMARY_LIMIT = 100
REASON_LIMIT = 120
KEY_ARGUMENTS = ("command", "cmd", "file_path", "filePath", "path", "url", "query", "prompt", "pattern")
PATH_ARGUMENTS = ("file_path", "filePath", "path")


def printable(text):
    """Escape control characters only, so paths keep their real backslashes."""
    return "".join(c if c.isprintable() or c == " " else c.encode("unicode_escape").decode() for c in text)


def clip(text, limit):
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + "..."


def key_argument(arguments, workspace=None):
    """(name, text) of the argument that says most about an action, or (None, None).

    Display only: paths inside the workspace are shown relative."""
    for key in KEY_ARGUMENTS:
        if isinstance(arguments.get(key), str):
            detail = arguments[key]
            if key in PATH_ARGUMENTS and workspace:
                try:
                    relative = str(Path(detail).relative_to(workspace))
                    detail = relative if relative != "." else detail
                except ValueError:
                    pass
            return key, detail
    return None, None


def action_summary(action, workspace=None):
    """(one line naming the tool and its key argument, whether that shows everything)."""
    arguments = action.get("arguments")
    detail, complete = None, False
    if isinstance(arguments, dict):
        key, detail = key_argument(arguments, workspace)
        # Complete only when this one argument is all the action carries
        # (Claude Code's Bash adds a free-text description).
        complete = key is not None and set(arguments) <= {key, "description"}
        if detail is not None and isinstance(arguments.get("content"), str):
            detail += f" ({len(arguments['content'])} characters of content)"
    elif isinstance(arguments, str):
        detail = arguments  # Custom tools such as a patch carry raw text.
    if detail is not None:
        text = printable(detail)
    elif isinstance(arguments, dict):
        # No obvious key argument: every field with its value, as far as the line reaches.
        values = (json.dumps(value, ensure_ascii=False) for value in arguments.values())
        text = printable(", ".join(f"{key}: {value}" for key, value in zip(arguments, values, strict=True)))
        complete = text == " ".join(text.split())
    else:
        text = dumps(arguments)
    clipped = clip(text, SUMMARY_LIMIT)
    if arguments == {}:
        return str(action.get("name", "tool")), True
    return f"{action.get('name', 'tool')}: {clipped}", complete and clipped == text


def cut_text(action, workspace=None):
    """How much there is of a key argument too long for one line, such as a script, or nothing when it fits."""
    arguments = action.get("arguments")
    text = key_argument(arguments, workspace)[1] if isinstance(arguments, dict) else arguments
    if not isinstance(text, str) or len(" ".join(text.split())) <= SUMMARY_LIMIT:
        return ""
    lines = len(text.splitlines())
    return f"ONLY THE START of {f'{lines} lines, ' if lines > 1 else ''}{len(text):,} characters"


def verdict_line(saved):
    """What the model thinks and why the user is asked, in one line."""
    cause = saved.get("confirmation_cause", "")
    if "NOT REVIEWED" in saved.get("review_summary", ""):
        return cause or "Your rules say to always ask you about this."
    answer = {"PASS": "Model: yes", "BLOCK": "Model: no"}.get(saved.get("recommendation"))
    reason = printable(clip(str(saved.get("reason") or "").replace(ASK_MODE_NOTE, ""), REASON_LIMIT))
    if answer is None:
        return " ".join(filter(None, ("The model could not check this.", reason)))
    score = re.search(r"PASS score: ([0-9.]+)", saved.get("review_summary", ""))
    if score:
        answer += f", score {float(score.group(1)):.2f}"
    # "No" needs no further cause; the reason says why.
    return " ".join(filter(None, (answer + ".", "" if answer.startswith("Model: no") else cause, reason)))


def agent_label(saved):
    """Marks an action a subagent proposed, so the human knows who is asking."""
    if not saved.get("agent_id"):
        return ""
    kind = saved.get("agent_type")
    # A project can name its own agent types; the name must not be able to close the label.
    kind = printable(clip(str(kind), 40)).replace("[", "(").replace("]", ")") if kind else ""
    return "[subagent" + (" " + kind if kind else "") + "] "


def full_action(actions):
    """Every argument of the action exactly, one per line. Text with line breaks is shown as a block whose
    lines all carry a bar, and control characters are escaped, so nothing in it can pass for form text."""
    lines = []
    for action in actions:
        arguments = action.get("arguments", action)  # Show an unexpected shape whole, never as nothing.
        for key, value in (arguments if isinstance(arguments, dict) else {"input": arguments}).items():
            text = value if isinstance(value, str) else dumps(value)
            if "\n" in text:
                lines.append(f"  {printable(str(key))}:")
                lines += ["    | " + printable(line) for line in text.split("\n")]
            else:
                lines.append(f"  {printable(str(key))}: {printable(text)}")
    return lines


def form_details(saved, actions, complete):
    """What follows the headline where the whole form is visible (Codex and OpenCode)."""
    return "\n".join(
        [
            *(["Everything this action contains:", *full_action(actions), ""] if not complete else []),
            f"Project folder: {printable(str(saved.get('workspace') or 'unknown'))}",
            "Your agent's own permission checks still apply.",
        ]
    )


def headline(saved, actions):
    """([action line, verdict line], whether the action line shows everything)."""
    summaries = [action_summary(action, saved.get("workspace")) for action in actions]
    # First, so it stays visible where the harness cuts the line.
    cut = next(filter(None, (cut_text(action, saved.get("workspace")) for action in actions)), "")
    run = agent_label(saved) + (f"({cut}) " if cut else "") + "Run " + "; ".join(text for text, _ in summaries) + "?"
    return [run, verdict_line(saved)], len(summaries) == 1 and summaries[0][1]
