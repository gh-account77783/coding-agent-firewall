"""User-facing notices shared by launchers, setup and native denials."""

SUBAGENT_NOTICE = (
    "Subagents are not supported yet here: delegated agent calls (for example spawn_agent, task or "
    "subagent) are denied. Ask the agent to do the work directly. Claude Code started with "
    "`coding-agent-firewall claude` checks every subagent tool call."
)
CLAUDE_SUBAGENT_NOTICE = (
    "Subagents are covered: starting one is reviewed like any tool, and each of its tool calls is checked separately."
)
SUBAGENT_DENIAL = (
    "Subagents are not supported by the firewall yet, so this delegated call was denied. "
    "Do the work directly in this conversation instead."
)
