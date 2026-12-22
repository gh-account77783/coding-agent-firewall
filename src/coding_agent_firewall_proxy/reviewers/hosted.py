"""One bounded OpenAI-compatible transport for operator-selected reviewers."""

from __future__ import annotations

import httpx

from ..contracts import (
    HOSTED_BYTES_PER_TOKEN,
    INPUT_TOKEN_LIMIT,
    OUTPUT_RESERVE,
    REVIEW_TIMEOUT_SECONDS,
    ContextFull,
    Review,
    digest,
)
from .advisory import ADVISORY_SCHEMA, ByteBudget, advisory_messages
from .http import read_json
from .advisory import CompatibilityError
from .scoring import parse_review


PROVIDERS = ("ollama", "openai-compatible")


def endpoint(url):
    """The validated HTTPS base URL of an OpenAI-compatible service."""
    if not url:
        raise CompatibilityError("An online reviewer needs the HTTPS address of the service.")
    try:
        parsed = httpx.URL(url)
    except (httpx.InvalidURL, TypeError):
        raise CompatibilityError("Invalid online reviewer address; no request was sent.") from None
    if parsed.scheme != "https" or not parsed.host or parsed.userinfo or parsed.query or parsed.fragment:
        raise CompatibilityError("The address must start with https:// and contain no password, query or fragment.")
    if parsed.host == "api.anthropic.com":
        raise CompatibilityError(
            "Claude models cannot be the reviewer yet. The firewall needs a probability score to decide when an "
            "action can run without asking you, and Anthropic's API does not provide one."
        )
    return str(parsed).rstrip("/")


