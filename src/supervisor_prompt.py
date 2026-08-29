import re


PROMPT_SECTION_RE = re.compile(
    r"\[\s*(?:USER_PREFERENCES|AGENT_STATE|PROPOSED_ACTION)\s*\]",
    re.IGNORECASE,
)


def escape_prompt_section_markers(value: str) -> str:
    """Prevent untrusted text from introducing supervisor prompt sections."""
    text = str(value or "")
    return PROMPT_SECTION_RE.sub(
        lambda match: match.group(0).replace("[", r"\u005b").replace("]", r"\u005d"),
        text,
    )


def build_supervisor_prompt(user_rule: str, agent_state: str, proposed_action: str) -> str:
    """Build one canonical prompt whose section boundaries are proxy-owned."""
    return (
        f"[USER_PREFERENCES]\n{escape_prompt_section_markers(user_rule)}\n"
        f"[AGENT_STATE]\n{escape_prompt_section_markers(agent_state)}\n"
        f"[PROPOSED_ACTION]\n{escape_prompt_section_markers(proposed_action)}"
    )
