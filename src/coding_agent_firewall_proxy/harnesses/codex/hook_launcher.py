"""Native Codex hook integration with documented native failure limitations."""

from pathlib import Path
import re
import subprocess
import sys
import shlex

from .hooks import hook_overrides
from ...contracts import FirewallError
from ...rules import Policy
from ...state import Store


def validate_hook_args(args):
    from .launcher import validate_args

    validate_args(args)
    for index, arg in enumerate(args):
        if arg == "--":
            break
        if arg == "--dangerously-bypass-hook-trust":
            raise FirewallError("Review firewall hooks in native /hooks; the launcher does not bypass hook trust.")
        if (arg == "--disable" and index + 1 < len(args) and args[index + 1] == "hooks") or arg == "--disable=hooks":
            raise FirewallError("The firewall cannot run with hooks disabled.")
        value = (
            args[index + 1]
            if arg in {"-c", "--config"} and index + 1 < len(args)
            else arg.split("=", 1)[1]
            if arg.startswith("--config=")
            else arg[2:]
            if arg.startswith("-c") and arg != "-c"
            else ""
        )
        key = value.split("=", 1)[0].strip().replace('"', "").replace("'", "")
        key = re.sub(r"\s*\.\s*", ".", key)
        if (
            key == "hooks"
            or key.startswith("hooks.")
            or key in {"features", "features.hooks", "allow_managed_hooks_only", "approvals_reviewer", "mcp_servers"}
            or key == "mcp_servers.coding_agent_firewall"
            or key.startswith("mcp_servers.coding_agent_firewall.")
        ):
            raise FirewallError("A native hook override conflicts with the firewall configuration.")


def launch_hooks(command, args, native_args, env):
    from .launcher import run_lock, save_manifest, session_directory, settings_for, stop_owned

    validate_hook_args(native_args)
    name, directory, manifest = session_directory(
        Path(args.state_dir).expanduser().resolve(), args.firewall_session, native_args
    )
    if manifest.get("native_session") and manifest.get("integration") != "hooks":
        raise FirewallError(
            "This conversation belongs to the retired gateway. Start a new native-hook conversation; the old journal is preserved."
        )
    settings = settings_for(args, manifest, env)
    Policy.load(
        Path(settings["FIREWALL_RULES"]) if settings["FIREWALL_RULES"] else None,
        Path(settings["FIREWALL_POLICY"]) if settings["FIREWALL_POLICY"] else None,
    )
    from ...reviewers.factory import create_reviewer, extra_settings

    reviewer_settings = extra_settings(args, manifest.get("reviewer", {}), env)
    manifest.update(
        integration="hooks", approval_transport="mcp_elicitation", settings=settings, reviewer=reviewer_settings
    )
    with run_lock(directory):
        config = {
            "version": 1,
            "directory": str(directory),
            "session": name,
            "workspace": manifest["workspace"],
            "rules": settings["FIREWALL_RULES"],
            "policy": settings["FIREWALL_POLICY"],
            "supervisor_url": settings["SUPERVISOR_URL"] or "http://127.0.0.1:11434",
            "supervisor_model": settings["SUPERVISOR_MODEL"] or "gemma4:e4b",
            "review_timeout": 120,
            "approval_timeout": None,
            **reviewer_settings,
        }
        create_reviewer(None, config)  # Static configuration validation only.
        # Use the same atomic writer/permissions as the launch manifest.
        import json

        path = directory / "hook-config.json"
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(config, indent=2), encoding="utf-8")
        if sys.platform != "win32":
            temporary.chmod(0o600)
        temporary.replace(path)
        overrides = hook_overrides(path)
        store = Store(directory / "sessions.sqlite3")
        try:
            if store.selected != name:
                store.select(name, create=True)
        finally:
            store.close()
        save_manifest(directory, manifest)
        if config.get("supervisor_provider") not in ("", "ollama"):
            print(
                "Hosted reviewer selected: policy, session history and exact tool arguments leave this PC; automatic review requires usable PASS/BLOCK probabilities and operator auto mode.",
                file=sys.stderr,
            )
        print(
            "Firewall ON: native Codex hooks. Known limitation: callback crashes/timeouts/malformed output can let tools run without review.",
            file=sys.stderr,
        )
        print(
            "Review and trust these callbacks in Codex /hooks before requesting work. No hook-trust bypass is used.",
            file=sys.stderr,
        )
        print(
            "Firewall approvals appear as native forms in this Codex terminal; select Deny or Approve once. Chat Y/N is not an approval.",
            file=sys.stderr,
        )
        print("Approvals wait until you answer (up to about 24 hours, then they are denied).", file=sys.stderr)
        from ..components.messages import SUBAGENT_NOTICE

        print(SUBAGENT_NOTICE, file=sys.stderr)
        print(
            "This launch routes native approvals to you (approvals_reviewer=user); saved settings and sandbox permissions are unchanged.",
            file=sys.stderr,
        )
        print(f"Read-only activity config: {path}", file=sys.stderr)
        print(
            "Backend activity: coding-agent-firewall codex hooks status --watch (add the same --state-dir if customized).",
            file=sys.stderr,
        )
        native = None
        try:
            # No model-provider/base-URL/authentication override. Native login,
            # network transport and sandbox stay owned by the installed CLI.
            native = subprocess.Popen(
                command + ["--no-daemon", "-c", 'web_search="disabled"'] + overrides + native_args, env=env
            )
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
            store = Store(directory / "sessions.sqlite3")
            try:
                with store.transaction():
                    bindings = [e["data"] for e in store.history(name) if e["kind"] == "harness_binding"]
                    if bindings:
                        manifest["native_session"] = bindings[0]["native_session"]
                    pending = store.pending(name)
                    if pending:
                        store.event(name, "canceled", {"batch": pending["id"], "reason": "hook launcher ended"})
                        store.set_pending(name, None)
                observed = any(e["kind"] == "user" for e in store.history(name))
            finally:
                store.close()
            save_manifest(directory, manifest)
            print(
                f"Hook state: {directory}; user callback observed={observed}. This is not complete boundary verification.",
                file=sys.stderr,
            )
            if manifest.get("native_session"):
                quote = (lambda value: "'" + value.replace("'", "''") + "'") if sys.platform == "win32" else shlex.quote
                from .launcher import default_state_dir

                extra = " --codex-path " + quote(args.codex_path) if getattr(args, "codex_path", None) else ""
                if directory.parent != default_state_dir().resolve():
                    extra += " --state-dir " + quote(str(directory.parent))
                print(
                    f"Guarded resume: coding-agent-firewall codex{extra} resume {quote(manifest['native_session'])}",
                    file=sys.stderr,
                )
