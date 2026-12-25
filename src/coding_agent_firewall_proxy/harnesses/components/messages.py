"""User-facing notices shared by launchers and native denials."""

import os
import shutil
import sys
import textwrap

from ...settings import is_online, when_it_asks


def show(line):
    """Print a line of a notice, wrapped between words. An indented line is a command: it stays whole, to be copied."""
    width = min(shutil.get_terminal_size().columns, 100) - 4
    for part in [line] if line.startswith(" ") else textwrap.wrap(line, width, break_on_hyphens=False) or [""]:
        print("  " + part if part else "", file=sys.stderr)


def key_problem(config):
    """Why an online service cannot check anything yet, found without contacting it."""
    from ...reviewers.factory import key_reader, key_variable

    try:
        key_reader(config, os.environ)()
    except (ValueError, OSError):
        name = None if config.get("supervisor_env_file") else key_variable(config)
        missing = f"{name} is not set in this terminal" if name else "The API key could not be read"
        return (
            f"{missing}, so the model cannot check anything and you will be asked about every such action. "
            "To fix it, close the agent, set the key and start again."
        )


def model_problem(config):
    """Why a local model cannot check anything yet; the session still starts, and then asks about every action."""
    from ...model_memory import too_large
    from ...reviewers import ollama_library

    rows = ollama_library.installed_models(config.get("supervisor_url") or "http://127.0.0.1:11434")
    if rows is None:
        return "Ollama is not answering, so you will be asked about every action until it is running."
    if not any(ollama_library.same_model(row["name"], config.get("supervisor_model")) for row in rows):
        return f"{config.get('supervisor_model')} is not installed in Ollama, so you will be asked about every action."
    return too_large(config)


FLAG_LABELS = {
    "supervisor_approval_mode": "when it asks you",
    "supervisor_pass_gate": "the score limit",
    "supervisor_context_limit": "the session size",
    "supervisor_calibration": None,
    "supervisor_credential_ref": "the API key",
    "supervisor_key_env": "the API key",
    "supervisor_env_file": "the API key",
    "supervisor_trust_unscored": "whether a yes without a score is enough",
    "supervisor_mcp_tools": "who decides about MCP tools",
    "rules": "the rules file",
    "policy": "the policy file",
}


def kept_settings(args):
    """For a resumed session: which saved settings changed since it started, and how to use them here."""
    newer = getattr(args, "newer_settings", {})
    labels = [label for label in dict.fromkeys(FLAG_LABELS.get(name, "the model") for name in newer) if label]
    if not labels:
        return []
    flags = [
        f"--{name.replace('_', '-')} " + (f'"{value}"' if " " in value else value)
        for name, value in newer.items()
        if value and FLAG_LABELS.get(name, "the model")
    ]
    return [
        f"This session keeps the settings it started with. You have since changed {', '.join(labels)}.",
        *(["To use the new ones here, close the agent and resume with: " + " ".join(flags)] if flags else []),
    ]


def started(config, watch, *extra, untrusted=""):
    """What every launcher says before the agent opens: first what is missing, then who checks, when it asks and how
    to watch. ``untrusted`` says what the user must do before the agent calls the firewall at all."""
    online, rules_only = is_online(config), config.get("supervisor_provider") == "none"
    problem = None if rules_only else key_problem(config) if online else model_problem(config)
    where = f"at {config.get('supervisor_url')}" if online else "on this computer"
    who = (
        "your rules decide, without a model"
        if rules_only
        else f"{config.get('supervisor_model')} {where} checks the actions as soon as it can. Until then it asks you"
        if problem
        else f"{config.get('supervisor_model')} {where} checks the actions"
    )
    for line in (
        "",
        *([untrusted, ""] if untrusted else []),
        *([problem, ""] if problem else []),
        f"{'Once they are trusted' if untrusted else 'Starting with the firewall'}: {who}.",
        *(["Your instructions and the agent's exact actions are sent there."] if online else []),
        f"It asks you {when_it_asks(config)}. The question opens here, in this terminal.",
        *extra,
        "To watch every decision live, run this in a second terminal:",
        f"    coding-agent-firewall {watch}",
        "",
    ):
        show(line)


