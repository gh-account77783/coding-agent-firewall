"""Native Codex hook integration with documented native failure limitations."""

from pathlib import Path
import re
import sys
import shlex
import time
import uuid

from .hooks import hook_environment, hook_overrides
from ..components.messages import ended, kept_settings, started
from ..components.native_hooks import CODEX
from ..components.records import remember_root
from ..components.session_summary import closing_lines
from ... import model_memory
from ...contracts import REVIEW_TIMEOUT_SECONDS, FirewallError
from ...rules import Policy
from ...state import Store


def _override_value(args, index):
    """The `key=value` text of a native -c/--config override at args[index], else ""."""
    arg = args[index]
    return (
        args[index + 1]
        if arg in {"-c", "--config"} and index + 1 < len(args)
        else arg.split("=", 1)[1]
        if arg.startswith("--config=")
        else arg[2:]
        if arg.startswith("-c") and arg != "-c"
        else ""
    )


def _override_key(value):
    key = value.split("=", 1)[0].strip().replace('"', "").replace("'", "")
    return re.sub(r"\s*\.\s*", ".", key)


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
        key = _override_key(_override_value(args, index))
        if (
            key == "hooks"
            or key.startswith("hooks.")
            or key in {"features", "features.hooks", "allow_managed_hooks_only", "mcp_servers"}
            or key == "mcp_servers.coding_agent_firewall"
            or key.startswith("mcp_servers.coding_agent_firewall.")
        ):
            raise FirewallError("A native hook override conflicts with the firewall configuration.")


def _toml(text):
    try:
        import tomllib
    except ImportError:  # Python 3.10: display falls back to "your setting".
        return None
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return None


def approval_routing(native_args, env):
    """Display-only view of the user's own Codex approval routing.

    The firewall no longer overrides approvals_reviewer. Its own confirmation is
    a form elicitation with a non-empty schema and no approval metadata, which
    Codex auto-review does not take over, so it always reaches the human. This
    reads config.toml, a --profile overlay and -c overrides; organization-managed
    requirements are not visible here. Returns banner lines.
    """
    home = Path(env.get("CODEX_HOME") or Path.home() / ".codex")
    layers = []
    profile = None
    for index, arg in enumerate(native_args):
        if arg == "--":
            break
        if arg in {"-p", "--profile"} and index + 1 < len(native_args):
            profile = native_args[index + 1]
        elif arg.startswith("--profile="):
            profile = arg.split("=", 1)[1]
    for path in [home / "config.toml"] + ([home / f"{profile}.config.toml"] if profile else []):
        try:
            data = _toml(path.read_text(encoding="utf-8"))
        except OSError:
            continue
        if data is None:
            return ["Codex native approvals use your own approvals_reviewer setting."]
        layers.append(data)
    for index, arg in enumerate(native_args):
        if arg == "--":
            break
        value = _override_value(native_args, index)
        key = _override_key(value)
        if key in {"approvals_reviewer", "approval_policy", "approval_policy.granular.mcp_elicitations"}:
            if "=" not in value:
                return ["Codex native approvals use your own approvals_reviewer setting."]
            raw = value.split("=", 1)[1].strip()
            data = _toml("value = " + raw)
            # Like Codex, a -c value that is not valid TOML is a plain string
            # (PowerShell 5.1 strips inner quotes: approvals_reviewer=auto_review).
            node = data["value"] if data is not None else raw
            for part in reversed(key.split(".")):
                node = {part: node}
            layers.append(node)
    reviewer, elicitations = "user", True
    for layer in layers:
        reviewer = layer.get("approvals_reviewer", reviewer)
        policy = layer.get("approval_policy")
        if isinstance(policy, dict):
            granular = policy.get("granular")
            if isinstance(granular, dict) and "mcp_elicitations" in granular:
                elicitations = granular["mcp_elicitations"] is not False
        elif policy is not None:
            elicitations = True
    lines = [
        f"Codex native approvals follow your setting (approvals_reviewer={reviewer}); "
        "firewall approval forms always come to you."
    ]
    if not elicitations:
        lines.append(
            "Warning: your approval_policy rejects MCP forms (granular mcp_elicitations=false), "
            "so every action the firewall asks you about will be denied."
        )
    return lines


def launch_hooks(command, args, native_args, env):
    from .launcher import run_lock, save_manifest, session_directory, settings_for
    from ..components.launching import begin_launch, finish_launch, run_native, state_option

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
    from ...reviewers.factory import create_reviewer, extra_settings, key_variable

    reviewer_settings = extra_settings(args, manifest.get("reviewer", {}), env)
    manifest.update(
        integration="hooks", approval_transport="mcp_elicitation", settings=settings, reviewer=reviewer_settings
    )
    begin_launch(directory)
    with run_lock(directory):
        config = {
            "version": 1,
            "launch": uuid.uuid4().hex,  # What the user allows for a session ends with it.
            "directory": str(directory),
            "session": name,
            "workspace": manifest["workspace"],
            "rules": settings["FIREWALL_RULES"],
            "policy": settings["FIREWALL_POLICY"],
            "supervisor_url": settings["SUPERVISOR_URL"],
            "supervisor_model": settings["SUPERVISOR_MODEL"],
            "review_timeout": REVIEW_TIMEOUT_SECONDS,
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
        overrides = hook_overrides(path, key_variable(config))
        store = Store(directory / "sessions.sqlite3")
        try:
            if store.selected != name:
                store.select(name, create=True)
        finally:
            store.close()
        save_manifest(directory, manifest)
        remember_root(directory.parent, "codex")
        started(
            config,
            CODEX.status_hint + state_option(directory.parent, "codex"),
            *approval_routing(native_args, env)[1:],
            *kept_settings(args),
            untrusted="Before you ask for any work, type /hooks in Codex and make sure all of the firewall's hooks are trusted. "
            "Until then Codex runs everything without a check. It remembers this until an update of the firewall.",
        )
        began = time.time()
        try:
            # No model-provider/base-URL/authentication override. Native login,
            # network transport and sandbox stay owned by the installed CLI.
            with model_memory.holding(config):
                return run_native(
                    command + ["--no-daemon", "-c", 'web_search="disabled"'] + overrides + native_args,
                    env=hook_environment(path, env),
                    directory=directory,
                )
        finally:
            observed, journals, directory, manifest = finish_launch(directory, name, manifest)
            resume = None
            if manifest.get("native_session"):
                quote = (lambda value: "'" + value.replace("'", "''") + "'") if sys.platform == "win32" else shlex.quote
                from .launcher import default_state_dir

                from ...settings import load_settings

                path = getattr(args, "codex_path", None)
                extra = " --codex-path " + quote(path) if path and path != load_settings().get("codex_path") else ""
                if directory.parent != default_state_dir().resolve():
                    extra += " --state-dir " + quote(str(directory.parent))
                resume = f"coding-agent-firewall codex{extra} resume {quote(manifest['native_session'])}"
            unseen = "It saw no message from you. If you did work in it, its hooks were not trusted: check /hooks."
            said = closing_lines(journals, began)
            ended(directory, resume, *([] if observed else [unseen]), *said)
