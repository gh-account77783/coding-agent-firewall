"""Command-line entry point for Coding Agent Firewall Proxy."""

from __future__ import annotations

import argparse
import ipaddress
import os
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
            "Run the Coding Agent Firewall Proxy in front of an OpenAI- or "
            "Anthropic-compatible model provider."
        ),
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
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    """Run the firewall proxy using Uvicorn."""
    load_project_env()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not _is_loopback_host(args.host) and not args.allow_remote:
        parser.error("a non-loopback --host requires the explicit --allow-remote acknowledgement")

    import uvicorn

    uvicorn.run(
        APP_IMPORT,
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level=args.log_level,
    )


if __name__ == "__main__":
    main()
