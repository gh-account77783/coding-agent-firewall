"""Launch the installed Claude Code with firewall hooks for this run only.

No Claude Code settings file, login or model traffic is changed: the hooks and
the reviewer MCP server are passed with --settings and --mcp-config, which apply
to this launch only.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid

import httpx

from .hooks import MINIMUM_VERSION, launch_arguments, launch_settings, mcp_config
from ..components.launching import (
    begin_launch,
    finish_launch,
    run_native,
    save_manifest,
    state_option,
    settings_for,
    state_root,
    write_private_json,
)
from ..components.messages import ended, kept_settings, show, started
from ..components.native_hooks import CLAUDE, SERVER_NAME
from ..components.records import remember_root
from ..components.session_summary import closing_lines
from ... import model_memory
from ...contracts import REVIEW_TIMEOUT_SECONDS, FirewallError, loads
from ...rules import Policy, read_small
from ...programs import find
from ...state import Store

# Flags that would drop or replace the firewall's launch settings, or open a
# conversation whose identity this launch cannot bind to its journal.
FORBIDDEN = {
    "--settings": "The firewall passes its own --settings; put your settings in Claude Code's settings files.",
    "--setting-sources": "Choosing setting sources can drop the firewall's hooks.",
    "--bare": "--bare skips hooks.",
    "--safe-mode": "--safe-mode disables hooks.",
    "--fork-session": "A forked conversation gets a new identity the firewall journal is not bound to. "
    "Resume the original conversation, or start a new one.",
    "--from-pr": "Resuming from a pull request can open a conversation that was not started with the firewall.",
}
RESUME_FLAGS = {"--resume", "-r"}
CONTINUE_FLAGS = {"--continue", "-c"}


def resume_request(native_args):
    """Take Claude Code's own resume flags out of the native arguments.

    Returns (mode, native_id, remaining) where mode is None, "resume" or
    "continue". The firewall resolves the conversation itself and passes the
    exact --resume ID, so Claude Code's picker cannot open an unguarded one.
    """
    mode, native_id, remaining = None, None, []
    index = 0
    while index < len(native_args):
        arg = native_args[index]
        if arg == "--":
            remaining += native_args[index:]
            break
        name, _, value = arg.partition("=")
        if name in RESUME_FLAGS | CONTINUE_FLAGS:
            if mode is not None:
                raise FirewallError("Pass one resume or continue flag.")
            mode = "resume" if name in RESUME_FLAGS else "continue"
            if mode == "resume":
                if value:
                    native_id = value
                elif index + 1 < len(native_args) and not native_args[index + 1].startswith("-"):
                    native_id = native_args[index + 1]
                    index += 1
            index += 1
            continue
        remaining.append(arg)
        index += 1
    return mode, native_id, remaining


def default_state_dir():
    return state_root() / "claude"


def command_for(path=None):
    resolved = str(Path(path).expanduser().resolve()) if path else find("claude")
    if not resolved or not Path(resolved).is_file():
        raise FirewallError("Claude Code was not found. Use --claude-path with your installed claude executable.")
    candidate = Path(resolved)
    if candidate.suffix.lower() in {".cmd", ".bat", ".ps1"}:
        script = candidate.parent / "node_modules" / "@anthropic-ai" / "claude-code" / "cli.js"
        runtime = find("node")
        if not script.is_file() or not runtime:
            raise FirewallError("Cannot resolve the npm Claude Code shim. Pass the native claude executable.")
        return [runtime, str(script)]
    return [resolved]


def installed_version(command, env):
    try:
        result = subprocess.run(
            command + ["--version"], env=env, capture_output=True, text=True, errors="replace", timeout=15
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise FirewallError("Installed Claude Code diagnostics could not run.") from exc
    match = re.match(r"\s*(\d+)\.(\d+)\.(\d+)", result.stdout)
    return tuple(int(part) for part in match.groups()) if result.returncode == 0 and match else None


def validate_args(args):
    for arg in args:
        if arg == "--":
            break
        name = arg.split("=", 1)[0]
        if name in FORBIDDEN:
            raise FirewallError(FORBIDDEN[name])


def resolve_resume(args, mode, native_id):
    """The saved guarded conversation to resume, or None for a new one."""
    if mode is None and args.command != "resume":
        return None
    from ..components.hook_sessions import described, list_sessions, select_session, with_work

    rows = list_sessions(Path(args.state_dir).expanduser().resolve(), harness=CLAUDE.provider)
    if mode == "continue":
        # Claude Code's --continue means the latest conversation in this folder.
        here = str(Path.cwd().resolve())
        rows = [row for row in rows if row["workspace"] == here]
        if not rows:
            raise FirewallError("No guarded Claude Code conversation exists for this folder. Start a new one.")
        row = with_work(rows)[0]
        newer = newer_unguarded(here, rows, row["worked"], os.environ)
        show(f"Continuing your last conversation with the firewall here: {described(row)}")
        if newer:
            show(
                f"A newer one in this folder, of {time.strftime('%Y-%m-%d %H:%M', time.localtime(newer))}, was held "
                "without the firewall, or with another --state-dir, so it is not the one that opens."
            )
        return row
    return select_session(rows, native_id or args.native_session)


def newer_unguarded(workspace, rows, worked, env):
    """When Claude Code last wrote a conversation of this folder that has no record here, if that was after ``worked``.
    Only names and times of its files are looked at, never what is in them."""
    root = Path(env.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    guarded, times = {row["native_session"] for row in rows}, []
    for path in (root / "projects" / re.sub(r"[^A-Za-z0-9]", "-", workspace)).glob("*.jsonl"):
        if re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", path.stem) and path.stem not in guarded:
            with contextlib.suppress(OSError):
                times.append(path.stat().st_mtime)
    return max((when for when in times if when > worked), default=None)


def reserved_server_owners(workspace, env):
    """Claude Code configuration files that define an MCP server with the firewall's name.

    The review hook calls its server by name, so another server under that name
    could answer reviews. Plugin servers are namespaced and cannot collide.
    """
    root = Path(env.get("CLAUDE_CONFIG_DIR") or Path.home())
    owners = []
    for path in (Path(workspace) / ".mcp.json", root / ".claude.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        scopes = [data.get("mcpServers")]
        projects = data.get("projects")
        if isinstance(projects, dict):
            scopes += [p.get("mcpServers") for k, p in projects.items() if isinstance(p, dict) and _same(k, workspace)]
        if any(isinstance(s, dict) and SERVER_NAME in s for s in scopes):
            owners.append(str(path))
    return owners


def managed_folder():
    """Where an organization puts Claude Code's managed settings on this computer."""
    if sys.platform == "win32":
        return Path(os.environ.get("ProgramFiles") or r"C:\Program Files") / "ClaudeCode"
    return Path("/Library/Application Support/ClaudeCode" if sys.platform == "darwin" else "/etc/claude-code")


