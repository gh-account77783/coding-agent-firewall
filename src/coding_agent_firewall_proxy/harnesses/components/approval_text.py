"""The text of a question, for every agent.

Every question starts with the same two parts: what will run, and what the model or an always-ask rule said.
Claude Code shows about three lines of a question. Codex and OpenCode do not scroll, and in a small window a long
text pushes the answers out of sight, so a question is made for the size of the window and shows the start and the end
of a long action. "Every time in this session" is offered only where the whole action can be read. Whatever is left out is
said, and ``coding-agent-firewall pending`` shows all of it. Only display text is built here; the exact action
stays authoritative in the journal.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import textwrap

from ...contracts import ASK_MODE_NOTE, MISSING_SCORE_NOTE, RULE_CONFIRMATION_NOTE, Action, dumps
from ...rules import without_cd
from ...tool_effects import action_command

SUMMARY_LIMIT = 100
REASON_LIMIT = 120
# Codex and OpenCode: the lines of the window that a question cannot use (its frame, the keys, what stays above it), and
# the columns. Seen in Codex 0.177 and OpenCode 2.2.5 at 60x20, 80x24 and 110x36.
TAKEN = {"codex": (9, 6), "opencode": (10, 10)}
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
    shown = middle(text, max(12, room))
    return f"{name}{size}: {shown}", complete and shown == text


def model_answer(saved, limit, cause=""):
    """What the model said about the action, and why."""
    answer = {"PASS": "Model: yes", "BLOCK": "Model: no"}.get(saved.get("recommendation"))
    reason = printable(clip(plain_reason(saved), limit))
    if answer is None:
        return " ".join(filter(None, ("The model could not check this.", reason)))
    score = re.search(r"PASS score: ([0-9.]+)", saved.get("review_summary", ""))
    if score:
        answer += f", score {float(score.group(1)):.2f}"
    # "No" needs no further cause; the reason says why.
    return " ".join(filter(None, (answer + ".", "" if answer.startswith("Model: no") else cause, reason)))


def plain_reason(saved):
    """The model's reason without the notes the journal adds to it."""
    reason = str(saved.get("reason") or "")
    for note in (ASK_MODE_NOTE, MISSING_SCORE_NOTE, RULE_CONFIRMATION_NOTE):
        reason = reason.replace(note, "")
    return reason.strip()


def verdict_lines(saved, limit=REASON_LIMIT):
    """Why the user is asked, the most important thing first, each on a line of its own."""
    cause = saved.get("confirmation_cause", "")
    if saved.get("rule"):
        model = model_answer(saved, limit) if saved.get("checked") else ""
        return [
            *filter(
                None, (printable(middle(saved["rule"], limit)), printable(clip(saved.get("also") or "", limit)), model)
            )
        ]
    if "NOT REVIEWED" in saved.get("review_summary", ""):
        return [printable(middle(cause or "Your rules say to always ask you about this.", limit))]
    return [model_answer(saved, limit, cause)]


def verdict_line(saved, limit=REASON_LIMIT):
    """The same in one line."""
    return " ".join(line if line[-1:] in ".!?" else line + "." for line in verdict_lines(saved, limit))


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


def rows_of(text, width):
    """How many rows a text takes, wrapped at this width."""
    return sum(len(textwrap.wrap(line, width)) or 1 for line in text.split("\n"))


def read_all(width):
    long = f"Read all of it in another terminal: {PENDING}"
    return long if len(long) <= width else f"All of it: {PENDING}"


def excerpt(lines, room, width):
    """The start and the end of these lines, as many as there is room for, and whether that is all of them. A line that
    goes on in the next row is moved in, so that no part of an action can pass for a line of the question."""
    rows = []
    for line in lines:
        rows.append(line[:width])
        rows += ["    " + line[at : at + width - 4] for at in range(width, len(line), width - 4)]
    if len(rows) <= room:
        return rows, True
    room = max(3, room)
    start = room // 2
    return [*rows[:start], f"  ... {len(rows) - room + 1} lines not shown ...", *rows[start + 1 - room :]], False


