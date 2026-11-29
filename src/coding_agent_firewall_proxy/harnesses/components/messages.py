"""Text envelopes shared by API parsing and native client recognition."""

ANTHROPIC_CACHE_MARKERS = (
    {"type": "ephemeral"},
    {"type": "ephemeral", "ttl": "5m"},
    {"type": "ephemeral", "ttl": "1h"},
)


def text_content(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(
            b["text"]
            for b in value
            if isinstance(b, dict)
            and b.get("type") in ("text", "input_text", "output_text")
            and isinstance(b.get("text"), str)
        )
    return ""


# User-facing notices shared by launchers, setup and native denials.
SUBAGENT_NOTICE = (
    "Subagents are not supported yet here: delegated agent calls (for example spawn_agent, task, "
    "subagent or Claude Code's Agent/Task tool through the HTTP proxy) are denied or need approval and "
    "may be refused. Ask the agent to do the work directly. Claude Code started with "
    "`coding-agent-firewall claude` checks every subagent tool call."
)
CLAUDE_SUBAGENT_NOTICE = (
    "Subagents are covered: starting one is reviewed like any tool, and each of its tool calls is checked separately."
)
SUBAGENT_DENIAL = (
    "Subagents are not supported by the firewall yet, so this delegated call was denied. "
    "Do the work directly in this conversation instead."
)