def hooks_refused(workspace, env):
    """Why the firewall's hooks must not or cannot run here, or None. Its launch would switch hooks on again that the
    user switched off, the firewall's and all others; and under a managed policy they would silently not run.
    A policy that comes from a server cannot be seen from here."""

    def read(path):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    folder = managed_folder()
    for path in (folder / "managed-settings.json", *sorted((folder / "managed-settings.d").glob("*.json"))):
        data = read(path)
        if data.get("allowManagedHooksOnly") is True or data.get("disableAllHooks") is True:
            return (
                f"Your organization allows only its own hooks in Claude Code ({path}), so the firewall could not check "
                "anything. Ask your administrator."
            )
    project = Path(workspace) / ".claude"
    home = Path(env.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    # The first file that says anything about it decides, as in Claude Code.
    for path in (project / "settings.local.json", project / "settings.json", home / "settings.json"):
        choice = read(path).get("disableAllHooks")
        if choice is True:
            return (
                f"Hooks are switched off for Claude Code in {path} (disableAllHooks). The firewall needs hooks, and "
                "switching them on would start your other hooks too. Remove that setting to use the firewall."
            )
        if choice is not None:
            break
    return None


def _same(a, b):
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def launch(command, args, native_args, env, row=None):
    validate_args(native_args)
    from ..components.locking import run_lock

    if row is None:
        name = "claude_" + uuid.uuid4().hex
        directory = Path(args.state_dir).expanduser().resolve() / name
        workspace = str(Path.cwd().resolve())
        manifest = {"workspace": workspace, "native_session": None, "session": name, "integration": "hooks"}
        directory.mkdir(parents=True)
    else:
        name, directory, workspace = row["session"], Path(row["config"]).parent, row["workspace"]
        manifest = loads(read_small(directory / "launch.json", label="Launch manifest"))
        if manifest.get("workspace") != workspace or manifest.get("session") != name:
            raise FirewallError("Saved conversation manifest is inconsistent; start a new conversation.")
        # The exact bound conversation, in its original folder.
        native_args = ["--resume", row["native_session"]] + native_args
    begin_launch(directory)
    with run_lock(directory):
        return run(command, args, native_args, env, name, directory, workspace, manifest)


def run(command, args, native_args, env, name, directory, workspace, manifest):
    owners = reserved_server_owners(workspace, env)
    if owners:
        raise FirewallError(
            f"An MCP server named {SERVER_NAME!r} is defined in " + ", ".join(owners) + ". "
            "That name is reserved for the firewall's review server; remove or rename that entry."
        )
    if refused := hooks_refused(workspace, env):
        raise FirewallError(refused)
    settings = settings_for(args, manifest, env)
    Policy.load(
        Path(settings["FIREWALL_RULES"]) if settings["FIREWALL_RULES"] else None,
        Path(settings["FIREWALL_POLICY"]) if settings["FIREWALL_POLICY"] else None,
    )
    from ...reviewers.factory import create_reviewer, extra_settings

    reviewer_settings = extra_settings(args, manifest.get("reviewer", {}), env)
    manifest.update(approval_transport="mcp_elicitation", settings=settings, reviewer=reviewer_settings)
    config = {
        "version": 1,
        "harness": CLAUDE.name,
        "launch": uuid.uuid4().hex,  # What the user allows for a session ends with it.
        "directory": str(directory),
        "session": name,
        "workspace": workspace,
        "rules": settings["FIREWALL_RULES"],
        "policy": settings["FIREWALL_POLICY"],
        "supervisor_url": settings["SUPERVISOR_URL"],
        "supervisor_model": settings["SUPERVISOR_MODEL"],
        "review_timeout": REVIEW_TIMEOUT_SECONDS,
        "approval_timeout": None,
        **reviewer_settings,
    }
    create_reviewer(None, config)  # Static configuration validation only.
    config_path = write_private_json(directory / "hook-config.json", config)
    settings_path = write_private_json(directory / "claude-settings.json", launch_settings(config_path))
    mcp_path = write_private_json(directory / "claude-mcp.json", mcp_config(config_path))
    store = Store(directory / "sessions.sqlite3")
    try:
        if store.selected != name:
            store.select(name, create=True)
    finally:
        store.close()
    save_manifest(directory, manifest)
    option = state_option(directory.parent, "claude")
    remember_root(directory.parent, "claude")
    started(config, CLAUDE.status_hint + option, *kept_settings(args))
    began = time.time()
    try:
        with model_memory.holding(config):
            argv = command + launch_arguments(settings_path, mcp_path) + native_args
            return run_native(argv, env=env, directory=directory, cwd=workspace)
    finally:
        _, journals, directory, manifest = finish_launch(directory, name, manifest)
        native = manifest.get("native_session")
        said = closing_lines(journals, began)
        ended(directory, native and f"coding-agent-firewall claude resume {native}{option}", *said)


def main(argv):
    if argv and argv[0] == "hooks":
        from .hooks import main as hooks_main

        return hooks_main(argv[1:])
    parser = argparse.ArgumentParser(
        prog="coding-agent-firewall claude",
        description="Launch installed Claude Code with firewall hooks. Pass Claude Code's own arguments after --.",
    )
    parser.add_argument(
        "--firewall", choices=("on", "off"), default="on", help="off starts the agent without the firewall"
    )
    parser.add_argument("--claude-path", help="installed claude executable")
    parser.add_argument(
        "--check", action="store_true", help="check the agent, your rules and the model; starts nothing"
    )
    parser.add_argument("--state-dir", default=str(default_state_dir()), help="folder for the session records")
    parser.add_argument("--rules", help="rules file for this session")
    parser.add_argument("--policy", help="policy file for this session")
    parser.add_argument("--supervisor-url", help="address of the checking model")
    parser.add_argument("--supervisor-model", help="model that checks the actions, for this session")
    from ...reviewers.factory import add_arguments

    add_arguments(parser)
    parser.add_argument(
        "command", nargs="?", choices=("resume",), help="resume a guarded conversation; omit its ID for a picker"
    )
    parser.add_argument("native_session", nargs="?", help="Claude Code conversation ID to resume")
    actual = list(argv)
    split = actual.index("--") if "--" in actual else len(actual)
    args = parser.parse_intermixed_args(actual[:split])
    native_args = actual[split + 1 :]
    if args.native_session and args.command != "resume":
        parser.error("A conversation ID requires the resume command.")
    if args.check and (args.command or native_args):
        parser.error("Use --check on its own.")
    try:
        env = dict(os.environ)
        if args.claude_path is None:
            from ...settings import load_settings

            args.claude_path = load_settings().get("claude_path") or None
        command = command_for(args.claude_path)
        if args.firewall == "off":
            if args.command == "resume":
                native_args = ["--resume"] + ([args.native_session] if args.native_session else []) + native_args
            print("Firewall OFF: launching Claude Code with your arguments and environment.", file=sys.stderr)
            return subprocess.call(command + native_args, env=env)
        mode, native_id, native_args = resume_request(native_args)
        if mode is not None and args.command == "resume":
            raise FirewallError("Use either the resume command or Claude Code's --resume/--continue, not both.")
        validate_args(native_args)
        version = installed_version(command, env)
        if version is None or version < MINIMUM_VERSION:
            required = ".".join(map(str, MINIMUM_VERSION))
            raise FirewallError(
                f"Claude Code {required} or newer is required (hooks that block the tool when the firewall fails). "
                "Update Claude Code with: claude update"
            )
        print(f"Claude Code: {command[-1]} ({'.'.join(map(str, version))})", file=sys.stderr)
        if args.check:
            from ..components.launching import check_configuration

            owners = reserved_server_owners(str(Path.cwd().resolve()), env)
            if owners:
                raise FirewallError(
                    f"An MCP server named {SERVER_NAME!r} is defined in " + ", ".join(owners) + "; remove or rename it."
                )
            if refused := hooks_refused(str(Path.cwd().resolve()), env):
                raise FirewallError(refused)
            for line in check_configuration(args, env):
                print(line)
            return 0
        row = resolve_resume(args, mode, native_id)
        if row is None and (mode is not None or args.command == "resume"):
            return 0  # Picker cancelled.
        return launch(command, args, native_args, env, row)
    except KeyboardInterrupt:
        return 130
    except (FirewallError, OSError, ValueError, httpx.HTTPError) as exc:
        # Deliberately omit lower-level exception strings that can contain secrets.
        message = str(exc) if isinstance(exc, FirewallError) else type(exc).__name__ + ": launch failed."
        print("Firewall: " + message, file=sys.stderr)
        return 1
