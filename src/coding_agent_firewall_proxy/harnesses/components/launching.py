"""Launcher helpers shared by native-hook harnesses (Codex, Claude Code)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import httpx

from ...contracts import FirewallError


def state_root():
    if sys.platform == "win32":
        return Path(os.getenv("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "CodingAgentFirewall"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "CodingAgentFirewall"
    return Path(os.getenv("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "coding-agent-firewall"


def save_manifest(directory, value):
    temporary = directory / "launch.json.tmp"
    with temporary.open("w", encoding="utf-8") as handle:
        if os.name != "nt":
            os.chmod(temporary, 0o600)
        json.dump(value, handle, ensure_ascii=True, indent=2)
    temporary.replace(directory / "launch.json")


def write_private_json(path, value):
    """Atomic owner-only write used for generated hook/launch configuration."""
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2), encoding="utf-8")
    if sys.platform != "win32":
        temporary.chmod(0o600)
    temporary.replace(path)
    return path


def stop_owned(process):
    if process is not None and process.poll() is None:
        if os.name == "nt":
            # npm's Node entry point owns the native exe child. Terminate only
            # this recorded process tree, never every process with that name.
            subprocess.run(
                ["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
                timeout=10,
            )
        else:
            process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def settings_for(args, manifest, env):
    """Resume keeps operator restrictions even when flags are omitted."""
    settings = dict(manifest.get("settings", {}))
    from ...settings import launch_defaults

    previous_defaults = {
        **manifest.get("reviewer", {}),
        **{
            "supervisor_" + key.removeprefix("SUPERVISOR_").lower(): value
            for key, value in settings.items()
            if key.startswith("SUPERVISOR_")
        },
        "rules": settings.get("FIREWALL_RULES"),
        "policy": settings.get("FIREWALL_POLICY"),
    }
    previous_defaults = {key: value for key, value in previous_defaults.items() if value is not None}
    launch_defaults(args, previous_defaults, env=env)
    for value, variable in (
        (args.rules, "FIREWALL_RULES"),
        (args.policy, "FIREWALL_POLICY"),
        (args.supervisor_url, "SUPERVISOR_URL"),
        (args.supervisor_model, "SUPERVISOR_MODEL"),
    ):
        value = value if value is not None else settings.get(variable, env.get(variable, ""))
        if value and variable.startswith("FIREWALL_"):
            value = str(Path(value).expanduser().resolve())
        if value and variable == "SUPERVISOR_URL":
            url = httpx.URL(value)
            if url.userinfo or url.query or url.fragment:
                raise FirewallError("Supervisor URL must not contain credentials, query parameters or a fragment.")
        settings[variable] = value or ""
    from ...reviewers.factory import base_settings

    previous = {
        **manifest.get("reviewer", {}),
        "supervisor_url": manifest.get("settings", {}).get("SUPERVISOR_URL"),
        "supervisor_model": manifest.get("settings", {}).get("SUPERVISOR_MODEL"),
    }
    selected = base_settings(args, previous, env)
    settings.update(SUPERVISOR_URL=selected["supervisor_url"], SUPERVISOR_MODEL=selected["supervisor_model"])
    return settings
