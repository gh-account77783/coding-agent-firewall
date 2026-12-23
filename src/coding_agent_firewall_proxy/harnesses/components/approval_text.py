"""The text of a question, for every agent.

Every question starts with the same two parts: what will run, and what the model or an always-ask rule said.
Claude Code shows about three lines of a question. Codex and OpenCode do not scroll, and in a small window a long
text pushes the answers out of sight, so they show the start and the end of a long action. Whatever is left out is
said, and ``coding-agent-firewall pending`` shows all of it. Only display text is built here; the exact action
stays authoritative in the journal.
"""

from __future__ import annotations

import json
from pathlib import Path
import re

from ...contracts import ASK_MODE_NOTE, Action, dumps
from ...rules import without_cd
from ...tool_effects import action_command

SUMMARY_LIMIT = 100
REASON_LIMIT = 120
# Codex and OpenCode: how much of a long action a question shows, so that its answers stay visible in 80 x 24.
ROOM, WIDTH = 5, 66
PENDING = "coding-agent-firewall pending"
KEY_ARGUMENTS = ("command", "cmd", "file_path", "filePath", "path", "url", "query", "prompt", "pattern")
PATH_ARGUMENTS = ("file_path", "filePath", "path")


def printable(text):
    """Escape control characters only, so paths keep their real backslashes."""
    return "".join(c if c.isprintable() or c == " " else c.encode("unicode_escape").decode() for c in text)


def clip(text, limit):
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + "..."


def middle(text, limit):
    """A text on one line. When it is too long its middle is left out, never its end: that is where a push hides."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    tail = (limit - 5) * 9 // 20
    return text[: limit - 5 - tail].rstrip() + " ... " + text[-tail:].lstrip()


def without_folder(action, workspace):
    """The arguments without a leading "cd" into the project folder itself: it changes nothing, and it hides the rest."""
    arguments = action.get("arguments")
    if not workspace or not isinstance(arguments, dict) or not isinstance(action.get("name"), str):
        return arguments
    command = action_command(Action("shown", action["name"], action.get("kind", "function"), arguments, {}))
    if command is None or command[1] is not None:
        return arguments
    short = without_cd(command[0], workspace)
    return {key: short if value == command[0] else value for key, value in arguments.items()} if short else arguments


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


def action_summary(action, workspace=None, limit=SUMMARY_LIMIT, sized=False):
    """(one line naming the tool and its key argument, whether that shows everything). ``sized`` counts the name of
    the tool towards the limit and says how much there is of an argument that does not fit."""
    arguments = without_folder(action, workspace)
    name = str(action.get("name", "tool"))
    detail, complete = None, False
    if isinstance(arguments, dict):
        key, detail = key_argument(arguments, workspace)
        # Complete only when this one argument is all the action carries
        # (Claude Code's Bash adds a free-text description).
        complete = key is not None and set(arguments) <= {key, "description"}
        if key in PATH_ARGUMENTS and detail is not None:  # Of a long path the end says which file it is.
            written = arguments.get("content")
            content = f" ({len(written)} characters of content)" if isinstance(written, str) else ""
            room = max(20, limit - len(content) - (len(name) if sized else 0))
            detail = (detail if len(detail) <= room else "..." + detail[3 - room :]) + content
            return f"{name}: {printable(detail)}", complete and not detail.startswith("...")
    elif isinstance(arguments, str):
        detail = arguments  # Custom tools such as a patch carry raw text.
    if detail is not None:
        text = printable(detail.strip("\r\n"))
    elif isinstance(arguments, dict):
        # No obvious key argument: every field with its value, as far as the line reaches.
        values = (json.dumps(value, ensure_ascii=False) for value in arguments.values())
        text = printable(", ".join(f"{key}: {value}" for key, value in zip(arguments, values, strict=True)))
        complete = text == " ".join(text.split())
    else:
        text = dumps(arguments)
    if arguments == {}:
        return name, True
    size, room = "", limit - (len(name) if sized else 0)
    if sized and len(" ".join(text.split())) > room:
        lines = len(str(detail).splitlines())
        size = f" (part of {f'{lines} lines' if lines > 1 else f'{len(str(detail)):,} characters'})"
        room -= len(size)
    shown = middle(text, max(20, room))
    return f"{name}{size}: {shown}", complete and shown == text


def verdict_line(saved, limit=REASON_LIMIT):
    """What the model thinks and why the user is asked, in one line."""
    cause = saved.get("confirmation_cause", "")
    if "NOT REVIEWED" in saved.get("review_summary", ""):
        return printable(middle(saved.get("rule") or cause or "Your rules say to always ask you about this.", limit))
    answer = {"PASS": "Model: yes", "BLOCK": "Model: no"}.get(saved.get("recommendation"))
    reason = printable(clip(str(saved.get("reason") or "").replace(ASK_MODE_NOTE, ""), limit))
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


def excerpt(lines):
    """The start and the end of these lines, as many as fit a small window, and whether that is all of them."""
    rows = [line[at : at + WIDTH] for line in lines for at in range(0, max(1, len(line)), WIDTH)]
    if len(rows) <= ROOM:
        return rows, True
    start = ROOM // 2
    return [*rows[:start], f"  ... {len(rows) - ROOM + 1} lines not shown ...", *rows[start + 1 - ROOM :]], False


def headline(saved, actions, limit=SUMMARY_LIMIT, sized=False):
    """(the line that says what will run, whether it shows everything)."""
    label = agent_label(saved) + "Run "
    room = limit - len(label) - 3 if sized else limit
    summaries = [action_summary(action, saved.get("workspace"), room, sized) for action in actions]
    return label + "; ".join(text for text, _ in summaries) + "?", len(summaries) == 1 and summaries[0][1]


def short_question(saved, actions):
    """The question where its answers stand below it and nothing scrolls (Codex and OpenCode)."""
    line, complete = headline(saved, actions)
    if complete:
        return [line, verdict_line(saved)]
    shown = [{**action, "arguments": without_folder(action, saved.get("workspace"))} for action in actions]
    rows, whole = excerpt(full_action(shown))
    names = "; ".join(str(action.get("name", "tool")) for action in actions)
    return [
        f"{agent_label(saved)}Run {names}?",
        *rows,
        *([] if whole else [f"Read all of it in another terminal: {PENDING}"]),
        verdict_line(saved),
    ]
