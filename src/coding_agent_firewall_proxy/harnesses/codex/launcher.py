"""Invocation-only integration with the installed native Codex CLI."""
from __future__ import annotations

import argparse
import contextlib
import json
import os
from pathlib import Path
import queue
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import threading
import time
import uuid

import httpx

from .transport import KEY_ENV, KEY_HEADER, PREFIX, PROVIDER, UPSTREAM
from ...contracts import FirewallError
from ...state import Store


def default_state_dir():
    if sys.platform == "win32":
        base = Path(os.getenv("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "CodingAgentFirewall"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "CodingAgentFirewall"
    else:
        base = Path(os.getenv("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "coding-agent-firewall"
    return base / "codex"


def command_for(path=None):
    """Resolve exe/shebang or the official npm shim without shell interpolation."""
    resolved = str(Path(path).expanduser().resolve()) if path else shutil.which("codex")
    if not resolved or not Path(resolved).is_file():
        raise FirewallError("Codex CLI was not found. Use --codex-path with your installed CLI path.")
    candidate = Path(resolved)
    if candidate.suffix.lower() in {".cmd", ".bat", ".ps1"}:
        script = candidate.parent / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
        node = candidate.parent / "node.exe"
        runtime = str(node) if node.is_file() else shutil.which("node")
        if not script.is_file() or not runtime:
            raise FirewallError("Cannot resolve the official npm Codex shim. Supply a native Codex executable or install Node on PATH.")
        return [runtime, str(script)]
    if candidate.suffix.lower() == ".js":
        runtime = shutil.which("node")
        if not runtime:
            raise FirewallError("The Codex JavaScript entry point requires Node on PATH.")
        return [runtime, resolved]
    return [resolved]


def native_info(command, env):
    def call(*args):
        try:
            return subprocess.run(command + list(args), env=env, capture_output=True,
                                  text=True, errors="replace", timeout=15)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise FirewallError("Installed Codex CLI diagnostics could not run.") from exc
    version, help_result, auth = call("--version"), call("--help"), call("login", "status")
    # Only categorical status is emitted; never dump native auth/config reports.
    auth_text = auth.stdout + auth.stderr
    login = "chatgpt" if auth.returncode == 0 and "chatgpt" in auth_text.lower() else "other" if auth.returncode == 0 else "missing"
    return {"version": version.stdout.strip(), "no_daemon": "--no-daemon" in help_result.stdout, "login": login}


def validate_args(args):
    """Reject alternative execution/routing surfaces, preserving ordinary args."""
    forbidden = {"--remote", "--remote-auth-token-env", "--oss", "--local-provider", "--search", "--image", "-i", "--worktree"}
    commands = {"agents", "app-server", "remote-control", "cloud", "exec-server", "fork", "queue", "login", "logout", "review",
                "mcp", "plugin", "app", "completion", "update", "doctor", "sandbox", "debug", "apply", "archive", "delete",
                "migrate-rollouts", "migrate-nfs-db", "unarchive", "features", "help"}
    valued = {"-c", "--config", "-C", "--cd", "-m", "--model", "-p", "--profile", "-s", "--sandbox",
              "-a", "--ask-for-approval", "--add-dir", "-o", "--output-last-message", "--output-schema"}
    command_seen = False
    value_index = -1
    for index, arg in enumerate(args):
        if index == value_index:
            continue
        if arg == "--":
            break  # Remaining tokens are prompt text, not CLI flags.
        name = arg.split("=", 1)[0]
        if name in forbidden:
            raise FirewallError(f"{name} is outside the guarded local CLI scope. Use OFF for unrelated native commands.")
        if not arg.startswith("-") and not command_seen:
            command_seen = True
            if arg in commands:
                raise FirewallError(f"{arg} is outside the guarded local CLI scope. Use OFF for unrelated native commands.")
        if name in valued and "=" not in arg:
            value_index = index + 1
        config = None
        if arg in {"-c", "--config"}:
            if index + 1 >= len(args):
                raise FirewallError("Missing native configuration override value.")
            config = args[index + 1]
        elif arg.startswith("--config="):
            config = arg[len("--config="):]
        elif arg.startswith("-c") and arg != "-c":
            config = arg[2:]
        if config is not None:
            key = config.split("=", 1)[0].strip().replace('"', "").replace("'", "")
            if (key.split(".", 1)[0].strip() in {"model_provider", "model_providers", "chatgpt_base_url", "openai_base_url", "web_search",
                                               "forced_login_method", "forced_chatgpt_workspace_id", "cli_auth_credentials_store"}
                    or key.startswith("features.responses_websockets")):
                raise FirewallError("A native routing override conflicts with firewall ON. Use OFF to choose another provider.")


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


def overrides(base_url):
    definition = {"name": "Coding Agent Firewall", "base_url": base_url,
                  "wire_api": "responses", "requires_openai_auth": True,
                  "supports_websockets": False}
    values = [f'model_provider="{PROVIDER}"', 'web_search="disabled"']
    for key, value in definition.items():
        values.append(f"model_providers.{PROVIDER}.{key}=" + json.dumps(value))
    values.append(f'model_providers.{PROVIDER}.env_http_headers={{"X-Firewall-Key"="{KEY_ENV}"}}')
    # Native retry keeps identical requests bound to the same journal; unchanged
    # firewall client errors should not trigger repeated native model generations.
    values += [f"model_providers.{PROVIDER}.request_max_retries=0",
               f"model_providers.{PROVIDER}.stream_max_retries=0"]
    return [part for value in values for part in ("-c", value)]


@contextlib.contextmanager
def run_lock(directory):
    """OS lock releases on crashes; never remove/rebuild the session journal."""
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle = (directory / "launcher.lock").open("a+b")
    handle.seek(0)
    try:
        if os.name == "nt":
            import msvcrt
            if handle.read(1) == b"":
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        raise FirewallError("This firewall conversation is already open in another launcher.") from exc
    try:
        yield
    finally:
        handle.close()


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
        if not native or "resume" not in native_args or native not in native_args or "--last" in native_args:
            raise FirewallError("Resume requires this launch's exact native conversation ID; --last and new conversations are unsupported.")
        return name, directory, previous
    elif directory.exists() or "resume" in native_args:
        raise FirewallError("Unknown/incomplete firewall conversation. Start a new guarded conversation.")
    return name, directory, {"workspace": workspace, "native_session": None, "session": name, "provider": PROVIDER}


def save_manifest(directory, value):
    temporary = directory / "launch.json.tmp"
    with temporary.open("w", encoding="utf-8") as handle:
        if os.name != "nt":
            os.chmod(temporary, 0o600)
        json.dump(value, handle, ensure_ascii=True, indent=2)
    temporary.replace(directory / "launch.json")


def stop_owned(process):
    if process is not None and process.poll() is None:
        if os.name == "nt":
            # npm's Node entry point owns the native exe child. Terminate only
            # this recorded process tree, never every process named codex/node.
            subprocess.run(["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=subprocess.CREATE_NO_WINDOW, timeout=10)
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
    for value, variable in ((args.rules, "FIREWALL_RULES"), (args.policy, "FIREWALL_POLICY"),
                            (args.supervisor_url, "SUPERVISOR_URL"), (args.supervisor_model, "SUPERVISOR_MODEL")):
        value = value if value is not None else settings.get(variable, env.get(variable, ""))
        if value and variable.startswith("FIREWALL_"):
            value = str(Path(value).expanduser().resolve())
        if value and variable == "SUPERVISOR_URL":
            url = httpx.URL(value)
            if url.userinfo or url.query or url.fragment:
                raise FirewallError("Supervisor URL must not contain credentials, query parameters or a fragment.")
        settings[variable] = value or ""
    return settings


def launch_guarded(command, args, native_args, env):
    name, directory, manifest = session_directory(Path(args.state_dir).expanduser().resolve(), args.firewall_session, native_args)
    if manifest.get("integration") == "hooks":
        raise FirewallError("A hook conversation cannot be resumed through the subscription gateway.")
    settings = settings_for(args, manifest, env)
    manifest["settings"] = settings
    with run_lock(directory):
        # Use one selected session in one dedicated journal per native conversation.
        store = Store(directory / "sessions.sqlite3")
        try:
            if store.selected != name:
                store.select(name, create=True)
        finally:
            store.close()
        child_env = dict(env)
        key = secrets.token_urlsafe(48)
        child_env.update({KEY_ENV: key, "FIREWALL_CODEX_SUBSCRIPTION": "1", "CODING_AGENT_FIREWALL_NO_ENV": "1",
                          "FIREWALL_STATE_DIR": str(directory), "MOCK_UPSTREAM": "False",
                          "CORS_ALLOWED_ORIGINS": "", "SUPERVISOR_CALIBRATION": ""})
        child_env.update(settings)
        # Empty reviewer settings mean documented defaults, not invalid URLs/tags.
        for variable in ("SUPERVISOR_URL", "SUPERVISOR_MODEL"):
            if not child_env.get(variable):
                child_env.pop(variable, None)
        # Loopback must stay local even when native/inherited external proxies exist.
        native_env = dict(env, **{KEY_ENV: key})
        for variable in ("NO_PROXY", "no_proxy"):
            native_env[variable] = ",".join(filter(None, [env.get(variable, ""), "127.0.0.1", "localhost", "::1"]))
            child_env[variable] = native_env[variable]
        proxy = native = None
        try:
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            proxy = subprocess.Popen([sys.executable, "-m", "coding_agent_firewall_proxy.harnesses.codex.server"],
                                     env=child_env, stdout=subprocess.PIPE, text=True, creationflags=flags)
            ready = queue.Queue(maxsize=1)
            threading.Thread(target=lambda: ready.put(proxy.stdout.readline(4096)), daemon=True).start()
            try:
                port = json.loads(ready.get(timeout=30))["port"]
                if type(port) is not int or not 1 <= port <= 65535:
                    raise ValueError("port")
            except (queue.Empty, ValueError, KeyError, TypeError) as exc:
                raise FirewallError("Owned firewall child did not become ready; Codex was not launched.") from exc
            base = f"http://127.0.0.1:{port}"
            with httpx.Client(trust_env=False, timeout=2, headers={KEY_HEADER: key}) as local:
                status = local.get(base + "/firewall/status")
                status.raise_for_status()
                if status.json().get("session") != name:
                    raise FirewallError("Owned gateway readiness identity did not match.")
                save_manifest(directory, manifest)
                print(f"Firewall ON: ready, awaiting route verification; session={name}", file=sys.stderr)
                print(f"State: {directory}\nUpstream: {UPSTREAM}; HTTP only; native web search disabled for this launch.", file=sys.stderr)
                print(f"Backend log: {directory / 'backend.log'}", file=sys.stderr)
                native = subprocess.Popen(command + ["--no-daemon"] + overrides(base + PREFIX) + native_args,
                                          env=native_env)
                verified = False
                interactive = not any(arg in {"exec", "e"} for arg in native_args)
                last_poll = 0.0
                while native.poll() is None:
                    if proxy.poll() is not None:
                        raise FirewallError("Firewall child stopped. Stopping its Codex client; no direct fallback.")
                    if time.monotonic() - last_poll > 1:
                        last_poll = time.monotonic()
                        status = local.get(base + "/firewall/status")
                        status.raise_for_status()
                        info = status.json()
                        if info.get("native_session"):
                            manifest["native_session"] = info["native_session"]
                            save_manifest(directory, manifest)
                        if info.get("upstream_completed") and not verified:
                            verified = True
                            # Writing into a live TUI can corrupt its composer.
                            # Record status now; print its summary after TUI exit.
                            if not interactive:
                                print("Firewall ON: subscription response traversed gateway; tool decisions remain guarded.", file=sys.stderr)
                    time.sleep(.1)
                info = local.get(base + "/firewall/status").json()
                if info.get("native_session"):
                    manifest["native_session"] = info["native_session"]
                save_manifest(directory, manifest)
                if info.get("upstream_completed") and interactive:
                    print("Firewall ON: subscription response traversed gateway; tool decisions remained guarded.", file=sys.stderr)
                elif not info.get("upstream_requests"):
                    print("Firewall: no upstream inference needed in this launch; saved Y/N replies can be handled locally.", file=sys.stderr)
                elif not info.get("upstream_completed"):
                    print("Firewall: no successful subscription inference verified in this launch.", file=sys.stderr)
                if info.get("pending"):
                    print("Firewall: approval is still pending. Resume the same guarded conversation to answer it.", file=sys.stderr)
                return native.returncode
        except KeyboardInterrupt:
            # The native console receives Ctrl+C too; allow it to persist its own state.
            if native is not None:
                try:
                    native.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass
            return 130
        finally:
            stop_owned(native)
            stop_owned(proxy)
            if proxy is not None and proxy.stdout is not None:
                proxy.stdout.close()
            # Native output suggests bare `codex resume`; give the guarded path
            # after the TUI has restored its console. Settings remain in manifest.
            if native is not None and manifest.get("native_session"):
                quote = (lambda value: "'" + value.replace("'", "''") + "'") if os.name == "nt" else shlex.quote
                cli_path = " --codex-path " + quote(args.codex_path) if args.codex_path else ""
                print(f"Guarded resume: coding-agent-firewall codex{cli_path} --state-dir {quote(str(directory.parent))} "
                      f"--firewall-session {name} -- -C {quote(manifest['workspace'])} resume {manifest['native_session']}", file=sys.stderr)


def main(argv):
    if argv and argv[0] == "hooks":
        from .hooks import main as hooks_main
        return hooks_main(argv[1:])
    parser = argparse.ArgumentParser(prog="coding-agent-firewall codex",
                                     description="Launch installed Codex with native ChatGPT login and invocation-only firewall routing.")
    parser.add_argument("--firewall", choices=("on", "off"), default="on")
    parser.add_argument("--integration", choices=("gateway", "hooks"), default="gateway",
                        help="gateway (default) or experimental native hooks; native hook failures can fail open")
    parser.add_argument("--codex-path", help="installed Codex executable or official npm shim")
    parser.add_argument("--check", action="store_true", help="read-only native CLI/login and supervisor metadata checks; no inference")
    parser.add_argument("--state-dir", default=str(default_state_dir()), help="operator-owned root for guarded conversations")
    parser.add_argument("--firewall-session", help="existing firewall session, paired with native resume <id>")
    parser.add_argument("--rules", help="operator permissions JSON; live reloaded")
    parser.add_argument("--policy", help="operator policy Markdown; live reloaded")
    parser.add_argument("--supervisor-url", help="Ollama URL (or inherited SUPERVISOR_URL)")
    parser.add_argument("--supervisor-model", help="local reviewer tag; coding model remains Codex's choice")
    actual = list(argv)
    split = actual.index("--") if "--" in actual else len(actual)
    args = parser.parse_args(actual[:split])
    native_args = actual[split + 1:]
    try:
        command, env = command_for(args.codex_path), dict(os.environ)
        if args.firewall == "off" and not args.check:
            print("Firewall OFF: launching existing Codex with original arguments and environment.", file=sys.stderr)
            return subprocess.call(command + native_args, env=env)
        validate_args(native_args)
        info = native_info(command, env)
        print(f"Codex: {command[-1]} ({info['version']}); native login={info['login']}", file=sys.stderr)
        if args.check:
            if args.integration == "hooks":
                print("Experimental native hooks: callback crashes/timeouts can fail open; gateway remains default.")
            else:
                print("Gateway: " + UPSTREAM + "; native --no-daemon=" + str(info["no_daemon"]))
            # Only metadata; this does not load the model or generate a response.
            import asyncio
            from ...supervisor import OllamaSupervisor
            async def check_reviewer():
                async with httpx.AsyncClient() as client:
                    reviewer = OllamaSupervisor(client, args.supervisor_url or env.get("SUPERVISOR_URL", "http://127.0.0.1:11434"),
                                                args.supervisor_model or env.get("SUPERVISOR_MODEL", "gemma4:e4b"), 30)
                    await reviewer.context_counter()
                    return reviewer.deployment.get("verified", False)
            verified = asyncio.run(check_reviewer())
            print("Reviewer: " + ("validated metadata; raw >0.95, calibration OFF" if verified else "unverified/unavailable; unmatched calls require human approval"))
            print("Execution coverage is not verified by --check; native callbacks/traffic require a live check.")
            supported = args.integration != "hooks" or info["version"] == "codex-cli 0.166.0"
            return 0 if supported and info["no_daemon"] and info["login"] == "chatgpt" else 1
        if not info["no_daemon"]:
            raise FirewallError("This Codex CLI lacks --no-daemon; invocation-only isolation is unsupported.")
        if info["login"] != "chatgpt":
            raise FirewallError("Sign in to this Codex CLI with ChatGPT first (codex login). No API-key fallback is used.")
        if args.integration == "hooks":
            if info["version"] != "codex-cli 0.166.0":
                raise FirewallError("Native hook pilot is currently validated only against Codex 0.166.0.")
            from .hook_launcher import launch_hooks
            return launch_hooks(command, args, native_args, env)
        return launch_guarded(command, args, native_args, env)
    except KeyboardInterrupt:
        return 130
    except (FirewallError, OSError, ValueError, httpx.HTTPError) as exc:
        # Deliberately omit lower-level exception strings that can contain secrets.
        message = str(exc) if isinstance(exc, FirewallError) else type(exc).__name__ + ": launch failed; no direct fallback."
        print("Firewall: " + message, file=sys.stderr)
        return 1
