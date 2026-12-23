"""Command-line entry point for Coding Agent Firewall."""

from __future__ import annotations

import sys
from collections.abc import Sequence

USAGE = """usage: coding-agent-firewall [COMMAND] [options]

Checks what your AI coding agent does before it does it.

Start here:
  coding-agent-firewall            Set up the first time; then choose what to start

Start an agent with the firewall, from your project folder:
  claude                           Claude Code
  codex                            Codex
  opencode                         OpenCode
  claude resume [ID]               Continue an earlier session (also: codex; opencode needs the ID)

Watch decisions live, from a second terminal:
  claude hooks status --watch      also: codex hooks status --watch
  opencode status --watch
  pending                          Show everything an open question is about

Settings:
  setup                            Answer the five setup questions
  configure                        See your choices and change any of them
  doctor                           Check that everything works
  info                             Show where settings, rules and sessions are stored
  reviewer check                   Show what the chosen model can do
  --version                        Show the installed version

Run 'coding-agent-firewall COMMAND --help' for the options of a command.
"""
AGENT_COMMANDS = ("claude", "codex", "opencode")


def starts_agent(rest):
    """Whether these arguments start a new session with the saved settings, so setup has to come first."""
    own = rest[: rest.index("--")] if "--" in rest else rest
    other = ("hooks", "status", "setup", "resume", "--help", "-h", "--check", "--firewall", "--rules", "--policy")
    return not any(value.split("=", 1)[0] in other or value.startswith("--supervisor-") for value in own)


def main(argv: Sequence[str] | None = None) -> None:
    actual = list(argv) if argv is not None else sys.argv[1:]
    command, rest = (actual[0], actual[1:]) if actual else (None, [])
    if command in ("--version", "-V", "version"):
        from . import __version__

        print(f"coding-agent-firewall {__version__}")
        raise SystemExit(0)
    if command is None:
        from .onboarding import home, interactive

        if interactive():
            command = home()
            if command == ":quit":
                raise SystemExit(0)
    # Native launchers and setup are dispatched BEFORE any dotenv loading, so a
    # file in an untrusted coding workspace cannot select operator configuration.
    if command == "info":
        from .info import main as info_main

        raise SystemExit(info_main(rest))
    if command in ("setup", "configure"):
        from .onboarding import main as onboarding_main

        raise SystemExit(onboarding_main([command, *rest]))
    if command == "pending":
        from .harnesses.components.records import pending_main

        raise SystemExit(pending_main(rest))
    if command == "doctor":
        from .doctor import main as doctor_main

        raise SystemExit(doctor_main(rest))
    if command in AGENT_COMMANDS and starts_agent(rest):
        from .onboarding import ready_to_launch

        if not ready_to_launch():
            raise SystemExit(1)
    if command == "claude":
        from .harnesses.claude_code.launcher import main as claude_main

        raise SystemExit(claude_main(rest))
    if command == "codex":
        from .harnesses.codex.launcher import main as codex_main

        raise SystemExit(codex_main(rest))
    if command == "opencode":
        from .harnesses.opencode.launcher import main as opencode_main

        raise SystemExit(opencode_main(rest))
    if command == "reviewer":
        from .config import load_project_env
        from .reviewers.cli import main as reviewer_main

        load_project_env()
        raise SystemExit(reviewer_main(rest))
    if command in (None, "-h", "--help", "help"):
        print(USAGE, end="")
        raise SystemExit(0)
    print(USAGE, end="", file=sys.stderr)
    print(f"\ncoding-agent-firewall: unknown command {command!r}", file=sys.stderr)
    raise SystemExit(2)


if __name__ == "__main__":
    main()
