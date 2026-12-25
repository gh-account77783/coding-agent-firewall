"""Operator-selected reviewer configuration and credential references, never key storage."""

import argparse
import io
import os
from pathlib import Path
import re

from dotenv import dotenv_values

from ..config import positive_float_from_env
from ..contracts import (
    ASK_MODE_NOTE,
    PASS_THRESHOLD,
    REVIEW_TIMEOUT_SECONDS,
    FirewallError,
    input_token_limit,
    pass_gate,
)
from ..rules import read_small
from ..settings import is_online, trusts_unscored
from ..supervisor import OllamaSupervisor
from .hosted import HostedSupervisor, PROVIDERS
from .advisory import CompatibilityError
from .anthropic import ADDRESS as ANTHROPIC_ADDRESS, AnthropicSupervisor
from .rules_only import RulesOnly
from .scoring import MISSING_SCORE


# The fine-tuned firewall reviewer, published on ollama.com and huggingface.co/Gaurav77783/gatepost-e4b.
FINE_TUNED_MODEL = "official77783/gatepost-e4b"
# Measured with Ollama 0.40.19 at the default 48K context (49,664 with output): RTX 4050 laptop GPU,
# and CPU only on a Ryzen 7 8845HS (6.1 GB; about 180 input tokens per second when nothing is cached).
FINE_TUNED_RESOURCES = (
    "Needs about 5.3 GB of disk. At the default 48K context it uses about 4 GB of GPU memory plus about "
    "3 GB of system RAM. Without a GPU it needs about 7 GB of RAM; reviews of a cached session take a few "
    "seconds, but reading a long session from scratch can take minutes, so choose a smaller context limit."
)
SMALL_MODEL_WARNING = (
    "Small models such as gemma4:e2b approved most forbidden test actions automatically; "
    "use gemma4:e4b or larger, or approval mode ask."
)

