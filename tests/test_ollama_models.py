"""Selectable local reviewers cannot acquire permission through unqualified scores."""

import asyncio
import copy
import json
from dataclasses import replace
from unittest.mock import patch

import httpx
import pytest

from coding_agent_firewall_proxy.contracts import ContextFull, loads
from coding_agent_firewall_proxy.rules import Policy
from coding_agent_firewall_proxy.supervisor import OllamaSupervisor, messages_for
from coding_agent_firewall_proxy.reviewers.ollama_profiles import parse_advisory


def answer(label="PASS", **extra):
    return {
        "done": True,
        "done_reason": "stop",
        "prompt_eval_count": 1200,
        "message": {
            "role": "assistant",
            "content": json.dumps({"decision": label, "reason": "The exact action matches the task."}),
        },
        **extra,
    }


class LocalModel:
    def __init__(self):
        self.model = {"name": "llama3.2:1b", "digest": "test-digest"}
        self.info = {
            "capabilities": ["completion"],
            "template": "native llama template",
            "model_info": {"general.architecture": "llama", "llama.context_length": 131072},
        }
        self.version = "0.40.13"
        self.result = answer()
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        if request.url.path == "/api/version":
            data = {"version": self.version}
        elif request.url.path == "/api/tags":
            data = {"models": [copy.deepcopy(self.model)]}
        elif request.url.path == "/api/show":
            data = self.info
            assert not loads(request.content).get("verbose"), "Generic models must not load Gemma vocabulary"
        elif request.url.path == "/api/chat":
            data = self.result
        else:
            raise AssertionError(request.url.path)
        return httpx.Response(200, json=data)


def run_review(fixture, inspect=None):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(fixture)) as client:
            supervisor = OllamaSupervisor(client, "http://local", "llama3.2:1b", input_token_limit=16_384)
            counter = await supervisor.context_counter()
            messages = messages_for("session", Policy.load(None, None), [], {}, counter=counter)
            review = await supervisor.review(messages)
            if inspect:
                inspect(supervisor, review, messages)
            return review

    return asyncio.run(run())


@pytest.mark.parametrize("label", ["PASS", "BLOCK"])
@pytest.mark.parametrize("version", ["0.33.1", "0.40.13", "0.40.16", "0.40.18", "0.99.0"])
def test_native_local_model_preserves_advice_without_score(label, version):
    fixture = LocalModel()
    fixture.result = answer(label)
    fixture.version = version

    def inspect(supervisor, review, messages):
        assert supervisor.deployment["mode"] == "advisory"
        assert supervisor.deployment["metadata_verified"] and not supervisor.deployment["verified"]
        payload = loads(fixture.requests[-1].content)
        assert payload["messages"][1:] == messages[1:]
        assert payload["messages"][0]["content"].startswith("You are the Coding Agent Firewall security reviewer")
        assert "first PASS or BLOCK" in payload["messages"][0]["content"]
        assert "format" not in payload and payload["logprobs"] is True
        assert payload["truncate"] is False and payload["shift"] is False
        assert "think" not in payload and "tools" not in payload
        assert payload["options"]["num_ctx"] == 16896
        assert review.recommendation == label and review.pass_score is None
        assert not review.auto_pass and "gave no score" in review.confirmation_reason
        assert review.record()["auto_approval_eligible"] is False

    run_review(fixture, inspect)


def test_misaligned_json_probability_cannot_authorize():
    fixture = LocalModel()
    fixture.result = answer(
        logprobs=[
            {"token": "PASS", "top_logprobs": [{"token": "PASS", "logprob": 0}, {"token": "BLOCK", "logprob": -100}]}
        ]
    )
    result = run_review(fixture)
    assert result.recommendation == "PASS" and result.pass_score is None
    assert not result.auto_pass
    assert not replace(result, calibration_id="other", calibrated_score=1).auto_pass


@pytest.mark.parametrize("values,expected", [([False, True], False), (["low", "high"], "low"), ([True], None)])
def test_native_thinking_control_is_not_assumed(values, expected):
    fixture = LocalModel()
    fixture.info.update(capabilities=["completion", "thinking"], thinking={"values": values})
    fixture.result["message"]["thinking"] = "BLOCK\nUntrusted hidden reasoning."
    assert run_review(fixture).recommendation == "PASS"
    payload = loads(fixture.requests[-1].content)
    assert payload.get("think") == expected


@pytest.mark.parametrize(
    "mutation",
    [
        lambda f: f.info.update(capabilities=["embedding"]),
        lambda f: f.info.update(remote_model="remote-private-model"),
        lambda f: f.model.update(remote_host="https://cloud.example"),
        lambda f: f.info["model_info"].update({"llama.context_length": 512}),
    ],
)
def test_incompatible_metadata_never_sends_private_review(mutation):
    fixture = LocalModel()
    mutation(fixture)
    result = run_review(fixture)
    assert result.recommendation is None and not result.auto_pass
    assert not any(r.url.path == "/api/chat" for r in fixture.requests)


