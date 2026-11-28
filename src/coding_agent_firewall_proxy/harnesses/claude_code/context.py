"""A supervisor-only view of observed Claude Code user content blocks.

The original request and journal remain authoritative for history/replay checks.
This adapter relies on the prototype's trusted-harness assumption. Markers are
not authenticated provenance; unknown or ambiguous layouts are retained.
"""

from __future__ import annotations

import re

from ...contracts import digest
from ..components.messages import text_content

PROFILE = "claude-user-context-v1"
_SKILL = re.compile(
    r"<command-message>([A-Za-z0-9_-]+)</command-message>\s*"
    r"<command-name>\1</command-name>\s*"
    r"<skill-format>true</skill-format>"
)
_REMINDER = re.compile(r"<system-reminder>([\s\S]*?)</system-reminder>")


def _leading_reminders(text: str) -> tuple[str, int]:
    """Only complete leading blocks; never cut out inline/quoted user content."""
    remaining, count = text, 0
    while True:
        candidate = remaining.lstrip()
        match = _REMINDER.match(candidate)
        if match is None or "<system-reminder>" in match[1]:
            break
        tail = candidate[match.end() :]
        # A delimiter embedded in ordinary prose is not a block boundary.
        if tail and not tail.startswith(("\n", "\r\n")):
            break
        remaining, count = tail, count + 1
    return (remaining.strip() if count else text), count


def user_view(content) -> dict | None:
    """Return a filtered view only when text block boundaries support it."""
    original = text_content(content)
    if not original:
        return None
    blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content
    if not isinstance(blocks, list):
        return None
    kept, reminders, skills = [], 0, 0
    index = 0
    while index < len(blocks):
        block = blocks[index]
        index += 1
        if (
            not isinstance(block, dict)
            or block.get("type") not in ("text", "input_text", "output_text")
            or not isinstance(block.get("text"), str)
        ):
            continue
        if block["type"] != "text":
            kept.append(block["text"])
            continue
        text, removed = _leading_reminders(block["text"])
        reminders += removed
        # The reference must be a separate text block, immediately after the
        # complete argument-free metadata block. Never consume a string suffix.
        skill = _SKILL.fullmatch(text.strip())
        if skill and index < len(blocks):
            following = blocks[index]
            if (
                isinstance(following, dict)
                and following.get("type") == "text"
                and isinstance(following.get("text"), str)
                and (
                    following["text"].startswith("Base directory for this skill: ")
                    or (
                        skill[1] == "workflow-authoring"
                        and following["text"].startswith("# Workflow authoring reference\n")
                    )
                )
            ):
                skills += 1
                index += 1
                continue
        if text:
            kept.append(text)
    if not reminders and not skills:
        return None
    return {
        "profile": PROFILE,
        "source_hash": digest(original),
        "text": "\n".join(kept),
        "removed": {"reminder_blocks": reminders, "skill_references": skills},
    }


def request_views(data: dict) -> dict[str, dict]:
    """Only internally computed views are used, never client-supplied isMeta flags."""
    views = {}
    ambiguous = set()
    for item in data["messages"]:
        if item.get("role") != "user":
            continue
        original = text_content(item.get("content"))
        key = digest(original)
        view = user_view(item.get("content"))
        if key in views and views[key] != view:
            ambiguous.add(key)
        views[key] = view
    return {key: view for key, view in views.items() if view is not None and key not in ambiguous}
