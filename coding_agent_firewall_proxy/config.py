"""Configuration loading shared by the CLI and application."""

from __future__ import annotations

from pathlib import Path

from dotenv import load_dotenv


REPO_ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = REPO_ROOT / ".env"


def load_project_env(path: Path = ENV_PATH) -> bool:
    """Load project defaults without replacing real environment variables."""
    return load_dotenv(dotenv_path=path, override=False)

