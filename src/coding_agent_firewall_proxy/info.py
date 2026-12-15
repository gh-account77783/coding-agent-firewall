"""``coding-agent-firewall info``: where everything is stored and what is chosen. Contacts nothing, reads no keys."""

import argparse
import os
from pathlib import Path
from types import SimpleNamespace

from . import __version__
from .contracts import FirewallError, input_token_limit, pass_gate
from .reviewers.factory import DEFAULT_KEY_ENVIRONMENT, base_settings, create_reviewer, extra_settings
from .settings import FIELDS, config_directory, launch_defaults, load_settings, tool_calls_for


def row(label, value):
    print(f"  {label:<14}{value}")


def location(value):
    if not value:
        return "none chosen"
    path = Path(value).expanduser().resolve()
    return str(path) + ("" if path.exists() else "  (missing)")


def key_source(config):
    if config["supervisor_provider"] == "ollama":
        return "not needed for a model on this computer"
    if config.get("supervisor_credential_ref"):
        return "your operating system's password store"
    if config.get("supervisor_env_file"):
        return f"the file {location(config['supervisor_env_file'])}, which holds it as plain text"
    return "the environment variable " + (config.get("supervisor_key_env") or DEFAULT_KEY_ENVIRONMENT)


def main(argv):
    parser = argparse.ArgumentParser(
        prog="coding-agent-firewall info", description="Show where settings, rules and sessions are stored."
    )
    parser.parse_args(argv)
    print(f"\n  Coding Agent Firewall {__version__}\n")
    row("Settings", location(config_directory() / "settings.json"))
    result = 0
    try:
        if not load_settings():
            print("  Setup has not been run yet. Start it with: coding-agent-firewall setup")
        args = launch_defaults(SimpleNamespace())
        config = {**extra_settings(args), **base_settings(args)}
        create_reviewer(None, config)  # Refuses an address with embedded credentials before it is shown.
        row("Rules", location(getattr(args, "rules", None)))
        row("Policy", location(getattr(args, "policy", None)))
        print()
        row("Model", config["supervisor_model"])
        row("Address", config["supervisor_url"])
        row("API key", key_source(config))
        asks = (
            "about every action the model checks"
            if config.get("supervisor_approval_mode") == "ask"
            else f"when the score is {pass_gate(config.get('supervisor_pass_gate')):g} or lower"
        )
        row("Asks you", asks)
        size = input_token_limit(config.get("supervisor_context_limit"))
        row("Session size", f"{size // 1024}K tokens, about {tool_calls_for(size)} actions")
        for variable in FIELDS.values():
            if variable in os.environ:
                print(f"  {variable} in your environment overrides the saved value")
    except (FirewallError, OSError, ValueError):
        print("  The settings cannot be used. Run: coding-agent-firewall doctor")
        result = 1

    from .harnesses.claude_code.launcher import default_state_dir as claude_sessions
    from .harnesses.codex.launcher import default_state_dir as codex_sessions
    from .harnesses.opencode.launcher import default_state_dir as opencode_sessions

    print("\n  Sessions, as plain text: what you asked, what the agent did and every decision")
    row("Claude Code", claude_sessions())
    row("Codex", codex_sessions())
    row("OpenCode", opencode_sessions())
    print("\n  All commands: coding-agent-firewall --help")
    print("  Guide: https://github.com/gh-account77783/coding-agent-firewall\n")
    return result
