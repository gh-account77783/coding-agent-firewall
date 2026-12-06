"""Read-only configuration and usage information without reviewer requests."""

import argparse
import os
from pathlib import Path
from types import SimpleNamespace

from . import __version__
from .contracts import FirewallError
from .reviewers.factory import KEY_ENVIRONMENTS, base_settings, extra_settings
from .settings import FIELDS, config_directory, launch_defaults, load_settings


def file_location(label, value):
    if value:
        path = Path(value).expanduser().resolve()
        print(f"{label}: {path}" + (" (missing)" if not path.is_file() else ""))
    else:
        print(f"{label}: not selected")


def main(argv):
    parser = argparse.ArgumentParser(
        prog="coding-agent-firewall info",
        description="Show configuration paths, reviewer selection and usage without loading a model or reading API keys.",
    )
    parser.parse_args(argv)
    print(f"Coding Agent Firewall Proxy {__version__}")
    print("Experimental coding-agent tool-call review with standing rules, session journals and operator approvals.")
    print("License: Apache-2.0")
    print("Project: https://github.com/gh-account77783/coding-agent-firewall-proxy")
    print("\nConfiguration directory: " + str(config_directory()))
    file_location("Settings file", config_directory() / "settings.json")
    result = 0
    try:
        saved = load_settings()
        args = launch_defaults(SimpleNamespace())
        config = {**extra_settings(args), **base_settings(args)}
        if not saved:
            print("Setup has not been saved. Current environment and built-in defaults apply.")
        print("Selected harnesses: " + (", ".join(saved.get("harnesses", [])) or "none saved"))
        print("Reviewer provider: " + config["supervisor_provider"])
        print("Reviewer model: " + config["supervisor_model"])
        # Use the existing URL validators before displaying a destination. They
        # reject embedded credentials, query strings and fragments.
        from .reviewers.factory import create_reviewer

        create_reviewer(None, config)
        from .reviewers.hosted import endpoint

        url = (
            config["supervisor_url"]
            if config["supervisor_provider"] == "ollama"
            else endpoint(
                config["supervisor_provider"], config["supervisor_url"], config.get("supervisor_region") or "us-east-1"
            )
        )
        print("Reviewer endpoint: " + url)
        if config["supervisor_provider"] == "bedrock":
            print("Reviewer region: " + (config.get("supervisor_region") or "us-east-1"))
        mode = config.get("supervisor_approval_mode") or "auto"
        from .contracts import pass_gate

        gate = pass_gate(config.get("supervisor_pass_gate"))
        print(
            "Reviewed actions: "
            + (
                "human confirmation"
                if mode == "ask"
                else f"automatic PASS only with usable raw PASS/BLOCK probabilities strictly above {gate:g} "
                "(the automatic approval gate); otherwise human confirmation"
            )
        )
        from .contracts import input_token_limit
        from .settings import context_limit_meaning

        print(
            "Reviewer context limit: "
            + context_limit_meaning(input_token_limit(config.get("supervisor_context_limit")))
        )
        file_location("Operator policy", getattr(args, "policy", None))
        file_location("Standing permissions", getattr(args, "rules", None))
        print("Standing rules: DENY > ASK > ALLOW; unmatched calls go to review.")
        print("ALLOW grants standing permission. DENY cannot be overridden through chat.")
        print("\nReviewer credentials")
        if config["supervisor_provider"] == "ollama":
            print("Local Ollama review uses no hosted reviewer API key.")
        elif config.get("supervisor_credential_ref"):
            print("Storage: OS credential store. settings.json holds a reference; the API key is stored by the OS.")
        elif config.get("supervisor_env_file"):
            file_location("Explicit operator credential file", config["supervisor_env_file"])
            print("That operator-managed file may contain plaintext credentials. Its contents are not displayed.")
        else:
            print(
                "Storage: environment variable "
                + (config.get("supervisor_key_env") or KEY_ENVIRONMENTS[config["supervisor_provider"]])
            )
            print("Setup saves the variable name; its value is supplied by your environment.")
        print("\nActive environment overrides")
        for field, variable in FIELDS.items():
            if variable in os.environ:
                print(f"  {variable} overrides saved {field}")
        print("Resolution: explicit launcher flags > saved conversation > process environment > saved defaults.")
        print("This summary describes fresh launches. Resumed conversations retain recorded settings.")
    except (FirewallError, OSError, ValueError):
        print("Configuration is invalid or unreadable. Check the settings file shown above and run doctor.")
        result = 1

    from .harnesses.claude_code.launcher import default_state_dir as claude_state
    from .harnesses.codex.launcher import default_state_dir as codex_state
    from .harnesses.opencode.launcher import default_state_dir as opencode_state

    print("\nSession locations")
    print("Claude Code default state root: " + str(claude_state()))
    print("Codex default state root: " + str(codex_state()))
    print("OpenCode default state root: " + str(opencode_state()))
    print("--state-dir selects another location.")
    print("\nCommands")
    print("  coding-agent-firewall setup       Full first-time configuration")
    print("  coding-agent-firewall configure   Revisit every setup choice")
    print("  coding-agent-firewall doctor      Check configuration and reviewer availability")
    print("  coding-agent-firewall claude      Launch protected Claude Code; resume opens saved sessions")
    print("  coding-agent-firewall codex       Launch protected Codex; resume opens saved sessions")
    print("  coding-agent-firewall opencode    Launch protected OpenCode")
    print("  coding-agent-firewall --help      All commands")
    print("Activity: coding-agent-firewall claude hooks status --watch")
    print("Activity: coding-agent-firewall codex hooks status --watch")
    print("Activity: coding-agent-firewall opencode status --watch")
    print("Guide: https://github.com/gh-account77783/coding-agent-firewall-proxy/blob/master/documentation/setup.md")
    print("Edit the selected policy/permissions files for live rule changes. Relaunch after reviewer/approval changes.")
    print("Codex callbacks can fail open on hook failures; native permissions and sandboxing still apply.")
    return result
