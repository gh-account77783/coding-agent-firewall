"""User-facing notices shared by launchers, setup and native denials."""

SUBAGENT_NOTICE = (
    "Subagents are covered: your rules or the reviewer decide whether one may start, each of its tool calls is "
    "checked separately, and a subagent started for an earlier instruction may not act after you give a new one."
)
# Agent work the firewall cannot follow (scheduled runs, another agent process or a cloud subagent).
UNGUARDED_AGENT_DENIAL = (
    "This tool starts agent work the firewall cannot guard, so it was denied. "
    "Do the work directly in this conversation, or through a subagent."
)
# Why a subagent's own action is withheld. Each subagent belongs to the human instruction it was started for.
SUBAGENT_UNDELEGATED = (
    "This subagent was not started through a firewall-reviewed delegation for the current instruction, so it "
    "may not act. Start subagents only with the agent's delegation tool."
)
# A prompt that starts with an agent's report and continues with a person's words.
MIXED_AGENT_PROMPT = (
    "This message starts with an agent's report and has more text after it. The firewall never takes an agent's "
    "report as your instruction, so it did not record this message. Send your own words as a separate message."
)
SUBAGENT_UNKNOWN = "The firewall has no record of this subagent starting, so its actions are withheld."
SUBAGENT_STALE = (
    "This subagent was started for an earlier instruction, so the firewall withholds its further actions. "
    "Ask the main agent to start it again for the current task."
)
