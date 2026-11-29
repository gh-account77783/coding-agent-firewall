"""Command-line entry point for Coding Agent Firewall Proxy."""

from __future__ import annotations

import argparse
import ipaddress
import os
import sys
from pathlib import Path
from collections.abc import Sequence

from coding_agent_firewall_proxy.config import load_project_env


APP_IMPORT = "coding_agent_firewall_proxy.middleware:app"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = "8080"


def _port(value: str) -> int:
    """Parse and validate a TCP port for argparse."""
    try:
        port = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("port must be an integer") from exc
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("port must be between 1 and 65535")
    return port


def _is_loopback_host(value: str) -> bool:
    """Return whether a CLI bind target is explicitly loopback-only."""
    if value.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(value).is_loopback
    except ValueError:
        return False


def build_parser() -> argparse.ArgumentParser:
    """Build the public CLI parser."""
    parser = argparse.ArgumentParser(
        prog="coding-agent-firewall",
        description=(
            "Run the Coding Agent Firewall Proxy in front of an OpenAI- or Anthropic-compatible model provider."
        ),
        epilog="Setup paths and usage: info. Guided configuration: setup or configure. Diagnostics: doctor. Native clients: claude --help, codex --help or opencode --help. Reviewer metadata: reviewer check.",
    )
    parser.add_argument(
        "--host",
        default=os.getenv("MIDDLEWARE_HOST", DEFAULT_HOST),
        help=(
            "interface to bind (default: %(default)s); use a non-loopback "
            "address only when the surrounding network is trusted"
        ),
    )
    parser.add_argument(
        "--port",
        type=_port,
        default=os.getenv("MIDDLEWARE_PORT", DEFAULT_PORT),
        help="port to bind (default: %(default)s)",
    )
    parser.add_argument(
        "--reload",
        action="store_true",
        help="reload when source files change; intended for development only",
    )
    parser.add_argument(
        "--allow-remote",
        action="store_true",
        help=(
            "allow a non-loopback bind address despite the absence of proxy "
            "authentication; unsafe unless protected by an external network boundary"
        ),
    )
    parser.add_argument(
        "--log-level",
        choices=("critical", "error", "warning", "info", "debug", "trace"),
        default="info",
        help="Uvicorn log level (default: %(default)s)",
    )
    parser.add_argument("--state-dir", help="private directory for session SQLite state")
    parser.add_argument("--rules", help="operator permissions JSON file (live-reloaded)")
    parser.add_argument("--policy", help="operator policy Markdown file (live-reloaded)")
    parser.add_argument(
        "--supervisor-model",
        help="local or hosted reviewer model; automatic review requires usable PASS/BLOCK probabilities",
    )
    parser.add_argument(
        "--supervisor-url", help="reviewer base URL (or SUPERVISOR_URL); hosted providers require explicit selection"
    )
    parser.add_argument("--supervisor-calibration", help="opt-in validated experimental temperature-calibration JSON")
    from .reviewers.factory import add_arguments

    add_arguments(parser)
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    """Run the firewall proxy using Uvicorn."""
    actual = list(argv) if argv is not None else sys.argv[1:]
    if actual and actual[0] == "info":
        from .info import main as info_main

        raise SystemExit(info_main(actual[1:]))
    if actual and actual[0] in ("setup", "configure", "doctor"):
        from .onboarding import main as onboarding_main

        raise SystemExit(onboarding_main(actual))
    if actual and actual[0] == "opencode":
        from .harnesses.opencode.launcher import main as opencode_main

        raise SystemExit(opencode_main(actual[1:]))
    if actual and actual[0] == "codex":
        # Dispatch BEFORE dotenv loading: workspace files cannot select the
        # operator hook configuration. Codex keeps its own subscription transport.
        from .harnesses.codex.launcher import main as codex_main

        raise SystemExit(codex_main(actual[1:]))
    if actual and actual[0] == "claude":
        # Same rule as codex: dispatch before dotenv so workspace files cannot
        # select the operator hook configuration.
        from .harnesses.claude_code.launcher import main as claude_main

        raise SystemExit(claude_main(actual[1:]))
    load_project_env()
    if actual and actual[0] == "reviewer":
        from .reviewers.cli import main as reviewer_main

        raise SystemExit(reviewer_main(actual[1:]))
    if actual and actual[0] == "session":
        session_command(actual[1:])
        return
    parser = build_parser()
    args = parser.parse_args(actual)
    from .settings import launch_defaults

    launch_defaults(args)
    if not _is_loopback_host(args.host) and not args.allow_remote:
        parser.error("a non-loopback --host requires the explicit --allow-remote acknowledgement")
    for value, variable in (
        (args.state_dir, "FIREWALL_STATE_DIR"),
        (args.rules, "FIREWALL_RULES"),
        (args.policy, "FIREWALL_POLICY"),
        (args.supervisor_model, "SUPERVISOR_MODEL"),
        (args.supervisor_url, "SUPERVISOR_URL"),
        (args.supervisor_calibration, "SUPERVISOR_CALIBRATION"),
    ):
        if value is not None:
            os.environ[variable] = (
                str(Path(value).resolve())
                if value and variable not in ("SUPERVISOR_MODEL", "SUPERVISOR_URL")
                else value
            )

    from .reviewers.factory import EXTRA_FIELDS

    for field in EXTRA_FIELDS:
        value = getattr(args, "supervisor_" + field)
        if value is not None:
            os.environ["SUPERVISOR_" + field.upper()] = (
                str(Path(value).expanduser().resolve()) if value and field == "env_file" else value
            )
    if os.getenv("SUPERVISOR_PROVIDER", "ollama") != "ollama":
        print(
            "Hosted reviewer selected: operator policy, session history and exact tool arguments leave this PC. Automatic review requires usable PASS/BLOCK probabilities and operator auto mode.",
            file=sys.stderr,
        )

    from .harnesses.components.messages import SUBAGENT_NOTICE

    print(SUBAGENT_NOTICE, file=sys.stderr)

    import uvicorn

    uvicorn.run(
        APP_IMPORT,
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level=args.log_level,
    )


def session_command(argv: Sequence[str]) -> None:
    """Local-only operator control; session names are never selected by an LLM."""
    from .contracts import FirewallError
    from .state import Store, state_path

    parser = argparse.ArgumentParser(prog="coding-agent-firewall session")
    parser.add_argument("command", choices=("list", "new", "use"))
    parser.add_argument("name", nargs="?")
    parser.add_argument("--state-dir")
    args = parser.parse_args(argv)
    if args.command != "list" and args.name is None:
        parser.error("new/use requires a session name")
    if args.state_dir:
        os.environ["FIREWALL_STATE_DIR"] = str(Path(args.state_dir).resolve())
    try:
        store = Store(state_path())
        try:
            if args.command == "list":
                selected = store.selected
                for row in store.db.execute("SELECT id FROM sessions ORDER BY created"):
                    print(("* " if row[0] == selected else "  ") + row[0])
            else:
                store.select(args.name, create=args.command == "new")
                print("Selected firewall session: " + store.selected)
        finally:
            store.close()
    except (FirewallError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
