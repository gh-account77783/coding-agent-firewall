"""Observed Claude auxiliary prompts and system envelopes, never permissions."""

from ..components.messages import ANTHROPIC_CACHE_MARKERS, text_content

CLAUDE_SUGGESTION_PREFIX = "[SUGGESTION MODE: Suggest what the user might naturally type next into Claude Code.]"
CLAUDE_SUGGESTION_FORMAT = "Format: 2-12 words"
CLAUDE_SUGGESTION_SUFFIX = "Reply with ONLY the suggestion, no quotes or explanation."
CLAUDE_RECAP_PROMPT = (
    "The user stepped away and is coming back. Recap in under 40 words, 1-2 plain sentences, "
    "no markdown. Lead with the overall goal and current task, then the one next action. "
    "Skip root-cause narrative, fix internals, secondary to-dos, and em-dash tangents."
)


def claude_auxiliary_text(value: str) -> bool:
    """Known harness prompts only; this classification never permits tools."""
    return value.strip() == CLAUDE_RECAP_PROMPT or claude_suggestion_text(value)


def claude_suggestion_text(value: str) -> bool:
    """Recognize Claude Code's bounded ghost-text generator, not general prose."""
    return (
        value.startswith(CLAUDE_SUGGESTION_PREFIX)
        and CLAUDE_SUGGESTION_FORMAT in value
        and value.rstrip().endswith(CLAUDE_SUGGESTION_SUFFIX)
    )


def claude_system_context(item: dict) -> bool:
    """Text-only system envelopes are context, not user approval or revocation.

    Applies only under the existing trusted-Claude provenance assumption. No
    user-role text is stripped and no system text is promoted to authorization.
    """
    if not isinstance(item, dict) or set(item) != {"role", "content"} or item["role"] != "system":
        return False
    content = item["content"]
    if isinstance(content, str):
        return True
    return isinstance(content, list) and all(
        isinstance(b, dict)
        and b.get("type") == "text"
        and isinstance(b.get("text"), str)
        and set(b) <= {"type", "text", "cache_control"}
        and ("cache_control" not in b or b["cache_control"] in ANTHROPIC_CACHE_MARKERS)
        for b in content
    )


def conversation_tail(items):
    """Remove only recognized trailing system envelopes, without editing turns."""
    while items and claude_system_context(items[-1]):
        items = items[:-1]
    return items


def is_auxiliary(provider, data, headers):
    if provider != "anthropic" or not headers.get("x-claude-code-session-id"):
        return False
    if not data.get("tools"):
        return True
    messages = data.get("messages")
    if not isinstance(messages, list) or not messages:
        return False
    messages = conversation_tail(messages)
    if not messages:
        return False
    last = messages[-1]
    return (
        isinstance(last, dict)
        and last.get("role") == "user"
        and claude_auxiliary_text(text_content(last.get("content")))
    )
