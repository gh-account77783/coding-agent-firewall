"""Claude Code native hooks: launch-only settings and the operator CLI.

Every tool call reaches the firewall through a PreToolUse ``mcp_tool`` hook with
``onFailure: "block"``: if the firewall crashes, times out or answers badly,
Claude Code blocks the tool instead of running it. Subagent tool calls reach the
same hook. Human decisions use a one-step MCP form (Accept / Decline).
"""

from __future__ import annotations

from pathlib import Path
import sys

from ..components import hook_cli
from ..components.native_hooks import CLAUDE, HOOK_TIMEOUT, REVIEW_TOOL, REVIEW_TOOL_ID, SERVER_NAME

# Claude Code documents onFailure for mcp_tool hooks from this version.
MINIMUM_VERSION = (2, 1, 328)
EVENTS = CLAUDE.events
# Claude Code renders a field the event lacks as "" (main-agent calls have no agent_id/agent_type).
HOOK_FIELDS = ("session_id", "cwd", "tool_name", "tool_use_id", "tool_input", "agent_id", "agent_type")


def _callback(config_path, event, *, block):
    hook = {
        "type": "command",
        # Exec form: no shell parses these arguments.
        "command": sys.executable,
        "args": [
            "-m",
            "coding_agent_firewall_proxy.harnesses.claude_code.hooks",
            "callback",
            "--config",
            str(Path(config_path).resolve()),
            "--event",
            event,
        ],
        "timeout": 240,
        "statusMessage": "Firewall: recording",
    }
    if block:
        hook["onFailure"] = "block"
    return hook


def launch_settings(config_path):
    """Settings passed with --settings for this launch only (above user/project)."""
    review = {
        "type": "mcp_tool",
        "server": SERVER_NAME,
        "tool": REVIEW_TOOL,
        "input": {
            "event": {
                "hook_event_name": "PreToolUse",
                "turn_id": "${prompt_id}",
                **{key: "${" + key + "}" for key in HOOK_FIELDS},
            }
        },
        "timeout": HOOK_TIMEOUT,
        "onFailure": "block",
        "statusMessage": "Firewall: reviewing; answer the approval form if asked",
    }
    return {
        # A project or local settings file cannot switch the firewall off:
        # --settings sits above them, and this value wins.
        "disableAllHooks": False,
        "hooks": {
            "SessionStart": [{"hooks": [_callback(config_path, "SessionStart", block=False)]}],
            # A failed recording blocks the prompt; otherwise later tools would
            # be refused anyway for lack of a recorded instruction.
            "UserPromptSubmit": [{"hooks": [_callback(config_path, "UserPromptSubmit", block=True)]}],
            "PreToolUse": [{"matcher": "*", "hooks": [review]}],
            "PermissionRequest": [
                {"matcher": "*", "hooks": [_callback(config_path, "PermissionRequest", block=False)]}
            ],
            "PostToolUse": [{"matcher": "*", "hooks": [_callback(config_path, "PostToolUse", block=False)]}],
            # A subagent whose start was not recorded may not act, so a failure here fails closed later.
            "SubagentStart": [{"hooks": [_callback(config_path, "SubagentStart", block=False)]}],
            "SubagentStop": [{"hooks": [_callback(config_path, "SubagentStop", block=False)]}],
        },
    }


def mcp_config(config_path):
    return {
        "mcpServers": {
            SERVER_NAME: {
                "command": sys.executable,
                "args": [
                    "-m",
                    "coding_agent_firewall_proxy.harnesses.components.mcp_approval",
                    "--config",
                    str(Path(config_path).resolve()),
                ],
            }
        }
    }


def launch_arguments(settings_path, mcp_path):
    # The model never sees the reviewer tool; the hook still calls it, and the
    # adapter denies any model attempt that gets through anyway.
    return ["--settings", str(settings_path), "--mcp-config", str(mcp_path), "--disallowedTools", REVIEW_TOOL_ID]


def main(argv=None):
    from .launcher import default_state_dir

    return hook_cli.main(
        argv,
        prog="coding-agent-firewall claude hooks",
        client="Claude Code",
        events=EVENTS,
        default_root=default_state_dir(),
        harness=CLAUDE.provider,
    )


if __name__ == "__main__":
    raise SystemExit(main())
