"""``coding-agent-firewall doctor``: a short checklist with a fix for each problem.

Reads settings and metadata only. Nothing is sent to a model unless --live is given.
"""

from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import Path
import subprocess

import httpx

from .contracts import FirewallError, input_token_limit
from .onboarding import AGENTS, ask_session_key
from .reviewers.factory import add_arguments, create_reviewer, session_key_missing
from .reviewers.http import DIRECT
from .rules import Policy
from .model_memory import too_large
from .settings import (
    FIELDS,
    config_directory,
    is_online,
    launch_defaults,
    load_settings,
    trusts_unscored,
    when_it_asks,
)
from .ui import mark


def line(good, text, fix=""):
    print(f"  {mark(good)} {text}" + (f"\n      Fix: {fix}" if fix else ""))
    return good


def check_claude(path):
    from .harnesses.claude_code.hooks import MINIMUM_VERSION
    from .harnesses.claude_code.launcher import command_for, hooks_refused, installed_version

    version = installed_version(command_for(path), dict(os.environ))
    if version is None or version < MINIMUM_VERSION:
        needed = ".".join(map(str, MINIMUM_VERSION))
        return line(False, f"Claude Code is older than {needed}", "claude update")
    if refused := hooks_refused(os.getcwd(), os.environ):
        return line(False, refused)
    return line(True, "Claude Code " + ".".join(map(str, version)))


def check_codex(path):
    from .harnesses.codex.hook_launcher import settings_conflict
    from .harnesses.codex.launcher import command_for, compatible, native_info

    info = native_info(command_for(path), dict(os.environ))
    if not compatible(info):
        return line(False, "Codex is installed but has no tool hooks", "update Codex, then run doctor again")
    if info["login"] != "chatgpt":
        return line(False, "Codex is not signed in with ChatGPT", "codex login")
    if conflict := settings_conflict([], os.environ, os.getcwd()):
        return line(False, conflict)
    version = info["version"].split()[-1] if info["version"] else ""
    return line(True, f"Codex {version}. Check in Codex with /hooks that the firewall's hooks are trusted.")


def check_opencode(path):
    from .harnesses.opencode.launcher import command_for, verify_version

    return line(True, f"OpenCode {verify_version(command_for(path))}")


def check_agents(saved):
    """True when at least one agent can be used; an agent that is not installed is not a problem."""
    checks = {"claude": check_claude, "codex": check_codex, "opencode": check_opencode}
    results = []
    for name, title in AGENTS.items():
        path = saved.get(name + "_path")
        try:
            results.append(checks[name](path if path and Path(path).is_file() else None))
        except (FirewallError, OSError, subprocess.SubprocessError):
            line(None, f"{title} was not found" + ("" if name != "opencode" else " (version 2 is needed)"))
    if not results:
        return line(False, "No coding agent can be used", "install Claude Code, Codex or OpenCode")
    return any(results)


def check_rules(config):
    try:
        rules, policy = config.get("rules"), config.get("policy")
        Policy.load(Path(rules) if rules else None, Path(policy) if policy else None)
        return line(True, "Rules and policy can be read")
    except (FirewallError, OSError, ValueError) as error:
        return line(False, f"Rules or policy cannot be used: {error}", "coding-agent-firewall configure")


def check_reviewer(config, live):
    if config.get("supervisor_provider") == "none":
        return line(True, "No model is used: your rules decide, and you decide about everything else")
    model = config.get("supervisor_model") or "gemma4:e4b"
    online = is_online(config)
    if live:
        ask_session_key(config, os.environ)
    elif session_key_missing(config, os.environ):
        text = f"Model {model} (online service): you type its key each time you start an agent. doctor --live tests it"
        line(None, text)
        return True

    async def run():
        async with httpx.AsyncClient(mounts=DIRECT) as client:
            reviewer = create_reviewer(client, config)
            ready = await reviewer.context_counter() is not None
            if not ready or not live:
                return ready, reviewer.deployment.get("status_reason", ""), None
            from .supervisor import messages_for

            batch = {"actions": [{"name": "Read", "arguments": {"file_path": "README.md"}}]}
            return ready, "", await reviewer.review(messages_for("doctor", Policy.load(None, None), [], batch))

    try:
        ready, reason, review = asyncio.run(run())
    except (FirewallError, ValueError, OSError, httpx.HTTPError) as error:
        ready, reason, review = False, str(error) if isinstance(error, ValueError) else "", None
    if not ready:
        fix = "coding-agent-firewall configure" if online else f"start Ollama; if needed, ollama pull {model}"
        return line(False, f"The model {model} cannot be used. {reason}".strip(), fix)
    where = "online service" if online else "this computer"
    if not online:
        line(True, f"Model {model} ({where})")
    elif not live:
        line(None, f"Model {model} ({where}) is configured. Not contacted; doctor --live tests it")
    if not online and (problem := too_large(config)):
        return line(False, problem, "coding-agent-firewall configure")
    if live:
        answered = f"Model {model} ({where}): test review answered" if online else "Test review answered"
        if review.recommendation is None:
            return line(
                False,
                f"The test review with {model} did not work. " + review.reason,
                "run doctor --live again; if it keeps failing, coding-agent-firewall configure",
            )
        if review.pass_score is not None:
            return line(True, answered + " with a score")
        if trusts_unscored(config):
            return line(True, answered + ". It gives no score, and you chose that its yes is enough")
        # In ask mode no score is requested, and the user is asked every time anyway.
        if config.get("supervisor_approval_mode") != "ask":
            config["supervisor_approval_mode"] = "ask"  # Only for what show_choices prints: this is what will happen.
            return line(True, answered + " without a score, so you are asked about every action it checks")
        return line(True, answered)
    return True


def show_choices(config):
    print("\n  Your choices")
    print("      Asks you " + when_it_asks(config))
    if config.get("supervisor_provider") != "none":  # Only what a model has to read limits a session.
        size = input_token_limit(config.get("supervisor_context_limit"))
        print(f"      Sessions up to {size // 1024}K tokens")
    print("      Saved in " + str(config_directory() / "settings.json"))
    for variable in FIELDS.values():
        if variable in os.environ:
            print(f"      {variable} in your environment overrides the saved value")


def main(argv):
    parser = argparse.ArgumentParser(
        prog="coding-agent-firewall doctor", description="Check your agents, the model and your settings."
    )
    parser.add_argument(
        "--live", action="store_true", help="also run one tiny test review; an online service may charge for it"
    )
    parser.add_argument("--supervisor-url", help="check this address instead of the saved one")
    parser.add_argument("--supervisor-model", help="check this model instead of the saved one")
    parser.add_argument("--rules", help="check this rules file instead of the saved one")
    parser.add_argument("--policy", help="check this policy file instead of the saved one")
    add_arguments(parser)
    args = parser.parse_args(argv)
    print()
    try:
        saved = load_settings()
        launch_defaults(args)
        config = {name: getattr(args, name) for name in FIELDS if getattr(args, name, None) is not None}
        if not saved and not config:
            line(False, "Setup has not been run yet", "coding-agent-firewall")
            return 1
        results = [check_agents(saved), check_rules(config), check_reviewer(config, args.live)]
        show_choices(config)
    except (FirewallError, OSError, ValueError) as error:
        reason = str(error) if isinstance(error, FirewallError) else "The settings file cannot be read."
        line(False, reason, f"correct or delete {config_directory() / 'settings.json'}, then run setup")
        return 1
    ready = all(results)
    print("\n  " + ("Everything is ready." if ready else "Fix the points marked above, then run doctor again.") + "\n")
    return 0 if ready else 1
