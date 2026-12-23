"""What users read when something is missing, changed or went wrong."""

import json

import httpx
import pytest

from coding_agent_firewall_proxy import onboarding, supervisor
from coding_agent_firewall_proxy.harnesses.components import messages
from coding_agent_firewall_proxy.permission_packs import apply_packs
from coding_agent_firewall_proxy.reviewers.http import ModelNotLoaded, read_json
from coding_agent_firewall_proxy.rules import DEFAULT_RULES

LOCAL = {"supervisor_provider": "ollama", "supervisor_model": "small:4b"}


@pytest.mark.parametrize(
    "text",
    [
        "llama-server process has terminated: exit status 0xc0000409",
        "llama runner process has terminated: exit status 2",
        "error loading model: tensor data is not within the file bounds",
    ],
)
def test_a_model_that_cannot_be_loaded_is_named_with_the_free_memory(text, monkeypatch):
    async def ask():
        transport = httpx.MockTransport(lambda request: httpx.Response(500, json={"error": text}))
        async with httpx.AsyncClient(transport=transport) as client:
            await read_json(client, "POST", "http://127.0.0.1:11434/api/chat", limit=1000, timeout=1)

    import asyncio

    with pytest.raises(ModelNotLoaded):
        asyncio.run(ask())
    monkeypatch.setattr("coding_agent_firewall_proxy.model_memory.free_ram", lambda: 1_000_000_000)
    said = supervisor.failure_reason(ModelNotLoaded())
    assert "could not load it (1.0 GB of RAM is free now)" in said and "Close" not in said[:5]


def test_an_unreachable_or_slow_model_is_said_in_plain_words():
    assert "Start it" in supervisor.failure_reason(httpx.ConnectError("x"))
    assert "in time" in supervisor.failure_reason(httpx.ReadTimeout("x"))


def test_the_start_does_not_claim_a_check_that_cannot_happen_yet(monkeypatch, capsys):
    monkeypatch.setattr(messages, "model_problem", lambda config: "It may not load.")
    messages.started(LOCAL, "claude hooks status --watch")
    said = " ".join(capsys.readouterr().err.split())
    assert "small:4b on this computer checks the actions as soon as it can. Until then it asks you." in said
    monkeypatch.setattr(messages, "model_problem", lambda config: None)
    messages.started(LOCAL, "claude hooks status --watch")
    assert "small:4b on this computer checks the actions." in " ".join(capsys.readouterr().err.split())


def test_the_line_inside_the_conversation_is_as_honest(monkeypatch):
    online = {"supervisor_provider": "openai-compatible", "supervisor_model": "big"}
    monkeypatch.setattr(messages, "key_problem", lambda config: "missing")
    assert "as soon as its API key is set" in messages.greeting(online, "startup")
    assert messages.greeting({"supervisor_provider": "none"}, "startup") == (
        "The firewall is on: your rules decide, without a model."
    )


def test_an_exact_command_is_shown_as_it_was_typed():
    command = "npm publish --tag next && echo 'done (1.0)'"
    shape = {"kind": "function", "command": onboarding.exact_command(command)}
    assert onboarding.describe_rule(shape, ["Bash"]) == f"Bash, exactly: {command}"
    other = {"kind": "function", "command": {"pattern": r"npm (test|run \w+)"}}
    assert "matching: npm (test" in onboarding.describe_rule(other, ["Bash"])


def test_resume_names_the_rules_that_changed(tmp_path):
    before, now = tmp_path / "a.json", tmp_path / "b.json"
    rules = apply_packs(DEFAULT_RULES, ["secret-files", "web-confirm"])
    before.write_text(json.dumps(rules))
    rules = apply_packs(rules, ["secret-files", "publish-confirm"])
    rules["deny"].append({"tool": "Bash", "kind": "function", "command": onboarding.exact_command("npm publish")})
    now.write_text(json.dumps(rules))
    changes = onboarding.rule_changes(str(before), str(now))
    assert "     new   Always ask me first: git push, publishing a package, deploying" in changes
    assert "     new   Never run it: Bash, exactly: npm publish" in changes
    assert "     gone  Always ask me first: Opening web pages and searching the web" in changes and len(changes) == 3
    assert onboarding.rule_changes(str(tmp_path / "missing.json"), str(now)) is None
    assert onboarding.rule_changes(str(now), str(now)) == []