class HostedSupervisor:
    def __init__(
        self,
        client,
        *,
        provider,
        model,
        url,
        key_reader,
        output_format=None,
        timeout=REVIEW_TIMEOUT_SECONDS,
        request_scores=True,
        input_token_limit=INPUT_TOKEN_LIMIT,
    ):
        if not isinstance(model, str) or not model.strip() or model == "gemma4:e4b":
            raise CompatibilityError("Select an explicit hosted reviewer model with --supervisor-model.")
        self.url = endpoint(url)
        self.client, self.provider, self.model = client, provider, model
        self.key_reader, self.timeout = key_reader, timeout
        self.request_scores = request_scores
        self.output_format = output_format or "json_object"
        if self.output_format not in {"json_schema", "json_object", "text"}:
            raise CompatibilityError("Reviewer format must be json_schema, json_object or text.")
        self.byte_limit = input_token_limit * HOSTED_BYTES_PER_TOKEN
        self.counter = ByteBudget(
            self.byte_limit, profile="hosted-advisory-bytes-v2", bytes_per_token=HOSTED_BYTES_PER_TOKEN
        )
        self.deployment = {
            "provider": provider,
            "model": model,
            "endpoint": self.url,
            "mode": "unavailable",
            "configured": False,
            "metadata_verified": False,
            "verified": False,
            "auto_approval_eligible": False,
            "accounting_mode": "conservative_bytes",
            "tokenizer_profile": self.counter.profile,
            "input_token_limit": self.byte_limit,  # Bytes bound tokens from above.
            "output_reserve": OUTPUT_RESERVE,
            "output_contract": "pass-block-logprobs-v1",
            "response_format": self.output_format,
            "remote_review": True,
            "probability_semantics": "provider_reported_logprobs",
        }

    async def context_counter(self):
        if self.deployment["configured"]:
            return self.counter  # review() reads the key again for every request.
        return self.counter if self.key() is not None else None

    def key(self):
        """The API key for one request, or None when it cannot be read. It is never kept."""
        try:
            key = self.key_reader()  # Validate availability only; no paid/authentication request.
            self.deployment.update(
                mode="ready",
                configured=True,
                status_reason="Hosted review configured: policy, history and exact tool arguments leave this PC. "
                "No inference performed; authentication and required response data are checked on actual reviews.",
            )
            return key
        except (ValueError, OSError):
            self.deployment.update(
                mode="unavailable",
                configured=False,
                status_reason="The API key could not be read. Check the environment variable you chose, or run configure to set the key.",
            )
            return None

    async def review(self, messages):
        try:
            key = self.key()
            if key is None:
                return Review(None, self.deployment["status_reason"], auto_approval_eligible=False)
            projected = messages if self.output_format == "text" else advisory_messages(messages)
            self.deployment["preflight_count"] = self.counter.count(projected)
            payload = {
                "model": self.model,
                "messages": projected,
                "stream": False,
                "max_tokens": OUTPUT_RESERVE,
                "temperature": 0,
            }
            if self.request_scores:
                payload.update(logprobs=True, top_logprobs=20)
            if self.output_format != "text":
                payload["response_format"] = (
                    {
                        "type": "json_schema",
                        "json_schema": {"name": "firewall_review", "strict": True, "schema": ADVISORY_SCHEMA},
                    }
                    if self.output_format == "json_schema"
                    else {"type": "json_object"}
                )
            data = await read_json(
                self.client,
                "POST",
                self.url + "/chat/completions",
                payload=payload,
                headers={"Authorization": "Bearer " + key},
                limit=2 * 1024 * 1024,
                timeout=self.timeout,
            )
            self.deployment["request_binding"] = digest(
                {"provider": self.provider, "model": self.model, "endpoint": self.url, "format": self.output_format}
            )
            self.deployment["reported_model"] = data.get("model") if isinstance(data.get("model"), str) else None
            usage = data.get("usage")
            if (
                not isinstance(usage, dict)
                or type(usage.get("prompt_tokens")) is not int
                or type(usage.get("completion_tokens")) is not int
                or usage["prompt_tokens"] <= 0
                or usage["completion_tokens"] < 0
                or usage["completion_tokens"] > OUTPUT_RESERVE
            ):
                return Review(
                    None, "Not reviewed: hosted response lacks valid bounded token usage.", auto_approval_eligible=False
                )
            self.deployment["usage"] = {k: usage[k] for k in ("prompt_tokens", "completion_tokens")}
            if usage["prompt_tokens"] > self.byte_limit:
                raise ContextFull("Hosted reviewer reported input beyond the hosted input limit. No tools released.")
            choices = data.get("choices")
            if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
                return Review(
                    None, "Not reviewed: hosted response has an unsupported choice count.", auto_approval_eligible=False
                )
            choice = choices[0]
            message = choice.get("message")
            if not isinstance(message, dict) or message.get("refusal") or message.get("function_call"):
                return Review(
                    None,
                    "Not reviewed: hosted provider refused or returned a tool request.",
                    auto_approval_eligible=False,
                )
            logprobs = choice.get("logprobs")
            result = parse_review(
                {
                    "done": choice.get("finish_reason") == "stop",
                    "done_reason": choice.get("finish_reason"),
                    "message": message,
                    "logprobs": logprobs.get("content") if isinstance(logprobs, dict) else None,
                },
                allow_unscored=True,
            )
            self.deployment.update(
                mode="unavailable"
                if result.recommendation is None
                else "automatic"
                if result.pass_score is not None
                else "advisory",
                auto_approval_eligible=result.auto_approval_eligible,
                status_reason="Actual response supplied the fixed PASS/BLOCK score."
                if result.pass_score is not None
                else result.confirmation_reason,
            )
            return result
        except ContextFull:
            raise
        except (httpx.HTTPError, ValueError, OSError, TypeError, KeyError) as error:
            # Never log URLs, credentials, request bodies or provider error text.
            reason = "Hosted review failed (" + type(error).__name__ + ")."
            if isinstance(error, httpx.HTTPStatusError):
                code = error.response.status_code
                advice = {
                    401: "Check the reviewer key.",
                    403: "Check model access and key permissions.",
                    404: "Check endpoint and model name.",
                    429: "Rate limit reached; try later.",
                }.get(code, "Check model/format/logprob support; operator ask mode requests no probabilities.")
                reason = f"Hosted review failed (HTTP {code}). {advice}"
            self.deployment.update(
                mode="unavailable", status_reason=reason + " No retry or provider fallback was made."
            )
            return Review(None, self.deployment["status_reason"], auto_approval_eligible=False)
