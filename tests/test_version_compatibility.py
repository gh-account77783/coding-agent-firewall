"""Versions are evidence; actual interfaces and response data govern operation."""

import asyncio
import math
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest

from coding_agent_firewall_proxy.harnesses.codex import launcher as codex
from coding_agent_firewall_proxy.harnesses.opencode import launcher as opencode
from coding_agent_firewall_proxy.rules import Policy
from coding_agent_firewall_proxy.supervisor import OllamaSupervisor, messages_for
from test_hosted_reviewers import HostedFixture, config, evaluate
from test_ollama_models import LocalModel
from test_opencode_launcher import arguments


def scores(label="PASS"):
    return [
        {
            "token": label,
            "top_logprobs": [
                {"token": "PASS", "logprob": math.log(0.98)},
                {"token": "BLOCK", "logprob": math.log(0.02)},
            ],
        }
    ]


def test_local_runtime_update_preserves_scored_reviews_without_extra_inference():
    fixture = LocalModel()
    fixture.result.update(message={"content": "PASS\nExact requested action."}, logprobs=scores())

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(fixture)) as client:
            reviewer = OllamaSupervisor(client, "http://local", fixture.model["name"])
            for version in ("0.33.1", "0.40.16", "0.40.18", "9.0.0"):
                fixture.version = version
                fixture.info["model_info"]["future.irrelevant_metadata"] = version
                counter = await reviewer.context_counter()
                assert counter is not None
                assert not any(r.url.path == "/api/chat" for r in fixture.requests)
                messages = messages_for("new-session-" + version, Policy.load(None, None), [], {}, counter=counter)
                review = await reviewer.review(messages)
                assert review.auto_pass and review.pass_score == pytest.approx(0.98)
                assert sum(r.url.path == "/api/chat" for r in fixture.requests) == 1
                fixture.requests.clear()

    asyncio.run(run())


@pytest.mark.parametrize("provider", ["mistral", "bedrock", "openai-compatible"])
@pytest.mark.parametrize("output_format", ["text", "json_object", "json_schema"])
def test_hosted_fixed_score_can_automate_without_model_evaluation_allowlist(provider, output_format):
    fixture = HostedFixture()
    choice = fixture.body["choices"][0]
    if output_format == "text":
        choice["message"]["content"] = "PASS\nExact requested action."
        entries = scores()
    else:
        choice["message"]["content"] = '{"decision":"PASS","reason":"Exact requested action."}'
        entries = [{"token": '{"decision":"'}, *scores()]
    choice["logprobs"] = {"content": entries}
    result = evaluate(fixture, {**config(provider), "supervisor_format": output_format})
    assert result.auto_pass and result.pass_score == pytest.approx(0.98)
    assert len(fixture.requests) == 1


def test_hosted_ask_mode_does_not_request_probabilities_or_auto_approve():
    import json

    fixture = HostedFixture()
    result = evaluate(fixture, {**config(), "supervisor_approval_mode": "ask"})
    assert result.recommendation == "PASS" and not result.auto_pass
    assert "logprobs" not in json.loads(fixture.requests[0].content)


@pytest.mark.parametrize("version", ["codex-cli 0.166.0", "codex-cli 0.172.0", "codex-cli 9.0.0"])
def test_codex_compatible_versions_use_native_interfaces(version):
    def response(command, **kwargs):
        tail = command[1:]
        text = {
            ("--version",): version,
            ("--help",): "--no-daemon",
            ("login", "status"): "Logged in using ChatGPT",
            ("features", "list"): "hooks stable false\n",
        }[tuple(tail)]
        return SimpleNamespace(returncode=0, stdout=text, stderr="")

    with patch.object(codex.subprocess, "run", response):
        info = codex.native_info(["fixture"], {})
    assert info["login"] == "chatgpt" and codex.compatible(info)


@pytest.mark.parametrize(
    "features,help_text",
    [
        ("hooks removed false", "--no-daemon"),
        ("unrelated stable true", "--no-daemon"),
        ("hooks stable true", "no isolation switch"),
    ],
)
def test_missing_codex_interfaces_are_not_repaired_by_new_version(features, help_text):
    def response(command, **kwargs):
        text = {"--version": "codex-cli 9.0.0", "--help": help_text, "login": "ChatGPT", "features": features}[
            command[1]
        ]
        return SimpleNamespace(returncode=0, stdout=text, stderr="")

    with patch.object(codex.subprocess, "run", response):
        assert not codex.compatible(codex.native_info(["fixture"], {}))


@pytest.mark.parametrize("version", ["2.0.1", "2.2.5", "2.9.0"])
def test_opencode_readiness_binds_observed_version_not_reference(tmp_path, monkeypatch, version):
    from pathlib import Path
    import json

    def run(command, **kwargs):
        if "--version" in command:
            return SimpleNamespace(returncode=0, stdout="opencode v" + version)
        settings = json.loads(Path(kwargs["env"]["CODING_AGENT_FIREWALL_OPENCODE_CONFIG"]).read_text())
        opencode.save(
            Path(settings["ready_path"]),
            {"nonce": settings["nonce"], "workspace": settings["workspace"], "version": version},
        )
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(opencode.subprocess, "run", run)
    monkeypatch.setattr(opencode.subprocess, "Popen", lambda *a, **k: SimpleNamespace(wait=lambda: 0, poll=lambda: 0))
    assert opencode.launch(["fixture"], [], arguments(tmp_path), {}) == 0
