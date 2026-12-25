"""Invocation-only launcher for official OpenCode V2 native hooks."""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
import uuid

from ... import isolated, model_memory
from ...contracts import REVIEW_TIMEOUT_SECONDS, FirewallError, digest, loads
from ...programs import find
from ...rules import Policy
from ..components.locking import run_lock
from ..components.records import remember_root
from ..components.session_summary import closing_lines

VERSION = "2.2.5"  # Optional managed reference installation, not a launch allowlist.
# A session confirms after one or two seconds. On a slow computer the check before it, which starts the same, sets the limit.
CONFIRM_SECONDS = 8
CONFIRM_AT_ONCE_SECONDS = 3  # For a start that brings its first message: it begins to work without a person who types.
# Leaves the full-screen page, mouse reports and paste mode of a terminal program that could not tidy up itself.
RESET_TERMINAL = "\x1b[?1049l\x1b[?1000l\x1b[?1002l\x1b[?1003l\x1b[?1006l\x1b[?2004l\x1b[?25h\x1b[0m\n"


def default_state_dir():
    if sys.platform == "win32":
        base = Path(os.getenv("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "CodingAgentFirewall"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "CodingAgentFirewall"
    else:
        base = Path(os.getenv("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "coding-agent-firewall"
    return base / "opencode"


def managed_executable(state_dir):
    return (
        Path(state_dir)
        / "tools"
        / "node_modules"
        / "@opencode"
        / "cli"
        / "bin"
        / ("opencode.exe" if os.name == "nt" else "opencode")
    )


def command_for(path=None, *, state_dir=None):
    state_dir = Path(state_dir or default_state_dir()).expanduser().resolve()
    resolved = Path(path).expanduser().resolve() if path else None
    if resolved is None:
        registration = state_dir / "tool.json"
        if registration.exists():
            record = loads(registration.read_bytes())
            if (
                not isinstance(record, dict)
                or record.get("version") != 1
                or not isinstance(record.get("cli_version"), str)
                or not isinstance(record.get("executable"), str)
            ):
                raise FirewallError("Invalid OpenCode tool registration. Run opencode setup again.")
            resolved = Path(record["executable"])
            if not resolved.is_absolute() or not resolved.is_file():
                raise FirewallError(
                    "Registered OpenCode executable moved or is missing. Run opencode setup --opencode-path PATH again."
                )
        local = managed_executable(state_dir)
        if resolved is None:
            resolved = local if local.is_file() else Path(find("opencode") or "__missing_opencode__")
    if not resolved.is_file():
        raise FirewallError(
            "OpenCode V2 was not found. Run opencode setup, or select your installed V2 CLI with --opencode-path."
        )
    if resolved.suffix.lower() in {".cmd", ".ps1", ".bat"}:
        resolved = (
            resolved.parent
            / "node_modules"
            / "@opencode"
            / "cli"
            / "bin"
            / ("opencode.exe" if os.name == "nt" else "opencode")
        )
        if not resolved.is_file():
            raise FirewallError("This is not the official V2 npm shim. Supply the native executable.")
    return [str(resolved.resolve())]


def verify_version(command, env=None):
    version = subprocess.run(command + ["--version"], capture_output=True, text=True, timeout=15, env=env)
    match = re.fullmatch(r"(?:opencode v)?(\d+\.\d+\.\d+(?:[-+][\w.-]+)?)", version.stdout.strip())
    if version.returncode != 0 or not match:
        raise FirewallError("OpenCode CLI version could not be read. Select a working official V2 executable.")
    observed = match[1]
    if int(observed.split(".")[0]) < 2:
        raise FirewallError(
            "This CLI lacks the V2 plugin contract. Select OpenCode V2; V1 plugins use a different interface."
        )
    return observed


def register_tool(command, state_dir, version=VERSION):
    save(
        Path(state_dir).expanduser().resolve() / "tool.json",
        {
            "version": 1,
            "cli_version": version,
            "executable": command[0],
        },
    )


def validate_args(args):
    if args and args[0] not in {"run", "mini"} and not args[0].startswith("-"):
        raise FirewallError(
            "Use run, mini or the default interactive profile. Other native commands require --firewall off."
        )
    for value in args:
        if value == "--":
            break
        if value.split("=", 1)[0] in {"--auto", "--server", "--fork", "--continue", "-c"}:
            raise FirewallError(
                "Automatic approval, external servers, forks and implicit resume are outside this profile. Use resume SESSION_ID."
            )


def save(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2), encoding="utf-8")
    if os.name != "nt":
        temporary.chmod(0o600)
    temporary.replace(path)


def resumed_session(native):
    """The conversation these native arguments resume, or None for a new one."""
    for index, value in enumerate(native):
        if value == "--":
            break
        if value == "--session" and index + 1 < len(native):
            return native[index + 1]
        if value.startswith("--session="):
            return value.split("=", 1)[1]
    return None


def last_conversation(directory, began):
    """OpenCode's own ID of the conversation used last since a moment, or None when there was none."""
    from ...state import Store

    used = [path for path in directory.glob("sessions/*/sessions.sqlite3") if path.stat().st_mtime >= began]
    for path in sorted(used, key=lambda path: path.stat().st_mtime, reverse=True):
        try:
            binding = Store.inspect_session(path, "oc_" + path.parent.name)["binding"]
        except (FirewallError, OSError, sqlite3.Error):
            continue
        if binding and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", str(binding.get("native_session"))):
            return binding["native_session"]
    return None


def confirmed(ready, expected):
    """Whether the plugin of exactly this session has registered its hooks."""
    try:
        return loads(ready.read_bytes()) == expected
    except (OSError, FirewallError, ValueError):
        return False


def closing_unconfirmed(child, ready, expected, patience):
    """Close OpenCode if its plugin does not confirm in time: it goes on without a plugin that fails, and then runs
    everything unchecked. Returns a function that says whether that happened."""
    from ..components.launching import stop_owned

    closed = threading.Event()

    def watch():
        ends = time.monotonic() + patience
        while child.poll() is None and not confirmed(ready, expected):
            if time.monotonic() > ends:
                closed.set()
                stop_owned(child)
                return
            time.sleep(0.1)

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()

    def happened():
        if closed.is_set():
            watcher.join(timeout=15)
        return closed.is_set()

    return happened


def launch(command, native, args, env):
    validate_args(native)
    observed_version = verify_version(command, env)
    register_tool(command, args.state_dir, observed_version)
    workspace = Path(args.workspace).expanduser().resolve()
    directory = Path(args.state_dir).expanduser().resolve() / "workspaces" / digest(str(workspace))[:24]
    path = directory / "native-config.json"
    previous = loads(path.read_bytes()) if path.exists() else {}
    from ..components.launching import resolve_settings, state_option, watching_window
    from ...settings import load_settings
    from .native import load_session_settings, save_session_settings, session_directory

    resumed = resumed_session(native)
    if resumed is not None:
        # The launch file has the settings of whichever conversation started last in this folder.
        kept = load_session_settings({"directory": str(directory)}, resumed)
        previous = previous if kept is None else kept
    elif load_settings():
        previous = {}  # A fresh conversation uses the user's current guided configuration.
    resolve_settings(args, previous, env)
    from ...reviewers.factory import base_settings, create_reviewer, extra_settings

    config = {
        "version": 1,
        "directory": str(directory),
        "workspace": str(workspace),
        "path": str(path),
        "bridge": isolated.command("harnesses.opencode.bridge"),
        **base_settings(args, previous, env),
        "rules": str(Path(args.rules).resolve()) if args.rules else previous.get("rules"),
        "policy": str(Path(args.policy).resolve()) if args.policy else previous.get("policy"),
        "review_timeout": REVIEW_TIMEOUT_SECONDS,
        "approval_timeout": None,  # None: wait until answered.
        "native_choice_forms": native[:1] not in (["mini"], ["run"]),
        "ready_path": str(directory / "plugin-ready.json"),
        "nonce": uuid.uuid4().hex,
        **extra_settings(args, previous, env),
    }
    create_reviewer(None, config)  # Validate destination/model selection without credentials or network.
    Policy.load(
        Path(config["rules"]) if config["rules"] else None, Path(config["policy"]) if config["policy"] else None
    )
    content = loads(env.get("OPENCODE_CONFIG_CONTENT", "{}"))
    if not isinstance(content, dict) or not isinstance(content.get("plugins", []), list):
        raise FirewallError("OPENCODE_CONFIG_CONTENT must be an object with a plugins array.")
    plugin = Path(__file__).parent / "plugin"
    content["plugins"] = [*content.get("plugins", []), str(plugin.resolve())]
    child_env = {
        **env,
        "OPENCODE_CONFIG_CONTENT": json.dumps(content),
        "CODING_AGENT_FIREWALL_OPENCODE_CONFIG": str(path),
        # `mini` and `run` work in PWD, not in cwd. A shell can leave it at another folder, or at a link.
        "PWD": str(workspace),
    }
    with run_lock(directory):
        save(path, config)
        if resumed is not None and (session_directory(config, resumed) / "sessions.sqlite3").is_file():
            save_session_settings(config, resumed)
        # Same isolated server configuration, no model inference. Detect disabled,
        # missing and incompatible plugins before starting a coding conversation.
        # plugin.list reports installed descriptors without initializing hooks;
        # agent.list warms the location runtime and actually registers them.
        probed = time.monotonic()
        probe = subprocess.run(
            command + ["api", "agent.list", "--standalone"],
            env=child_env,
            cwd=workspace,
            capture_output=True,
            timeout=45,
        )
        ready = Path(config["ready_path"])
        expected = {"nonce": config["nonce"], "version": observed_version, "workspace": str(workspace)}
        if probe.returncode != 0 or not ready.exists() or loads(ready.read_bytes()) != expected:
            raise FirewallError(
                "OpenCode firewall plugin did not register successfully; coding launch withheld. Check native plugin policy/configuration."
            )
        # The coding session is another process, so it must confirm for itself, with a name of its own.
        config["nonce"] = expected["nonce"] = uuid.uuid4().hex
        ready.unlink(missing_ok=True)
        save(path, config)
        took = time.monotonic() - probed
        at_once = native[:1] == ["run"] or any(value.split("=", 1)[0] == "--prompt" for value in native)
        patience = max(CONFIRM_AT_ONCE_SECONDS, 1.5 * took) if at_once else max(CONFIRM_SECONDS, 4 * took)
        from ..components.launching import stop_owned
        from ..components.messages import ended, kept_settings, started

        option = state_option(args.state_dir, "opencode")
        remember_root(args.state_dir, "opencode")
        started(config, "opencode status --watch" + option, *kept_settings(args))
        began = time.time()
        with model_memory.holding(config), watching_window(directory):
            child = subprocess.Popen(command + ["--standalone"] + native, env=child_env, cwd=workspace)
            closed = closing_unconfirmed(child, ready, expected, patience)
            code = 130
            try:
                code = child.wait()
            except KeyboardInterrupt:
                pass
            finally:
                stop_owned(child)
                said = closing_lines(directory.glob("sessions/*/sessions.sqlite3"), began)
                if closed():
                    code = 1
                    if sys.stdout.isatty():
                        sys.stdout.write(RESET_TERMINAL)
                        sys.stdout.flush()
                    said = [
                        "OpenCode was closed: the firewall's plugin did not start in it, so nothing would have been "
                        "checked. Start it again. If this happens every time, an update of OpenCode may have changed "
                        "how it loads plugins.",
                        *said,
                    ]
                elif not confirmed(ready, expected):
                    code = code or 1
                    said = [
                        "The firewall's plugin did not start in it. If you did work in it, nothing was checked.",
                        *said,
                    ]
                native = last_conversation(directory, began)
                ended(directory, native and f"coding-agent-firewall opencode resume {native}{option}", *said)
            return code


def main(argv):
    parser = argparse.ArgumentParser(prog="coding-agent-firewall opencode")
    parser.add_argument("--opencode-path", help="official installed V2 native executable")
    parser.add_argument("--state-dir", default=str(default_state_dir()), help="folder for the session records")
    parser.add_argument("--workspace", default=str(Path.cwd()), help="project folder")
    parser.add_argument("--rules", help="rules file for this session")
    parser.add_argument("--policy", help="policy file for this session")
    parser.add_argument("--supervisor-url", help="address of the checking model")
    parser.add_argument("--supervisor-model", help="model that checks the actions, for this session")
    from ...reviewers.factory import add_arguments

    add_arguments(parser)
    parser.add_argument(
        "--firewall", choices=("on", "off"), default="on", help="off starts the agent without the firewall"
    )
    parser.add_argument("--watch", action="store_true", help="with status: keep showing new decisions until Ctrl+C")
    parser.add_argument(
        "--check", action="store_true", help="check the agent, your rules and the model; starts nothing"
    )
    before, separator, native = list(argv), False, []
    if "--" in before:
        index = before.index("--")
        before, native, separator = before[:index], before[index + 1 :], True
    args, rest = parser.parse_known_args(before)
    if not separator:
        native = rest
    elif rest:
        parser.error("Unrecognized wrapper options: " + " ".join(rest))
    try:
        if native[:1] == ["setup"]:
            if len(native) != 1:
                raise FirewallError("Use opencode setup [--opencode-path PATH].")
            installed = managed_executable(Path(args.state_dir).expanduser().resolve())
            if args.opencode_path or installed.is_file():
                command = command_for(args.opencode_path or installed, state_dir=args.state_dir)
                observed_version = verify_version(command)
                register_tool(command, args.state_dir, observed_version)
                print(f"Registered OpenCode {observed_version}: {command[0]}")
                return 0
            tool_dir = Path(args.state_dir).expanduser().resolve() / "tools"
            npm = find("npm.cmd" if os.name == "nt" else "npm")
            if not npm:
                raise FirewallError("Install Node/npm first, or provide an already installed pinned executable.")
            installer = [npm]
            if os.name == "nt":
                # Invoke npm's JS entry directly: .cmd shims can interpret shell
                # metacharacters in a user-selected state path on Windows.
                node = find("node")
                entry = Path(npm).parent / "node_modules" / "npm" / "bin" / "npm-cli.js"
                if not node or not entry.is_file():
                    raise FirewallError(
                        "Cannot resolve the official npm JS entry. Install @opencode/cli@2.2.5 separately and supply --opencode-path."
                    )
                installer = [node, str(entry)]
            code = subprocess.call(
                installer
                + [
                    "install",
                    "--prefix",
                    str(tool_dir),
                    "--no-audit",
                    "--no-fund",
                    "--save-exact",
                    "@opencode/cli@" + VERSION,
                ]
            )
            if code:
                return code
            command = command_for(installed, state_dir=args.state_dir)
            verify_version(command)
            register_tool(command, args.state_dir)
            return 0
        if native[:1] == ["hooks"]:  # Claude Code and Codex have their commands there.
            if native[1:2] != ["status"]:
                raise FirewallError(
                    "OpenCode has no hooks commands. To see every decision: coding-agent-firewall opencode status --watch"
                )
            native = native[1:]
        if native[:1] == ["status"]:
            workspaces = Path(args.state_dir).expanduser().resolve() / "workspaces"
            if native[1:] == ["log"]:
                log = workspaces / digest(str(Path(args.workspace).resolve()))[:24] / "backend.log"
                print(log.read_text(encoding="utf-8", errors="replace") if log.exists() else f"No log at {log}")
                return 0

            def targets():
                found = []
                for journal in workspaces.glob("*/sessions/*/sessions.sqlite3"):
                    try:
                        config = loads((journal.parents[2] / "native-config.json").read_bytes())
                        found.append((journal.stat().st_mtime, journal, config["workspace"]))
                    except (OSError, FirewallError, KeyError, TypeError):
                        continue
                return [(path, "oc_" + path.parent.name, folder) for _, path, folder in sorted(found, reverse=True)]

            from ..components.live_view import follow

            return follow(targets, watch=args.watch)
        if native[:1] == ["resume"]:
            if len(native) < 2 or native[1].startswith("-"):
                raise FirewallError("Use opencode resume SESSION_ID (the native OpenCode session ID).")
            native = ["--session", native[1], *native[2:]]
        env = os.environ.copy()  # Credentials stay owned by OpenCode; never parsed here.
        if args.firewall != "off" and args.opencode_path is None:
            from ...settings import load_settings

            args.opencode_path = load_settings().get("opencode_path") or None
        command = command_for(args.opencode_path, state_dir=args.state_dir)
        if args.check:
            if native:
                raise FirewallError("Use --check on its own.")
            from ..components.launching import check_configuration

            print(f"OpenCode: {command[0]} ({verify_version(command, env)})")
            for line in check_configuration(args, env):
                print(line)
            return 0
        if args.firewall == "off":
            print("Firewall OFF: unchanged native OpenCode invocation.", file=sys.stderr)
            return subprocess.call(command + native, cwd=Path(args.workspace).resolve(), env=env)
        return launch(command, native, args, env)
    except KeyboardInterrupt:
        return 130
    except (FirewallError, OSError, subprocess.TimeoutExpired) as exc:
        parser.error(str(exc))
