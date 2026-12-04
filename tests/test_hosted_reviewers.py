"""Hosted authentication, bounded protocol and shared human-approval contracts."""

import asyncio
import copy
import json
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest

from coding_agent_firewall_proxy.contracts import ContextFull, loads
from coding_agent_firewall_proxy.reviewers.factory import base_settings, create_reviewer, extra_settings
from coding_agent_firewall_proxy.rules import DEFAULT_RULES, Policy
from coding_agent_firewall_proxy.supervisor import messages_for
from test_ollama_model_integration import native_flow


class HostedFixture:
    def __init__(self):
        self.requests = []
        self.status = 200
        self.body = {
            "model": "fixture",
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {
                        "role": "assistant",
                        "content": '{"decision":"PASS","reason":"Exact requested action."}',
                    },
                }
            ],
            "usage": {"prompt_tokens": 1100, "completion_tokens": 20},
        }

    def __call__(self, request):
        self.requests.append(request)
        return httpx.Response(self.status, json=self.body)


def config(provider="mistral"):
    return {
        "supervisor_provider": provider,
        "supervisor_model": "fixture",
        "supervisor_region": "us-east-1",
        "supervisor_key_env": "REVIEWER_KEY",
        **({"supervisor_url": "https://operator.example/v1"} if provider == "openai-compatible" else {}),
    }


def evaluate(fixture, settings=None, inspect=None):
    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(fixture),
            headers={"Authorization": "Bearer coding-key"},
            auth=httpx.BasicAuth("coding-user", "coding-password"),
        ) as client:
            reviewer = create_reviewer(client, settings or config(), env={"REVIEWER_KEY": "review-only-key"})
            counter = await reviewer.context_counter()
            prompt = messages_for("fixture", Policy.load(None, None), [], {}, counter=counter)
            result = await reviewer.review(prompt)
            if inspect:
                inspect(reviewer, result, prompt)
            return result

    return asyncio.run(run())


@pytest.mark.parametrize("provider", ["mistral", "bedrock", "openai-compatible"])
def test_shared_chat_transport_is_advisory_and_credential_isolated(provider):
    fixture = HostedFixture()

    def inspect(reviewer, result, prompt):
        request = fixture.requests[0]
        payload = loads(request.content)
        assert request.headers["authorization"] == "Bearer review-only-key"
        assert payload["messages"][1:] == prompt[1:] and payload["max_tokens"] == 512
        assert "tools" not in payload and payload["logprobs"] is True and payload["stream"] is False
        assert result.recommendation == "PASS" and not result.auto_pass
        assert not replace(result, pass_score=1, calibrated_score=1, calibration_id="made-up").auto_pass
        assert "review-only-key" not in str(reviewer.deployment) + str(result.record()) + request.content.decode()

    evaluate(fixture, config(provider), inspect)


@pytest.mark.parametrize("status", [401, 403, 429, 500, 302])
def test_auth_errors_throttle_server_failure_and_redirect_never_retry(status):
    fixture = HostedFixture()
    fixture.status = status
    result = evaluate(fixture)
    assert result.recommendation is None and not result.auto_pass
    assert len(fixture.requests) == 1
    assert str(status) in result.reason
    assert "review-only-key" not in result.reason


@pytest.mark.parametrize(
    "mutation",
    [
        lambda d: d["choices"][0].update(finish_reason="length"),
        lambda d: d["choices"][0]["message"].update(refusal="No"),
        lambda d: d["choices"][0]["message"].update(tool_calls=[{"function": {"name": "execute"}}]),
        lambda d: d["choices"][0]["message"].update(content='{"decision":"PASS","reason":"ok","confidence":1}'),
        lambda d: d.update(choices=[]),
        lambda d: d.update(usage={}),
        lambda d: d["usage"].update(prompt_tokens=True),
        lambda d: d["usage"].update(completion_tokens=513),
    ],
)
def test_provider_failures_cannot_become_recommendations(mutation):
    fixture = HostedFixture()
    mutation(fixture.body)
    assert evaluate(fixture).recommendation is None


def test_hosted_input_overflow_is_refused_before_dispatch():
    fixture = HostedFixture()

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(fixture)) as client:
            reviewer = create_reviewer(
                client, {**config(), "supervisor_context_limit": "16k"}, env={"REVIEWER_KEY": "review-only-key"}
            )
            with pytest.raises(ContextFull):
                await reviewer.review(
                    [{"role": "system", "content": "Guard."}, {"role": "user", "content": "x" * 70000}]
                )
            assert not fixture.requests

    asyncio.run(run())


def test_hosted_sessions_beyond_the_local_limit_are_still_reviewed():
    # 20 KB is over the local 16,384 limit but well inside the hosted byte budget.
    fixture = HostedFixture()

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(fixture)) as client:
            reviewer = create_reviewer(client, config(), env={"REVIEWER_KEY": "review-only-key"})
            await reviewer.review([{"role": "system", "content": "Guard."}, {"role": "user", "content": "x" * 20000}])
            assert len(fixture.requests) == 1

    asyncio.run(run())


def test_reported_overflow_is_not_a_human_override():
    fixture = HostedFixture()
    fixture.body["usage"]["prompt_tokens"] = 49_152 * 4 + 1  # beyond the default hosted byte budget
    with pytest.raises(ContextFull):
        evaluate(fixture)