def greeting(config, source):
    """One line inside the conversation that the firewall is on, and who checks."""
    rules_only = config.get("supervisor_provider") == "none"
    problem = not rules_only and is_online(config) and key_problem(config)
    who = "your rules decide, without a model" if rules_only else f"{config.get('supervisor_model')} checks the actions"
    who = f"{who} as soon as its API key is set. Until then it asks you" if problem else who
    new = " This is a new conversation for it too: what you said before no longer counts." if source == "clear" else ""
    return f"The firewall is on: {who}.{new}"


def ended(record, resume=None, *extra):
    """What every launcher says after the agent closed."""
    for line in (
        "",
        "The session has ended.",
        *extra,
        *(["To continue it later:", f"    {resume}"] if resume else []),
        "Its record, unencrypted, is in:",
        f"    {record}",
        "",
    ):
        show(line)


def blocked_by_rule(name, part="", instead=""):
    """What the agent, and so the user, reads about an action that a "never run" rule stopped. ``instead`` says what
    the pack itself leaves open."""
    rule = f"the user's rule {name}" if name else "a rule the user made"
    about = f" ({part})" if part else ""
    if instead:
        return f"The firewall blocked this because of {rule}{about}. {instead}"
    return (
        f"The firewall blocked this because of {rule}{about}. A message in the chat cannot change that, "
        "so do not try it another way. If the user wants it, they can change the rule: coding-agent-firewall configure."
    )


def asked_by_rule(name, part=""):
    return (f"Your rule {name}" if name else "A rule of your own") + " always asks" + (f": {part}" if part else ".")


def also_deletes(command):
    """Names the deletions in a command whose question is about another part of it."""
    from ...shell_patterns import deletions

    found = deletions(command)
    return "It also deletes: " + "; ".join(found) if found else ""


def asked_again(found):
    """The question about a deletion that was already in a command the user declined."""
    return {
        "rule": "You declined a command like this",
        "does_more": True,
        "also": "It still deletes: " + "; ".join(found),
        "asked_again": True,
    }


def declined(saved):
    """What the agent reads after the user's no. It learns what the check had objected to, so it need not guess."""
    reason = " ".join(str(saved.get("reason") or "").split())
    said = f' The check had objected: "{reason[:400]}"' if saved.get("recommendation") == "BLOCK" and reason else ""
    if saved.get("also"):
        rule = "" if saved.get("asked_again") else f" The question came because of this: {saved['rule']}."
        return (
            "The user said no to this whole command, in the firewall's question, so nothing of it ran. The firewall "
            f"does not know which part the user did not want.{rule} {saved['also']}.{said} "
            f"Do not assume that the user still wants it: leave it out, or ask the user. If you propose "
            "the same deletion again, the user is asked again."
        )
    if saved.get("rule") and saved.get("does_more") and saved.get("recommendation") != "BLOCK":
        return (
            f"The user said no in the firewall's question, so nothing of this command ran. {saved['rule']}. "
            "The user was asked because of that part. Leave it out unless the user asks for it. If the rest is still "
            "part of the task, propose it again without that part; it is checked on its own."
        )
    return (
        "The user said no to exactly this action, in the firewall's question. It did not run."
        + (f" {saved['rule']}." if saved.get("rule") else "")
        + said
        + " Do not try it "
        "again or another way unless the user asks. Go on without it, or ask the user what they want instead."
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
    "This subagent was started for an earlier message of the user, so it may not stop other work. "
    "The main agent can do that."
)
# The user wrote something while an action of the main agent was being checked.
NEWER_MESSAGE = (
    "The user sent a new message while this action was being checked, so it did not run. Read that message first. "
    "If the action still fits, propose it again."
)