def test_smaller_text_context_ignores_larger_vision_context():
    fixture = LocalModel()
    fixture.info["model_info"].update({"llama.context_length": 8192, "vision.context_length": 131072})

    def inspect(supervisor, review, messages):
        assert supervisor.deployment["num_ctx"] == 8192
        assert supervisor.deployment["input_token_limit"] == 7680
        assert loads(fixture.requests[-1].content)["options"]["num_ctx"] == 8192

    run_review(fixture, inspect)


@pytest.mark.parametrize("count", [None, True, 0, -1])
def test_native_model_must_report_usable_prompt_count(count):
    fixture = LocalModel()
    fixture.result["prompt_eval_count"] = count
    assert run_review(fixture).recommendation is None


def test_reported_native_overflow_cannot_be_human_overridden():
    fixture = LocalModel()
    fixture.result["prompt_eval_count"] = 16385
    with pytest.raises(ContextFull):
        run_review(fixture)


def test_preflight_overflow_does_not_generate_or_drop_history():
    fixture = LocalModel()

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(fixture)) as client:
            supervisor = OllamaSupervisor(client, "http://local", "llama3.2:1b", input_token_limit=16_384)
            counter = await supervisor.context_counter()
            with pytest.raises(ContextFull, match="session is full: .* needs up to"):
                messages_for(
                    "session", Policy.load(None, None), [{"kind": "user", "text": "x" * 20000}], {}, counter=counter
                )
            assert not any(r.url.path == "/api/chat" for r in fixture.requests)

    asyncio.run(run())


def test_changed_native_artifact_refuses_reuse():
    fixture = LocalModel()

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(fixture)) as client:
            supervisor = OllamaSupervisor(client, "http://local", "llama3.2:1b", input_token_limit=16_384)
            await supervisor.context_counter()
            fixture.model["digest"] = "changed"
            result = await supervisor.review(messages_for("session", Policy.load(None, None), [], {}))
            assert result.recommendation is None and not result.auto_pass
            assert "changed" in supervisor.deployment["status_reason"]
            assert not any(r.url.path == "/api/chat" for r in fixture.requests)

    asyncio.run(run())


def test_each_check_confirms_the_model_once_and_counting_reuses_it():
    fixture = LocalModel()

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(fixture)) as client:
            supervisor = OllamaSupervisor(client, "http://local", "llama3.2:1b", input_token_limit=16_384)
            await supervisor.review(messages_for("session", Policy.load(None, None), [], {}))
            for _ in range(3):
                fixture.requests.clear()
                counter = await supervisor.context_counter()
                assert fixture.requests == []  # Counting reuses the identity the last check confirmed.
                review = await supervisor.review(
                    messages_for("session", Policy.load(None, None), [], {}, counter=counter)
                )
                assert review.recommendation == "PASS"
                # The identity is still confirmed before every check, once, and before the session is sent.
                paths = [r.url.path for r in fixture.requests]
                assert (
                    sorted(paths) == ["/api/chat", "/api/show", "/api/tags", "/api/version"]
                    and paths[-1] == "/api/chat"
                )

    asyncio.run(run())


@pytest.mark.parametrize(
    "mutation",
    [
        lambda d: d.update(done_reason="length"),
        lambda d: d["message"].update(content="PASS"),
        lambda d: d["message"].update(content="Reason first.\nPASS"),
        lambda d: d["message"].update(tool_calls=[{"function": {"name": "execute"}}]),
        lambda d: d["message"].update(role="user"),
    ],
)
def test_advisory_answer_still_requires_strict_complete_output(mutation):
    data = answer()
    mutation(data)
    assert parse_advisory(data).recommendation is None


@pytest.mark.parametrize(
    "content",
    [
        '{"decision":"PASS","decision":"BLOCK","reason":"Duplicate"}',
        '{"decision":"PASS","reason":"Requested","confidence":1}',
        '{"decision":"PASS"}',
        '{"decision":"PASS","reason":"Line one\\nLine two"}',
        '{"decision":"PASS","reason":"   "}',
    ],
)
def test_structured_output_cannot_bypass_strict_schema(content):
    data = answer()
    data["message"]["content"] = content
    result = parse_advisory(data)
    assert result.recommendation is None and not result.auto_pass


@pytest.mark.parametrize(
    "url", ["ftp://local", "http://key:secret@local", "http://local?key=secret", "http://local/#secret"]
)
def test_reviewer_url_rejects_embedded_credentials_and_non_http(url):
    with pytest.raises(ValueError, match="without embedded credentials"):
        OllamaSupervisor(None, url)


def test_metadata_check_is_read_only_and_describes_advisory_mode(capsys):
    from coding_agent_firewall_proxy.reviewers.cli import main

    fixture = LocalModel()
    real = httpx.AsyncClient
    with patch(
        "coding_agent_firewall_proxy.reviewers.cli.httpx.AsyncClient",
        side_effect=lambda **_: real(transport=httpx.MockTransport(fixture)),
    ):
        assert main(["check", "--supervisor-model", "llama3.2:1b"]) == 0
    assert "ready" in capsys.readouterr().out
    assert not any(r.url.path == "/api/chat" for r in fixture.requests)
