"""Native lifecycle callbacks and read-only activity; hook failures can fail open."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import sys

import httpx as httpx  # noqa: F401 - tests patch hooks.httpx.AsyncClient

from .hook_adapter import EVENTS, HOOK_TIMEOUT
from ..components import hook_cli
from ..components.hook_cli import (  # noqa: F401 - compatibility exports
    pending as pending,
    status_snapshot as status_snapshot,
)
from ..components.native_hooks import HOOK_CONFIG_ENV
from ..components.native_hooks import (  # noqa: F401 - compatibility exports
    callback as callback,
    load_config as load_config,
    run_callback as run_callback,
)
from ...contracts import FirewallError


def toml(value):
    """Small encoder for generated hook overrides; no parsing of owner config."""
    if isinstance(value, dict):
        return "{" + ",".join(json.dumps(k) + "=" + toml(v) for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ",".join(toml(v) for v in value) + "]"
    return json.dumps(value)


def hook_environment(config_path, env):
    """The launch environment; Codex passes it to its command hooks, which read their config path from it."""
    return {**env, HOOK_CONFIG_ENV: str(Path(config_path).resolve())}


def hook_overrides(config_path, key_variable=None):
    """Codex ``-c`` values for one launch. ``key_variable`` names the variable that holds an online service's key."""
    hooks = {}
    for event in EVENTS:
        if event == "PreToolUse":
            hooks[event] = [
                {
                    "hooks": [
                        {
                            "type": "mcp_tool",
                            "server": "coding_agent_firewall",
                            "tool": "review",
                            "input": {
                                "event": {
                                    "hook_event_name": event,
                                    **{
                                        key: "${" + key + "}"
                                        for key in (
                                            "session_id",
                                            "turn_id",
                                            "cwd",
                                            "tool_name",
                                            "tool_use_id",
                                            "tool_input",
                                        )
                                    },
                                }
                            },
                            "timeout": HOOK_TIMEOUT,
                            "statusMessage": "Firewall: reviewing; answer the native approval form if asked",
                        }
                    ]
                }
            ]
            continue
        parts = [
            sys.executable,
            "-m",
            "coding_agent_firewall_proxy.harnesses.codex.hooks",
            "callback",
            # No --config: Codex trusts a hook by a hash of its definition, so a per-session
            # path here would make every launch ask for trust again. See hook_environment.
            "--event",
            event,
        ]
        if os.name == "nt":
            # cmd expands percent/exclamation even inside quotes. Do not pretend
            # list2cmdline is arbitrary shell escaping for a hook command string.
            if any(any(c in part for c in '%!"^&|<>\r\n') for part in parts):
                raise FirewallError("Hook command paths contain unsupported Windows shell characters.")
            # Native Windows callbacks use PowerShell. Quote arguments with its
            # literal-string syntax; invoke the absolute interpreter using &.
            command = "& " + " ".join("'" + part.replace("'", "''") + "'" for part in parts)
        else:
            command = shlex.join(parts)
        groups = [
            {
                "hooks": [
                    {
                        "type": "command",
                        "command": command,
                        "timeout": 3 if event == "Interrupt" else 240,
                        "statusMessage": "Firewall: recording native lifecycle",
                    }
                ]
            }
        ]
        hooks[event] = groups
    # Use the complete source shape exercised by the native pilot.
    server = {
        "command": sys.executable,
        "args": [
            "-m",
            "coding_agent_firewall_proxy.harnesses.codex.mcp_approval",
            "--config",
            str(Path(config_path).resolve()),
        ],
        "required": True,
        "startup_timeout_sec": 20,
        "tool_timeout_sec": HOOK_TIMEOUT,
        # Codex starts MCP servers with a short list of variables; others must be named to be passed on.
        **({"env_vars": [key_variable]} if key_variable else {}),
    }
    # Only invocation overrides: native settings files/login/sandbox are not
    # edited. The user's approvals_reviewer is respected: auto-review does not
    # take over our form (non-empty schema, no approval metadata; see
    # mcp_approval.CONFIRMATION_SCHEMA), so firewall confirmations stay human.
    values = [
        "features.hooks=true",
        "hooks=" + toml(hooks),
        "mcp_servers.coding_agent_firewall=" + toml(server),
    ]
    return [part for value in values for part in ("-c", value)]


def main(argv=None):
    from .launcher import default_state_dir

    return hook_cli.main(
        argv,
        prog="coding-agent-firewall codex hooks",
        client="Codex",
        events=EVENTS,
        default_root=default_state_dir(),
        harness="codex-hooks",
    )


if __name__ == "__main__":
    raise SystemExit(main())