EXTRA_FIELDS = (
    "provider",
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
DEFAULT_KEY_ENVIRONMENT = "SUPERVISOR_API_KEY"
# Chosen as the variable, this name means: ask for the key at each start and keep it only in that session's environment.
SESSION_KEY = "CODING_AGENT_FIREWALL_SESSION_KEY"


def add_arguments(parser):
    parser.add_argument(
        "--supervisor-provider",
        choices=PROVIDERS,
        help="ollama: a model on this computer; openai-compatible: an online service, which receives the session; "
        "anthropic: Claude models, an online service too; none: no model, you decide about everything your rules leave open",
    )
    parser.add_argument(
        "--supervisor-env-file",
        help="file that holds the API key as NAME=key",
    )
    parser.add_argument("--supervisor-key-env", help="name of the environment variable that holds the API key")
    parser.add_argument(
        "--supervisor-format",
        choices=("json_schema", "json_object", "text"),
        help="answer format of the online service",
    )
    parser.add_argument(
        "--supervisor-thinking",
        choices=("low",),
        help="low: the online model always thinks before it answers; ask it to think little, and for no scores",
    )
    parser.add_argument("--supervisor-credential-ref", help=argparse.SUPPRESS)
    parser.add_argument(
        "--supervisor-approval-mode",
        choices=("ask", "auto"),
        help="auto: confident actions run; ask: you confirm every checked action",
    )
    parser.add_argument(
        "--supervisor-pass-gate",
        help="with auto: an action runs only above this score (0.5 up to 1; 0.92 if not set)",
    )
    parser.add_argument(
        "--supervisor-context-limit",
        help="session size in tokens, from 8k to 128k (48k if not set)",
    )
    parser.add_argument(
        "--supervisor-trust-unscored",
        metavar="'ADDRESS MODEL'",
        help="run what this one model says yes to, although it returns no scores; setup writes this value for you",
    )
    parser.add_argument(
        "--supervisor-mcp-tools",
        choices=("ask", "model"),
        help="tools of MCP servers: ask you about each use, or let the model check them",
    )


def extra_settings(args, previous=None, env=None):
    previous, env = previous or {}, os.environ if env is None else env
    provider = (
        getattr(args, "supervisor_provider", None)
        or previous.get("supervisor_provider")
        or env.get("SUPERVISOR_PROVIDER")
        or "ollama"
    )
    changed = provider != (previous.get("supervisor_provider") or "ollama")
    result = {"supervisor_provider": provider}
    for field in EXTRA_FIELDS[1:]:
        key = "supervisor_" + field
        value = getattr(args, key, None)
        if value is None:
            if changed and field in (
                "env_file",
                "key_env",
                "format",
                "credential_ref",
                "calibration",
                "trust_unscored",
                "thinking",
            ):
                value = env.get("SUPERVISOR_" + field.upper(), "") if env.get("SUPERVISOR_PROVIDER") == provider else ""
            else:
                value = previous.get(key, env.get("SUPERVISOR_" + field.upper(), ""))
        if field in ("env_file", "calibration") and value:
            value = str(Path(value).expanduser().resolve())
        result[key] = value or ""
    return result


def base_settings(args, previous=None, env=None):
    """A provider switch cannot inherit another destination/model or key reference."""
    previous, env = previous or {}, os.environ if env is None else env
    provider = extra_settings(args, previous, env)["supervisor_provider"]
    changed = provider != (previous.get("supervisor_provider") or "ollama")
    result = {}
    for field in ("url", "model"):
        key = "supervisor_" + field
        value = getattr(args, key, None)
        if value is None:
            if changed:
                value = env.get("SUPERVISOR_" + field.upper(), "") if env.get("SUPERVISOR_PROVIDER") == provider else ""
            else:
                value = previous.get(key) or env.get("SUPERVISOR_" + field.upper(), "")
        result[key] = value or (
            ""
            if provider == "none"
            else (ANTHROPIC_ADDRESS if field == "url" else "")
            if provider == "anthropic"
            else "http://127.0.0.1:11434"
            if field == "url"
            else "gemma4:e4b"
            if provider == "ollama"
            else ""
        )
    return result


def environment_settings(env=None):
    env = os.environ if env is None else env
    return {"supervisor_" + name: env.get("SUPERVISOR_" + name.upper(), "") for name in (*EXTRA_FIELDS, "url", "model")}


def key_variable(config):
    """The environment variable an online service's key is read from, or None when no variable is used."""
    if not is_online(config) or config.get("supervisor_credential_ref"):
        return None
    return config.get("supervisor_key_env") or DEFAULT_KEY_ENVIRONMENT


def session_key_missing(config, env):
    """Whether the user types the key at each start and has not done so in this terminal."""
    return (
        key_variable(config) == SESSION_KEY
        and not config.get("supervisor_env_file")
        and not env.get(SESSION_KEY, "").strip()
    )


def key_reader(config, env):
    if config.get("supervisor_credential_ref"):
        from ..credentials import read

        return lambda: read(config)
    name = config.get("supervisor_key_env") or DEFAULT_KEY_ENVIRONMENT
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", name):
        raise CompatibilityError("Reviewer key selection must name an environment variable, not contain a key.")
    path = config.get("supervisor_env_file")

    def read():
        values = (
            dotenv_values(
                stream=io.StringIO(read_small(Path(path), label="reviewer operator secret file")), interpolate=False
            )
            if path
            else {}
        )
        value = values[name] if name in values else env.get(name)
        if not isinstance(value, str) or not value.strip() or "\n" in value or "\r" in value:
            raise CompatibilityError("Selected reviewer credential is missing or invalid.")
        return value

    return read


class ConfirmedReviewer:
    """Preserve model metadata and scores while requiring operator confirmation."""

    def __init__(self, reviewer):
        self.reviewer = reviewer

    def __getattr__(self, name):
        return getattr(self.reviewer, name)

    @property
    def deployment(self):
        return {
            **self.reviewer.deployment,
            "operator_approval_mode": "ask",
            "auto_approval_eligible": False,
            "status_reason": self.reviewer.deployment.get("status_reason", "") + " " + ASK_MODE_NOTE,
        }

    async def review(self, messages):
        from dataclasses import replace

        result = await self.reviewer.review(messages)
        return replace(
            result,
            auto_approval_eligible=False,
            approval_note=" ".join(filter(None, (result.approval_note, ASK_MODE_NOTE))),
        )


class GatedReviewer:
    """Apply the operator's automatic-approval gate to every review and record it."""

    def __init__(self, reviewer, gate):
        self.reviewer, self.gate = reviewer, gate

    def __getattr__(self, name):
        return getattr(self.reviewer, name)

    @property
    def deployment(self):
        return {**self.reviewer.deployment, "pass_gate": self.gate}

    async def review(self, messages):
        from dataclasses import replace

        return replace(await self.reviewer.review(messages), threshold=self.gate)


class TrustingReviewer:
    """The user accepts a yes of this one model without a score. A no, or no clear answer, still asks."""

    def __init__(self, reviewer):
        self.reviewer = reviewer

    def __getattr__(self, name):
        return getattr(self.reviewer, name)

    @property
    def deployment(self):
        return {**self.reviewer.deployment, "trusts_unscored": True}

    async def review(self, messages):
        from dataclasses import replace

        result = await self.reviewer.review(messages)
        if result.recommendation != "PASS" or result.approval_note != MISSING_SCORE:
            return result
        return replace(result, auto_approval_eligible=True, approval_note=None, trusted_unscored=True)


def create_reviewer(client, config=None, *, env=None):
    env = os.environ if env is None else env
    config = environment_settings(env) if config is None else config
    if config.get("supervisor_provider") == "none":
        return RulesOnly()
    mode = config.get("supervisor_approval_mode") or "auto"
    if mode not in ("ask", "auto"):
        raise CompatibilityError("Reviewer approval mode must be ask or auto.")
    try:
        gate = pass_gate(config.get("supervisor_pass_gate"))
    except FirewallError as exc:
        raise CompatibilityError(str(exc)) from None
    if gate != PASS_THRESHOLD and config.get("supervisor_calibration"):
        raise CompatibilityError(
            f"A calibration profile is bound to the {PASS_THRESHOLD} gate; clear the calibration or the custom gate."
        )
    reviewer = _create_reviewer(client, config, env=env)
    if trusts_unscored(config):
        reviewer = TrustingReviewer(reviewer)
    if gate != PASS_THRESHOLD:
        reviewer = GatedReviewer(reviewer, gate)
    return ConfirmedReviewer(reviewer) if mode == "ask" else reviewer


def _create_reviewer(client, config=None, *, env=None):
    env = os.environ if env is None else env
    config = environment_settings(env) if config is None else config
    provider = config.get("supervisor_provider") or "ollama"
    if provider not in PROVIDERS:
        raise CompatibilityError(
            f"The separate {provider!r} reviewer option no longer exists. Run coding-agent-firewall configure, choose "
            "an online service and enter its address; then start a new session."
        )
    timeout = config.get("review_timeout") or positive_float_from_env(
        "SUPERVISOR_TIMEOUT_SECONDS", REVIEW_TIMEOUT_SECONDS
    )
    model = config.get("supervisor_model")
    calibration = config.get("supervisor_calibration")
    try:
        limit = input_token_limit(config.get("supervisor_context_limit"))
    except FirewallError as exc:
        raise CompatibilityError(str(exc)) from None
    if provider == "ollama":
        automatic = (config.get("supervisor_approval_mode") or "auto") == "auto"
        return OllamaSupervisor(
            client,
            config.get("supervisor_url") or "http://127.0.0.1:11434",
            model or "gemma4:e4b",
            timeout,
            calibration_path=Path(calibration) if calibration else None,
            input_token_limit=limit,
            first_word_gate=pass_gate(config.get("supervisor_pass_gate")) if automatic else None,
        )
    if calibration:
        raise CompatibilityError("Hosted reviewers cannot use a local Gemma calibration profile.")
    hosted = AnthropicSupervisor if provider == "anthropic" else HostedSupervisor
    return hosted(
        client,
        provider=provider,
        model=model,
        url=config.get("supervisor_url") or (ANTHROPIC_ADDRESS if provider == "anthropic" else None),
        timeout=timeout,
        key_reader=key_reader(config, env),
        output_format=config.get("supervisor_format"),
        thinking=config.get("supervisor_thinking") or "",
        input_token_limit=limit,
        # Scores are not asked for when nothing would use them: some models refuse a request that wants them.
        request_scores=(config.get("supervisor_approval_mode") or "auto") == "auto" and not trusts_unscored(config),
    )