def headline(saved, actions, limit=SUMMARY_LIMIT, sized=False):
    """(the line that says what will run, whether it shows everything)."""
    label = agent_label(saved) + "Run "
    room = limit - len(label) - 3 if sized else limit
    summaries = [action_summary(action, saved.get("workspace"), room, sized) for action in actions]
    return label + "; ".join(text for text, _ in summaries) + "?", len(summaries) == 1 and summaries[0][1]


def short_question(saved, actions, client, window=(80, 24)):
    """(the lines of a question where its answers stand below it and nothing scrolls (Codex and OpenCode), whether
    "every time in this session" may be offered: the whole action and all answers can be read)."""
    taken, margin = TAKEN[client]
    width = max(30, min(window[0] - margin, 100))
    verdict = verdict_lines(saved)
    offered = saved.get("session_choice") is True
    # One row for each answer; Codex explains them in two more.
    room = window[1] - taken - 2 - (2 if client == "codex" else 0) - sum(rows_of(line, width) for line in verdict)
    line, complete = headline(saved, actions)
    if complete:
        return [line, *verdict], offered and rows_of(line, width) < room
    shown = [{**action, "arguments": without_folder(action, saved.get("workspace"))} for action in actions]
    names = "; ".join(str(action.get("name", "tool")) for action in actions)
    lines, hint = full_action(shown), read_all(width)
    if offered:
        rows, whole = excerpt(lines, room - 2, width)
        if whole and room > 4:
            return [f"{agent_label(saved)}Run {names}?", *rows, *verdict], True
    rows, whole = excerpt(lines, min(room - 1 - rows_of(hint, width), 12), width)
    return [f"{agent_label(saved)}Run {names}?", *rows, *([] if whole else [hint]), *verdict], False


def claude_question(saved, actions, window=(80, 24)):
    """The same for Claude Code, whose question shows three lines, each cut at the width of the window. A command that
    needs two of them gets them: seeing all of it says more than the model's reason, which `pending` shows in full."""
    width = max(40, min(window[0], 160) - 6)
    offered = saved.get("session_choice") is True
    line, complete = headline(saved, actions, width, sized=True)
    verdict = verdict_lines(saved, 2 * width)
    if len(verdict) > 1:  # An always-ask rule about one part of a command that does more.
        rule, *rest = verdict
        rest = clip(" ".join(part if part[-1:] in ".!?" else part + "." for part in rest), width - 3)
        return [
            line,
            rest,
            middle(rule, width) if complete else rule.split(" always asks")[0] + f". All: {PENDING}",
        ], False
    if not complete:
        full, shown = headline(saved, actions, 2 * width)
        if shown and len(full) <= 2 * width - 2:
            return [full[:width], "| " + full[width:], clip(verdict[0], width - 3)], offered
        return [line, clip(verdict[0], width - 3), read_all(width)], False
    first, *rest = textwrap.wrap(verdict[0], width)
    return [line, first, *([clip(" ".join(rest), width - 3)] if rest else [])], offered


CHOICES = {
    "codex": "Approve once = this one time. Deny or Esc = block it.",
    "claude": "Accept = run once. Decline or Esc = deny.",
}
SESSION_CHOICES = {
    "codex": "Every time = exactly this again, until you close Codex. Deny or Esc = block it.",
    "claude": "Accept = run once, or every time if you switch that on. Decline = deny.",
}


def question(client, saved, window=(80, 24)):
    """(text of the question, whether it offers "every time in this session"). ``saved["session_choice"]`` says
    whether the action may have that answer at all; it is given only to somebody who can read what it is for."""
    # Original wire envelopes stay in the journal; each action is shown once.
    actions = [{key: value for key, value in action.items() if key != "original"} for action in saved["actions"]]
    if client == "claude":
        lines, every_time = claude_question(saved, actions, window)
        lines += [(SESSION_CHOICES if every_time else CHOICES)[client]] if len(lines) < 3 else []
    else:
        lines, every_time = short_question(saved, actions, client, window)
        if client == "codex":
            lines.append((SESSION_CHOICES if every_time else CHOICES)[client])
    return "\n".join(lines), every_time
