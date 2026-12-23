"""Operator-owned settings shared by onboarding and every launch path."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile

from .contracts import FirewallError, input_token_limit, loads, pass_gate
from .rules import read_small


REVIEW_FIELDS = (
    "provider",
    "url",
    "model",
    "env_file",
    "key_env",
    "format",
    "credential_ref",
    "approval_mode",
    "pass_gate",
    "context_limit",
    "calibration",
    "trust_unscored",
    "mcp_tools",
    "thinking",
)
# Operator choices that do not depend on the reviewer destination survive a provider switch.
KEPT_ON_PROVIDER_CHANGE = (
    "supervisor_approval_mode",
    "supervisor_pass_gate",
    "supervisor_context_limit",
    "supervisor_mcp_tools",
)
FIELDS = {
    "rules": "FIREWALL_RULES",
    "policy": "FIREWALL_POLICY",
    **{"supervisor_" + field: "SUPERVISOR_" + field.upper() for field in REVIEW_FIELDS},
}


def config_directory():
    if os.getenv("CODING_AGENT_FIREWALL_CONFIG_DIR"):
        return Path(os.environ["CODING_AGENT_FIREWALL_CONFIG_DIR"]).expanduser().resolve()
    if sys.platform == "win32":
        return Path(os.getenv("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "CodingAgentFirewall" / "config"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "CodingAgentFirewall" / "config"
    return Path(os.getenv("XDG_CONFIG_HOME", Path.home() / ".config")) / "coding-agent-firewall"


def upgraded(data):
    """Settings saved by 0.1.0: Mistral and Bedrock are now addresses of the one OpenAI-compatible option."""
    if not isinstance(data, dict):
        return data
    data = dict(data)
    region = data.pop("supervisor_region", "") or "us-east-1"
    old = {
        "mistral": ("https://api.mistral.ai/v1", "MISTRAL_API_KEY", "json_schema"),
        "bedrock": (f"https://bedrock-mantle.{region}.api.aws/v1", "AMAZON_BEDROCK_API_KEY", "json_object"),
    }.get(data.get("supervisor_provider"))
    if old:
        address, key_env, output_format = old
        data["supervisor_provider"] = "openai-compatible"
        data["supervisor_url"] = data.get("supervisor_url") or address
        data["supervisor_format"] = data.get("supervisor_format") or output_format
        # A key in the OS store was saved under the old option's name; it has to be entered again.
        data["supervisor_credential_ref"] = ""
        data["supervisor_key_env"] = data.get("supervisor_key_env") or key_env
    return data


def load_settings():
    path = config_directory() / "settings.json"
    if not path.exists():
        return {}
    data = upgraded(loads(read_small(path, label="saved firewall settings")))
    validate_settings(data)
    return data


def validate_settings(data):
    if (
        not isinstance(data, dict)
        or data.get("version") != 1
        or type(data.get("version")) is not int
        or set(data) - {"version", "harnesses", "claude_path", "codex_path", "opencode_path", *FIELDS}
    ):
        raise FirewallError(
            "Invalid saved settings. Repair or move the operator settings.json file before running setup."
        )
    if any(not isinstance(value, str) for key, value in data.items() if key not in {"version", "harnesses"}):
        raise FirewallError("Saved settings require string values.")
    harnesses = data.get("harnesses", [])
    if not isinstance(harnesses, list) or any(h not in ("claude", "codex", "opencode") for h in harnesses):
        raise FirewallError("Invalid saved harness selection.")
    for key in ("rules", "policy", "supervisor_env_file", "claude_path", "codex_path", "opencode_path"):
        if data.get(key) and not Path(data[key]).is_absolute():
            raise FirewallError("Saved file paths must be absolute.")
    if data.get("supervisor_approval_mode", "auto") not in ("ask", "auto"):
        raise FirewallError("Approval mode must be ask or auto.")
    if data.get("supervisor_mcp_tools", "") not in ("", "ask", "model"):
        raise FirewallError("The choice for MCP tools must be ask or model.")
    if data.get("supervisor_thinking", "") not in ("", "low"):
        raise FirewallError("The setting for models that think first must be low or empty.")
    input_token_limit(data.get("supervisor_context_limit"))
    pass_gate(data.get("supervisor_pass_gate"))


def atomic_write(path, content):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".firewall-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def save_settings(data):
    validate_settings(data)
    atomic_write(config_directory() / "settings.json", json.dumps(data, indent=2) + "\n")


def is_online(config):
    """Whether an online service checks the actions, so that the session leaves this computer."""
    return (config.get("supervisor_provider") or "ollama") not in ("ollama", "none")


def trust_binding(config):
    """The one address and model that a decision to trust answers without a score is about."""
    return f"{(config.get('supervisor_url') or '').rstrip('/')} {config.get('supervisor_model') or ''}"


def trusts_unscored(config):
    """Whether a yes without a score is enough. The decision ends when the model or its address changes."""
    chosen = config.get("supervisor_trust_unscored")
    return bool(chosen) and config.get("supervisor_provider") != "none" and chosen == trust_binding(config)


def when_it_asks(config):
    """When the user is asked, in the same words on every screen."""
    if config.get("supervisor_provider") == "none":
        return "about everything your rules do not decide"
    if config.get("supervisor_approval_mode") == "ask":
        return "about every action the model checks"
    if trusts_unscored(config):
        return "when the model says no or gives no clear answer. Its yes is enough, without a score"
    return f"when the model says no, gives no score, or its score is {pass_gate(config.get('supervisor_pass_gate')):g} or lower"


def _comparable(field, value):
    if field == "supervisor_context_limit":
        return input_token_limit(value)
    if field == "supervisor_pass_gate":
        return pass_gate(value)
    return value or ""


def launch_defaults(args, previous=None, *, env=None):
    """Resolve explicit flags > session snapshot > process environment > user defaults.

    Never consult workspace files. A provider change resets destination-specific
    model, credential and calibration choices before filling missing fields.
    ``args.newer_settings`` lists what a resumed session keeps although the user's choice is different now.
    """
    env = os.environ if env is None else env
    saved = load_settings()
    previous = previous or {}
    baseline = {**saved, **previous}
    provider = (
        getattr(args, "supervisor_provider", None)
        or previous.get("supervisor_provider")
        or env.get("SUPERVISOR_PROVIDER")
        or saved.get("supervisor_provider", "ollama")
    )
    changed = provider != baseline.get("supervisor_provider", "ollama")
    args.newer_settings = {}
    for field, variable in FIELDS.items():
        if getattr(args, field, None) is not None:
            continue
        if field in previous and not (
            changed and field.startswith("supervisor_") and field not in KEPT_ON_PROVIDER_CHANGE
        ):
            value = previous[field]
            now = env.get(variable, saved.get(field))
            if saved and now is not None and _comparable(field, now) != _comparable(field, value):
                args.newer_settings[field] = now
        elif variable in env:
            value = env[variable]
        elif (
            changed
            and field.startswith("supervisor_")
            and field not in ("supervisor_provider", *KEPT_ON_PROVIDER_CHANGE)
        ):
            value = ""
        else:
            value = baseline.get(field)
        if value is not None:
            setattr(args, field, value)
    if env.get("SUPERVISOR_APPROVAL_MODE", saved.get("supervisor_approval_mode")) == "ask":
        args.newer_settings.pop("supervisor_pass_gate", None)  # Not used when every checked action asks.
    # An explicit credential environment/file override takes precedence over a
    # saved OS credential, and an endpoint override cannot redirect that secret.
    if getattr(args, "supervisor_key_env", None) or getattr(args, "supervisor_env_file", None):
        args.supervisor_credential_ref = ""
    for field in ("claude_path", "codex_path", "opencode_path"):
        if hasattr(args, field) and getattr(args, field) is None and saved.get(field):
            setattr(args, field, saved[field])
    return args


# Measured on realistic Claude Code sessions: the reviewer record costs about 470 tokens per
# tool call (arguments and outcomes; results are only hashed) plus about 900 fixed tokens.
TOKENS_PER_TOOL_CALL = 470
FIXED_REVIEW_TOKENS = 900


def tool_calls_for(limit):
    """Approximate tool calls a reviewer input limit holds, rounded to tens."""
    return int(max(0, round((limit - FIXED_REVIEW_TOKENS) / TOKENS_PER_TOOL_CALL, -1)))


def gpu_gigabytes(limit):
    """Graphics memory a Gemma 4 E4B reviewer uses: weights plus 16 KiB of attention cache per token."""
    return 3.15 + limit * 16 / 1024 / 1024
