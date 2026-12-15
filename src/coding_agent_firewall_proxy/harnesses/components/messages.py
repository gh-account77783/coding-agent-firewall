"""User-facing notices shared by launchers and native denials."""

import sys

from ...contracts import pass_gate


def started(config, watch, *extra):
    """What every launcher says before the agent opens: who checks, when it asks, and how to watch."""
    online = config.get("supervisor_provider") not in ("", "ollama", None)
    asks = (
        "about every action the model checks"
        if config.get("supervisor_approval_mode") == "ask"
        else f"when the model says no or its score is {pass_gate(config.get('supervisor_pass_gate')):g} or lower"
    )
    where = f"at {config.get('supervisor_url')}" if online else "on this computer"
    for line in (
        "",
        f"The firewall is on. {config.get('supervisor_model')} {where} checks the actions.",
        *(["Your instructions and the agent's exact actions are sent there."] if online else []),
        f"It asks you {asks}. The question opens here, in this terminal.",
        *extra,
        f"To watch every decision live, run this in a second terminal: coding-agent-firewall {watch}",
        "",
    ):
        print("  " + line if line else "", file=sys.stderr)


def ended(record, resume=None, *extra):
    """What every launcher says after the agent closed."""
    for line in (
        "",
        "The session has ended.",
        *extra,
        *([f"To continue it later: {resume}"] if resume else []),
        f"Its record is in {record}",
        "",
    ):
        print("  " + line if line else "", file=sys.stderr)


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
