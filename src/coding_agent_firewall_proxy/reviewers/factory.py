"""Operator-selected reviewer configuration and credential references, never key storage."""

import io
import os
from pathlib import Path
import re

from dotenv import dotenv_values

from ..config import positive_float_from_env
from ..contracts import PASS_THRESHOLD, REVIEW_TIMEOUT_SECONDS, FirewallError, input_token_limit, pass_gate
from ..rules import read_small
from ..supervisor import OllamaSupervisor
from .hosted import HostedSupervisor, PROVIDERS
from .advisory import CompatibilityError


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
    "region",
    "format",
    "credential_ref",
    "approval_mode",
    "pass_gate",
    "context_limit",
)
KEY_ENVIRONMENTS = {
    "mistral": "MISTRAL_API_KEY",
    "bedrock": "AMAZON_BEDROCK_API_KEY",
    "openai-compatible": "SUPERVISOR_API_KEY",
}


def add_arguments(parser):
    parser.add_argument(
        "--supervisor-provider",
        choices=PROVIDERS,
        help="explicit hosted selection permits sending review context to that provider",
    )
    parser.add_argument(
        "--supervisor-env-file",
        help="explicit trusted operator dotenv file for the reviewer key; not passed to the coding model",
    )
    parser.add_argument("--supervisor-key-env", help="reviewer key environment-variable name, never the key itself")
    parser.add_argument("--supervisor-region", help="Bedrock region (default us-east-1)")
    parser.add_argument(
        "--supervisor-format",
        choices=("json_schema", "json_object", "text"),
        help="hosted output mode; no automatic format retries",
    )
    parser.add_argument(
        "--supervisor-credential-ref", help="OS credential reference created by setup; never an API key"
    )
    parser.add_argument(
        "--supervisor-approval-mode",
        choices=("ask", "auto"),
        help="ask after every model review, or release PASS above the pass gate when response data is available; standing rules still apply",
    )
    parser.add_argument(
        "--supervisor-pass-gate",
        help="automatic approval gate: PASS must score strictly above it (0.5 up to 1, default 0.92)",
    )
    parser.add_argument(
        "--supervisor-context-limit",
        help="reviewer input limit in tokens, such as 48k (default 49152); a fuller session is refused, never cut",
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
            if changed and field in ("env_file", "key_env", "format", "credential_ref", "region"):
                value = env.get("SUPERVISOR_" + field.upper(), "") if env.get("SUPERVISOR_PROVIDER") == provider else ""
            else:
                value = previous.get(key, env.get("SUPERVISOR_" + field.upper(), ""))
        if field == "env_file" and value:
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
            "http://127.0.0.1:11434" if field == "url" else "gemma4:e4b" if provider == "ollama" else ""
        )
    return result


def environment_settings(env=None):
    env = os.environ if env is None else env
    return {
        "supervisor_" + name: env.get("SUPERVISOR_" + name.upper(), "")
        for name in (*EXTRA_FIELDS, "url", "model", "calibration")
    }


def key_reader(config, provider, env):
    if config.get("supervisor_credential_ref"):
        from ..credentials import read

        return lambda: read(config)
    default = KEY_ENVIRONMENTS[provider]
    name = config.get("supervisor_key_env") or default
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
        if not value and provider == "bedrock" and name == default:
            value = (
                values["AWS_BEARER_TOKEN_BEDROCK"]
                if "AWS_BEARER_TOKEN_BEDROCK" in values
                else env.get("AWS_BEARER_TOKEN_BEDROCK")
            )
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
            "status_reason": self.reviewer.deployment.get("status_reason", "")
            + " Operator settings require confirmation after model review.",
        }

    async def review(self, messages):
        from dataclasses import replace

        result = await self.reviewer.review(messages)
        note = "Operator settings require confirmation after model review."
        return replace(
            result, auto_approval_eligible=False, approval_note=" ".join(filter(None, (result.approval_note, note)))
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


def create_reviewer(client, config=None, *, env=None):
    env = os.environ if env is None else env
    config = environment_settings(env) if config is None else config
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
    if gate != PASS_THRESHOLD:
        reviewer = GatedReviewer(reviewer, gate)
    return ConfirmedReviewer(reviewer) if mode == "ask" else reviewer


def _create_reviewer(client, config=None, *, env=None):
    env = os.environ if env is None else env
    config = environment_settings(env) if config is None else config
    provider = config.get("supervisor_provider") or "ollama"
    if provider not in PROVIDERS:
        raise CompatibilityError("Unsupported reviewer provider.")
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
        return OllamaSupervisor(
            client,
            config.get("supervisor_url") or "http://127.0.0.1:11434",
            model or "gemma4:e4b",
            timeout,
            calibration_path=Path(calibration) if calibration else None,
            input_token_limit=limit,
        )
    if calibration:
        raise CompatibilityError("Hosted reviewers cannot use a local Gemma calibration profile.")
    return HostedSupervisor(
        client,
        provider=provider,
        model=model,
        url=config.get("supervisor_url"),
        region=config.get("supervisor_region") or "us-east-1",
        timeout=timeout,
        key_reader=key_reader(config, provider, env),
        output_format=config.get("supervisor_format"),
        input_token_limit=limit,
        request_scores=(config.get("supervisor_approval_mode") or "auto") == "auto",
    )
