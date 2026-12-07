"""Invocation-only launcher for official OpenCode V2 native hooks."""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid

from ... import model_memory
from ...contracts import REVIEW_TIMEOUT_SECONDS, FirewallError, digest, loads
from ...rules import Policy
from ..components.locking import run_lock

VERSION = "2.2.5"  # Optional managed reference installation, not a launch allowlist.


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
            resolved = local if local.is_file() else Path(shutil.which("opencode") or "__missing_opencode__")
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


def launch(command, native, args, env):
    validate_args(native)
    observed_version = verify_version(command, env)
    register_tool(command, args.state_dir, observed_version)
    workspace = Path(args.workspace).expanduser().resolve()
    directory = Path(args.state_dir).expanduser().resolve() / "workspaces" / digest(str(workspace))[:24]
    path = directory / "native-config.json"
    previous = loads(path.read_bytes()) if path.exists() else {}
    from ...settings import launch_defaults, load_settings

    if load_settings() and not any(value == "--session" or value.startswith("--session=") for value in native):
        previous = {}  # A fresh conversation uses the user's current guided configuration.
    launch_defaults(args, previous, env=env)
    from ...reviewers.factory import base_settings, create_reviewer, extra_settings

    config = {
        "version": 1,
        "directory": str(directory),
        "workspace": str(workspace),
        "path": str(path),
        "python": sys.executable,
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
    }
    with run_lock(directory):
        save(path, config)
        # Same isolated server configuration, no model inference. Detect disabled,
        # missing and incompatible plugins before starting a coding conversation.
        # plugin.list reports installed descriptors without initializing hooks;
        # agent.list warms the location runtime and actually registers them.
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
        if config.get("supervisor_provider") not in ("", "ollama"):
            print(
                "Hosted reviewer selected: policy, session history and exact tool arguments leave this PC; automatic review requires usable PASS/BLOCK probabilities and operator auto mode.",
                file=sys.stderr,
            )
        print(
            f"Firewall ON: OpenCode {observed_version}, official native tool/permission hooks registered.",
            file=sys.stderr,
        )
        print(
            "Firewall approvals use native question forms: Deny or Approve once. Chat Y/N and native Always do not approve them.",
            file=sys.stderr,
        )
        print("Approvals wait until you answer; no tool runs while a question is open.", file=sys.stderr)
        from ..components.messages import SUBAGENT_NOTICE

        print(SUBAGENT_NOTICE, file=sys.stderr)
        print(f"Backend log: {directory / 'backend.log'}", file=sys.stderr)
        print(f"Journal directory: {directory / 'sessions'}", file=sys.stderr)
        print(
            "Activity: coding-agent-firewall opencode status --watch (use the same --state-dir/--workspace).",
            file=sys.stderr,
        )
        with model_memory.holding(config):
            child = subprocess.Popen(command + ["--standalone"] + native, env=child_env, cwd=workspace)
            try:
                return child.wait()
            except KeyboardInterrupt:
                return 130
            finally:
                if child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait()


def main(argv):
    parser = argparse.ArgumentParser(prog="coding-agent-firewall opencode")
    parser.add_argument("--opencode-path", help="official installed V2 native executable")
    parser.add_argument("--state-dir", default=str(default_state_dir()))
    parser.add_argument("--workspace", default=str(Path.cwd()))
    parser.add_argument("--rules")
    parser.add_argument("--policy")
    parser.add_argument("--supervisor-url")
    parser.add_argument("--supervisor-model")
    from ...reviewers.factory import add_arguments

    add_arguments(parser)
    parser.add_argument("--firewall", choices=("on", "off"), default="on")
    parser.add_argument("--watch", action="store_true")
    parser.add_argument(
        "--check", action="store_true", help="read-only install, rules and reviewer checks; starts nothing"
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
            npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
            if not npm:
                raise FirewallError("Install Node/npm first, or provide an already installed pinned executable.")
            installer = [npm]
            if os.name == "nt":
                # Invoke npm's JS entry directly: .cmd shims can interpret shell
                # metacharacters in a user-selected state path on Windows.
                node = shutil.which("node")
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
        if native[:1] == ["status"]:
            directory = (
                Path(args.state_dir).expanduser().resolve()
                / "workspaces"
                / digest(str(Path(args.workspace).resolve()))[:24]
            )
            path = directory / "backend.log"
            print(f"Backend log: {path}", flush=True)
            position = 0
            while True:
                if path.exists():
                    with path.open(encoding="utf-8", errors="replace") as stream:
                        stream.seek(position)
                        print(stream.read(), end="", flush=True)
                        position = stream.tell()
                if not args.watch:
                    return 0
                time.sleep(0.3)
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
