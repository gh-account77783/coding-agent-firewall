"""Native Codex hook launcher; the subscription gateway is retired."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid

import httpx

from ...contracts import FirewallError
from ...programs import find
from ..components.launching import (  # noqa: F401 - compatibility exports
    save_manifest as save_manifest,
    settings_for as settings_for,
    state_root,
    stop_owned as stop_owned,
)

SUPPORTED_VERSIONS = frozenset({"codex-cli 0.166.0", "codex-cli 0.167.0"})
# Reference evidence only. Installed interfaces, not this set, decide readiness.


def default_state_dir():
    return state_root() / "codex"


def command_for(path=None):
    """Resolve exe/shebang or the official npm shim without shell interpolation."""
    resolved = str(Path(path).expanduser().resolve()) if path else find("codex")
    if not resolved or not Path(resolved).is_file():
        raise FirewallError("Codex CLI was not found. Use --codex-path with your installed CLI path.")
    candidate = Path(resolved)
    if candidate.suffix.lower() in {".cmd", ".bat", ".ps1"}:
        script = candidate.parent / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
        node = candidate.parent / "node.exe"
        runtime = str(node) if node.is_file() else find("node")
        if not script.is_file() or not runtime:
            raise FirewallError(
                "Cannot resolve the official npm Codex shim. Supply a native Codex executable or install Node on PATH."
            )
        return [runtime, str(script)]
    if candidate.suffix.lower() == ".js":
        runtime = find("node")
        if not runtime:
            raise FirewallError("The Codex JavaScript entry point requires Node on PATH.")
        return [runtime, resolved]
    return [resolved]


def native_info(command, env):
    def call(*args):
        try:
            return subprocess.run(
                command + list(args), env=env, capture_output=True, text=True, errors="replace", timeout=15
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise FirewallError("Installed Codex CLI diagnostics could not run.") from exc

    version, help_result, auth, features = (
        call("--version"),
        call("--help"),
        call("login", "status"),
        call("features", "list"),
    )
    # Only categorical status is emitted; never dump native auth/config reports.
    auth_text = auth.stdout + auth.stderr
    login = (
        "chatgpt"
        if auth.returncode == 0 and "chatgpt" in auth_text.lower()
        else "other"
        if auth.returncode == 0
        else "missing"
    )
    hooks = features.returncode == 0 and bool(
        re.search(r"^hooks\s+(?!removed\b).+\s+(?:true|false)\s*$", features.stdout, re.M)
    )
    return {
        "version": version.stdout.strip(),
        "no_daemon": "--no-daemon" in help_result.stdout,
        "hooks": hooks,
        "login": login,
    }


def compatible(info):
    return info.get("no_daemon") is True and info.get("hooks") is True


def validate_args(args):
    """Reject alternative execution/routing surfaces, preserving ordinary args."""
    forbidden = {
        "--remote",
        "--remote-auth-token-env",
        "--oss",
        "--local-provider",
        "--search",
        "--image",
        "-i",
        "--worktree",
    }
    commands = {
        "agents",
        "app-server",
        "remote-control",
        "cloud",
        "exec-server",
        "fork",
        "queue",
        "login",
        "logout",
        "review",
        "mcp",
        "plugin",
        "app",
        "completion",
        "update",
        "doctor",
        "sandbox",
        "debug",
        "apply",
        "archive",
        "delete",
        "migrate-rollouts",
        "migrate-nfs-db",
        "unarchive",
        "features",
        "help",
    }
    valued = {
        "-c",
        "--config",
        "-C",
        "--cd",
        "-m",
        "--model",
        "-p",
        "--profile",
        "-s",
        "--sandbox",
        "-a",
        "--ask-for-approval",
        "--add-dir",
        "-o",
        "--output-last-message",
        "--output-schema",
    }
    command_seen = False
    value_index = -1
    for index, arg in enumerate(args):
        if index == value_index:
            continue
        if arg == "--":
            break  # Remaining tokens are prompt text, not CLI flags.
        name = arg.split("=", 1)[0]
        if name in forbidden:
            raise FirewallError(
                f"{name} is outside the guarded local CLI scope. Use OFF for unrelated native commands."
            )
        if not arg.startswith("-") and not command_seen:
            command_seen = True
            if arg in commands:
                raise FirewallError(
                    f"{arg} is outside the guarded local CLI scope. Use OFF for unrelated native commands."
                )
        if name in valued and "=" not in arg:
            value_index = index + 1
        config = None
        if arg in {"-c", "--config"}:
            if index + 1 >= len(args):
                raise FirewallError("Missing native configuration override value.")
            config = args[index + 1]
        elif arg.startswith("--config="):
            config = arg[len("--config=") :]
        elif arg.startswith("-c") and arg != "-c":
            config = arg[2:]
        if config is not None:
            key = config.split("=", 1)[0].strip().replace('"', "").replace("'", "")
            if key.split(".", 1)[0].strip() in {
                "model_provider",
                "model_providers",
                "chatgpt_base_url",
                "openai_base_url",
                "web_search",
                "forced_login_method",
                "forced_chatgpt_workspace_id",
                "cli_auth_credentials_store",
            } or key.startswith("features.responses_websockets"):
                raise FirewallError(
                    "A native routing override conflicts with firewall ON. Use OFF to choose another provider."
                )


def workspace_for(args):
    root = Path.cwd()
    for index, arg in enumerate(args):
        if arg == "--":
            break
        if arg in {"-C", "--cd"} and index + 1 < len(args):
            root = Path(args[index + 1]).expanduser()
        elif arg.startswith("--cd="):
            root = Path(arg.split("=", 1)[1]).expanduser()
    return root.resolve()


# Compatibility export; locking has one shared owner.
from ..components.locking import run_lock  # noqa: E402,F401 - compatibility export


def session_directory(root, name, native_args):
    if name is None:
        if "resume" in native_args:
            raise FirewallError("Guarded resume requires --firewall-session and the exact native conversation ID.")
        name = "codex_" + uuid.uuid4().hex
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name):
        raise FirewallError("Invalid firewall session name.")
    directory = root / name
    manifest = directory / "launch.json"
    workspace = str(workspace_for(native_args))
    if manifest.exists():
        previous = json.loads(manifest.read_text(encoding="utf-8"))
        if previous.get("workspace") != workspace:
            raise FirewallError("Guarded resume workspace differs from the original launch.")
        native = previous.get("native_session")
        if native is None and previous.get("integration") == "hooks":
            from .sessions import native_binding

            native = native_binding(directory, name)
            previous = {**previous, "native_session": native}
        if not native or "resume" not in native_args or native not in native_args or "--last" in native_args:
            raise FirewallError(
                "Resume requires this launch's exact native conversation ID; --last and new conversations are unsupported."
            )
        return name, directory, previous
    elif directory.exists() or "resume" in native_args:
        raise FirewallError("Unknown/incomplete firewall conversation. Start a new guarded conversation.")
    return name, directory, {"workspace": workspace, "native_session": None, "session": name, "integration": "hooks"}


def main(argv):
    if argv and argv[0] == "hooks":
        from .hooks import main as hooks_main

        return hooks_main(argv[1:])
    parser = argparse.ArgumentParser(
        prog="coding-agent-firewall codex",
        description="Launch installed Codex with native ChatGPT login and official tool hooks.",
    )
    parser.add_argument(
        "--firewall", choices=("on", "off"), default="on", help="off starts the agent without the firewall"
    )
    parser.add_argument(
        "--integration",
        choices=("hooks",),
        default="hooks",
        help="native hooks (default); callback failures can let execution continue",
    )
    parser.add_argument("--codex-path", help="installed Codex executable or official npm shim")
    parser.add_argument(
        "--check", action="store_true", help="check the agent, your rules and the model; starts nothing"
    )
    parser.add_argument("--state-dir", default=str(default_state_dir()), help="folder for the session records")
    parser.add_argument("--firewall-session", help="existing firewall session, paired with native resume <id>")
    parser.add_argument("--rules", help="rules file for this session")
    parser.add_argument("--policy", help="policy file for this session")
    parser.add_argument("--supervisor-url", help="address of the checking model")
    parser.add_argument("--supervisor-model", help="model that checks the actions, for this session")
    from ...reviewers.factory import add_arguments

    add_arguments(parser)
    parser.add_argument(
        "command", nargs="?", choices=("resume",), help="resume a saved firewall session; omit its ID for a picker"
    )
    parser.add_argument(
        "native_session", nargs="?", help="native Codex conversation ID; firewall state is found automatically"
    )
    actual = list(argv)
    split = actual.index("--") if "--" in actual else len(actual)
    args = parser.parse_intermixed_args(actual[:split])
    native_args = actual[split + 1 :]
    if args.native_session and args.command != "resume":
        parser.error("A native session ID requires the resume command.")
    if args.command and args.check:
        parser.error("Use --check without a resume command.")
    try:
        env = dict(os.environ)
        if args.firewall == "off" and not args.check:
            command = command_for(args.codex_path)
            if args.command == "resume":
                native_args = ["resume"] + ([args.native_session] if args.native_session else []) + native_args
            print("Firewall OFF: launching existing Codex with original arguments and environment.", file=sys.stderr)
            return subprocess.call(command + native_args, env=env)
        if args.command == "resume":
            from .sessions import list_sessions, select_session

            row = select_session(
                list_sessions(Path(args.state_dir).expanduser().resolve()), args.native_session, args.firewall_session
            )
            if row is None:
                return 0
            args.firewall_session = row["session"]
            native_args = ["-C", row["workspace"], "resume", row["native_session"]] + native_args
        if args.codex_path is None:
            from ...settings import load_settings

            args.codex_path = load_settings().get("codex_path") or None
        command = command_for(args.codex_path)
        validate_args(native_args)
        info = native_info(command, env)
        print(f"Codex: {command[-1]} ({info['version']}); native login={info['login']}", file=sys.stderr)
        if args.check:
            from ..components.launching import check_configuration

            from .hook_launcher import settings_conflict

            if conflict := settings_conflict(native_args, env, os.getcwd()):
                raise FirewallError(conflict)
            print("Native Codex hooks: callbacks can fail open on crash/timeout/malformed output.")
            for line in check_configuration(args, env):
                print(line)
            return 0 if compatible(info) and info["login"] == "chatgpt" else 1
        if not info["no_daemon"]:
            raise FirewallError("This Codex CLI lacks --no-daemon; invocation-only isolation is unsupported.")
        if info["login"] != "chatgpt":
            raise FirewallError(
                "Sign in to this Codex CLI with ChatGPT first (codex login). No API-key fallback is used."
            )
        if not info.get("hooks"):
            raise FirewallError(
                "This Codex CLI does not expose the required hooks feature. Install a CLI supporting native hooks and MCP handlers; a newer version number alone is not required."
            )
        from .hook_launcher import launch_hooks

        return launch_hooks(command, args, native_args, env)
    except KeyboardInterrupt:
        return 130
    except (FirewallError, OSError, ValueError, httpx.HTTPError) as exc:
        # Deliberately omit lower-level exception strings that can contain secrets.
        message = (
            str(exc) if isinstance(exc, FirewallError) else type(exc).__name__ + ": launch failed; no direct fallback."
        )
        print("Firewall: " + message, file=sys.stderr)
        return 1