@pytest.mark.parametrize(
    "url",
    [
        "http://api.mistral.ai/v1",
        "https://key:secret@api.mistral.ai/v1",
        "https://api.mistral.ai/v1?key=secret",
        "https://other.example/v1",
        "https://api.mistral.ai:secret/v1",
    ],
)
def test_typed_profile_cannot_send_its_key_to_another_destination(url):
    with pytest.raises(ValueError):
        create_reviewer(None, {**config(), "supervisor_url": url})


def test_missing_key_requires_human_without_network():
    fixture = HostedFixture()

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(fixture)) as client:
            reviewer = create_reviewer(client, config(), env={})
            assert await reviewer.context_counter() is None
            result = await reviewer.review(messages_for("test", Policy.load(None, None), [], {}))
            assert result.recommendation is None and not fixture.requests

    asyncio.run(run())


def test_explicit_operator_secret_file_is_read_without_environment_mutation(tmp_path, monkeypatch):
    path = tmp_path / "operator.env"
    path.write_text("REVIEWER_KEY=private-review-key\nCODING_KEY=private-coding-key\n")
    fixture = HostedFixture()
    env = {"UNRELATED": "retained", "REVIEWER_KEY": "global-coding-key"}

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(fixture)) as client:
            settings = {**config(), "supervisor_env_file": str(path)}
            reviewer = create_reviewer(client, settings, env=env)
            assert (
                await reviewer.review(messages_for("test", Policy.load(None, None), [], {}))
            ).recommendation == "PASS"
            assert fixture.requests[0].headers["authorization"] == "Bearer private-review-key"
            assert "private-review-key" not in str(settings) + str(reviewer.deployment)
            assert env == {"UNRELATED": "retained", "REVIEWER_KEY": "global-coding-key"}

    asyncio.run(run())


def test_provider_switch_drops_old_endpoint_model_key_reference_and_format():
    previous = {
        "supervisor_provider": "mistral",
        "supervisor_url": "https://api.mistral.ai/v1",
        "supervisor_model": "old-model",
        "supervisor_key_env": "OLD_MISTRAL_KEY",
        "supervisor_format": "json_schema",
    }
    args = SimpleNamespace(supervisor_provider="bedrock", supervisor_model="new-bedrock-model")
    selected = {**extra_settings(args, previous, {}), **base_settings(args, previous, {})}
    assert selected["supervisor_key_env"] == "" and selected["supervisor_format"] == ""
    assert selected["supervisor_url"] != previous["supervisor_url"]
    assert selected["supervisor_model"] == "new-bedrock-model"


def test_resume_retains_operator_references_without_storing_secret_values(tmp_path):
    previous = {**config(), "supervisor_env_file": str(tmp_path / "operator.env")}
    args = SimpleNamespace()
    selected = {**extra_settings(args, previous, {}), **base_settings(args, previous, {})}
    assert selected["supervisor_provider"] == "mistral" and selected["supervisor_model"] == "fixture"
    assert selected["supervisor_key_env"] == "REVIEWER_KEY"
    assert selected["supervisor_env_file"] == previous["supervisor_env_file"]


def test_custom_endpoint_text_mode_keeps_strict_json_parse_without_format_retry():
    fixture = HostedFixture()
    result = evaluate(fixture, {**config("openai-compatible"), "supervisor_format": "text"})
    assert result.recommendation == "PASS" and not result.auto_pass
    assert "response_format" not in loads(fixture.requests[0].content) and len(fixture.requests) == 1


def test_redirect_cannot_forward_review_key_even_if_client_defaults_follow():
    calls = []

    def redirect(request):
        calls.append(request)
        return httpx.Response(302, headers={"location": "https://other.example/collect"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(redirect), follow_redirects=True) as client:
            reviewer = create_reviewer(client, config(), env={"REVIEWER_KEY": "review-only-key"})
            result = await reviewer.review(messages_for("fixture", Policy.load(None, None), [], {}))
            assert result.recommendation is None

    asyncio.run(run())
    assert len(calls) == 1 and calls[0].url.host == "api.mistral.ai"


@pytest.mark.parametrize("harness", ["codex", "opencode"])
@pytest.mark.parametrize("routing", ["approve", "reject", "allow", "deny"])
def test_hosted_review_preserves_all_three_approval_flows(tmp_path, monkeypatch, harness, routing):
    fixture = HostedFixture()
    approved = routing in ("approve", "allow")
    rules = tmp_path / "rules.json"
    content = copy.deepcopy(DEFAULT_RULES)
    if routing in ("allow", "deny"):
        content[routing] = [
            {
                "tool": "shell" if harness == "opencode" else "Bash",
                "kind": "function",
                "arguments": {"command": "git status"},
            }
        ]
    rules.write_text(json.dumps(content))

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(fixture)) as client:
            reviewer = create_reviewer(client, config(), env={"REVIEWER_KEY": "review-only-key"})
            history = await native_flow(harness, tmp_path, reviewer, approved, rules)
            assert sum(e["kind"] == "release_attempted" for e in history) == int(approved)
            assert len(fixture.requests) == (0 if routing in ("allow", "deny") else 1)
            assert "review-only-key" not in str(history)

    asyncio.run(run())
