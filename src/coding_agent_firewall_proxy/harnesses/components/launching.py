"""Launcher helpers shared by native-hook harnesses (Codex, Claude Code)."""

from __future__ import annotations

import contextlib
import copy
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import httpx

from ...contracts import FirewallError, LockBusy, loads
from ...programs import windows_tool
from ...rules import read_small


def state_root():
    if sys.platform == "win32":
        return Path(os.getenv("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "CodingAgentFirewall"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "CodingAgentFirewall"
    return Path(os.getenv("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "coding-agent-firewall"


def state_option(root, harness):
    """The option that finds these session records again, or nothing when they are in the usual place."""
    root = Path(root).expanduser().resolve()
    if root == (state_root() / harness).resolve():
        return ""
    return f' --state-dir "{root}"' if " " in str(root) else f" --state-dir {root}"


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
                [windows_tool("taskkill.exe"), "/PID", str(process.pid), "/T", "/F"],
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


def resolve_settings(args, previous, env):
    """Fill in what the command line left open. When a session is resumed and the user's settings have changed since it
    started, ask which ones to use; without a terminal to ask in, the session keeps its own."""
    from ...onboarding import ask_session_key, interactive, resume_choice
    from ...reviewers.factory import base_settings, extra_settings
    from ...settings import FIELDS, launch_defaults

    kept = launch_defaults(copy.copy(args), previous, env=env)
    if kept.newer_settings and interactive():
        newer = launch_defaults(copy.copy(args), {}, env=env)
        for field in FIELDS:
            if getattr(newer, field, None) is None and field in previous:
                setattr(newer, field, "")  # Chosen nowhere any more, so the session's old value must not return.
        if resume_choice(vars(kept), vars(newer)):
            kept = newer
        else:
            kept.newer_settings = {}  # The user has just seen and decided it.
    vars(args).update(vars(kept))
    ask_session_key({**extra_settings(args, previous, env), **base_settings(args, previous, env)}, env)
    return args


def settings_for(args, manifest, env):
    """Resume keeps operator restrictions even when flags are omitted."""
    settings = dict(manifest.get("settings", {}))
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
    resolve_settings(args, previous_defaults, env)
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


def check_configuration(args, env):
    """Read-only launcher check: saved defaults, rules, policy and reviewer metadata.

    Never loads model weights, generates a response or starts the coding agent.
    Raises FirewallError for an invalid rules/policy file or reviewer selection.
    """
    import asyncio

    from ...onboarding import ask_session_key
    from ...reviewers.factory import base_settings, create_reviewer, extra_settings
    from ...reviewers.http import DIRECT
    from ...rules import Policy
    from ...settings import launch_defaults

    launch_defaults(args, env=env)
    ask_session_key({**extra_settings(args, env=env), **base_settings(args, env=env)}, env)
    Policy.load(
        Path(args.rules).expanduser().resolve() if args.rules else None,
        Path(args.policy).expanduser().resolve() if args.policy else None,
    )

    rules_only = extra_settings(args, env=env)["supervisor_provider"] == "none"

    async def check_reviewer():
        async with httpx.AsyncClient(mounts=DIRECT) as client:
            reviewer = create_reviewer(
                client,
                {
                    **extra_settings(args, env=env),
                    **base_settings(args, env=env),
                    "review_timeout": 30,
                },
            )
            if await reviewer.context_counter() is None and not rules_only:
                raise FirewallError("The model cannot be used. " + reviewer.deployment.get("status_reason", ""))

    asyncio.run(check_reviewer())
    return [
        "Rules and policy: "
        + (
            "valid"
            if args.rules or args.policy
            else f"none chosen; {'you decide about' if rules_only else 'the model checks'} everything"
        ),
        "Model: none" if rules_only else f"Model: {args.supervisor_model or 'gemma4:e4b'} can be used",
        "Nothing was started and the model did not run.",
    ]


WINDOW = "window.json"  # In the folder of a launch: how large the terminal is now.


def window_size():
    """(columns, lines) of the terminal, or None without one."""
    for stream in (sys.__stdout__, sys.__stderr__, sys.__stdin__):
        with contextlib.suppress(OSError, ValueError, AttributeError):
            size = os.get_terminal_size(stream.fileno())
            if size.columns > 0 and size.lines > 0:
                return size.columns, size.lines
    return None


@contextlib.contextmanager
def watching_window(directory):
    """Keep the size of the terminal in the launch folder while the agent runs. The launcher shares the agent's
    terminal; the processes that write the questions have none, and a question must fit."""
    import threading

    stop, path = threading.Event(), Path(directory) / WINDOW

    def note(known=None):
        size = window_size()
        if size and size != known:
            with contextlib.suppress(OSError):
                write_private_json(path, {"columns": size[0], "lines": size[1]})
                return size
        return known

    path.unlink(missing_ok=True)
    known = note()

    def watch(known):
        while not stop.wait(0.5):
            known = note(known)

    watcher = threading.Thread(target=watch, args=(known,), daemon=True)
    if known:
        watcher.start()
    try:
        yield
    finally:
        stop.set()


def window_of(config):
    """(columns, lines) for a question of this session; a usual small window when nothing is known."""
    try:
        size = loads(read_small(Path(config.get("launched_by") or config["directory"]) / WINDOW, label="Window size"))
        columns, lines = size["columns"], size["lines"]
        if type(columns) is int and type(lines) is int and columns > 0 and lines > 0:
            return columns, lines
    except (FirewallError, KeyError, TypeError, ValueError):
        pass
    return 80, 24


def run_native(argv, *, env, directory, cwd=None):
    """Run the coding agent to completion; Ctrl+C gives it a moment to exit, then stops it."""
    native = None
    try:
        with watching_window(directory):
            native = subprocess.Popen(argv, env=env, **({"cwd": cwd} if cwd is not None else {}))
            return native.wait()
    except KeyboardInterrupt:
        if native is not None:
            try:
                native.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
        return 130
    finally:
        stop_owned(native)


def is_open(directory):
    """Whether the agent that writes this record is still running: under its own launcher, or under the one whose
    conversation the user cleared."""
    from .locking import in_use
    from .native_hooks import cleared_records

    directory = Path(directory)
    if in_use(directory):
        return True
    with contextlib.suppress(FirewallError, OSError, AttributeError, TypeError):
        root = directory.parent / str(loads(read_small(directory / "launch.json")).get("launched_by") or "")
        return root != directory.parent and directory.name in cleared_records(root) and in_use(root)
    return False


def begin_launch(directory):
    """Before the agent opens: refuse a record that is in use, and forget what an earlier launch did after /clear."""
    from .native_hooks import CLEARED

    if is_open(directory):
        raise LockBusy("This conversation is already open in another window.")
    (Path(directory) / CLEARED).unlink(missing_ok=True)


def finish_launch(directory, name, manifest):
    """Finish every record of a launch: (whether the user wrote anything, journals, folder and manifest to continue)."""
    from .native_hooks import cleared_records

    directory = Path(directory)
    observed = finish_session(directory, name, manifest)
    journals, last = [directory / "sessions.sqlite3"], (directory, manifest)
    for record in cleared_records(directory):
        folder = directory.parent / record
        with contextlib.suppress(FirewallError, OSError, sqlite3.Error):
            later = loads(read_small(folder / "launch.json", label="Launch manifest"))
            wrote = finish_session(folder, record, later)
            journals.append(folder / "sessions.sqlite3")
            if wrote:  # An empty conversation cannot be continued.
                observed, last = True, (folder, later)
    return observed, journals, *last


def finish_session(directory, name, manifest):
    """After the agent exits: bind its native session ID, withdraw any open approval and save
    the manifest. Returns whether a user instruction was ever recorded."""
    from ...contracts import CancelReason
    from ...state import Store

    # A last hook may still be writing; wait for it, so that an open approval is always withdrawn.
    store = Store(Path(directory) / "sessions.sqlite3", timeout=5)
    try:
        with store.transaction():
            bindings = [e["data"] for e in store.history(name) if e["kind"] == "harness_binding"]
            if bindings:
                manifest["native_session"] = bindings[0]["native_session"]
            pending = store.pending(name)
            if pending:
                store.event(name, "canceled", {"batch": pending["id"], "reason": CancelReason.LAUNCHER_ENDED})
                store.set_pending(name, None)
        observed = any(e["kind"] == "user" for e in store.history(name))
    finally:
        store.close()
    save_manifest(directory, manifest)
    return observed
