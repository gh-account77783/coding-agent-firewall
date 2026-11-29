"""Command-line entry point for Coding Agent Firewall."""

from __future__ import annotations

import sys
from collections.abc import Sequence

USAGE = """usage: coding-agent-firewall COMMAND [options]

Review AI coding-agent tool calls with your rules, a reviewer model and your approval.

Commands:
  setup        Full first-time configuration
  configure    Revisit every setup choice
  doctor       Check configuration and reviewer availability
  info         Show settings, file locations and commands
  claude       Launch Claude Code with the firewall in its native hooks
  codex        Launch Codex with the firewall in its native hooks
  opencode     Launch OpenCode with the firewall plugin
  reviewer     Check a reviewer model (reviewer check --help)

Run 'coding-agent-firewall COMMAND --help' for a command's options.
"""


def main(argv: Sequence[str] | None = None) -> None:
    actual = list(argv) if argv is not None else sys.argv[1:]
    command, rest = (actual[0], actual[1:]) if actual else (None, [])
    # Native launchers and setup are dispatched BEFORE any dotenv loading, so a
    # file in an untrusted coding workspace cannot select operator configuration.
    if command == "info":
        from .info import main as info_main

        raise SystemExit(info_main(rest))
    if command in ("setup", "configure", "doctor"):
        from .onboarding import main as onboarding_main

        raise SystemExit(onboarding_main(actual))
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
