"""Configuration loading shared by the CLI and application."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv


DEFAULT_ENV_FILENAME = ".env"


def load_project_env(path: Path | None = None) -> bool:
    """Load local defaults without replacing real environment variables.

    Installed packages look in the caller's working directory rather than inside
    ``site-packages``. An explicit path can be supplied by the caller or through
    ``CODING_AGENT_FIREWALL_ENV_FILE``.
    """
    # The Codex launcher must never load routing/configuration from an untrusted
    # coding workspace. Its child receives explicit operator environment only.
    if os.getenv("CODING_AGENT_FIREWALL_NO_ENV") == "1":
        return False
    configured_path = os.getenv("CODING_AGENT_FIREWALL_ENV_FILE")
    env_path = path or (
        Path(configured_path)
        if configured_path
        else Path.cwd() / DEFAULT_ENV_FILENAME
    )
    return load_dotenv(dotenv_path=env_path, override=False)


def positive_float_from_env(name: str, default: float) -> float:
    """Read a finite positive floating-point setting or raise a clear error."""
    raw_value = os.getenv(name, str(default))
    try:
        value = float(raw_value)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number") from exc
    if value <= 0 or value == float("inf") or value != value:
        raise ValueError(f"{name} must be a finite number greater than zero")
    return value


def comma_separated_env(name: str) -> list[str]:
    """Return non-empty comma-separated environment values."""
    return [item.strip() for item in os.getenv(name, "").split(",") if item.strip()]
