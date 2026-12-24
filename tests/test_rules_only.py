"""Working without a model: rules decide, everything else is the user's decision, and nothing is contacted."""

import asyncio
import json
from pathlib import Path
import time

import pytest

from coding_agent_firewall_proxy import model_memory, settings
from coding_agent_firewall_proxy.harnesses.components import live_view, messages
from coding_agent_firewall_proxy.harnesses.components.approval_text import verdict_lines
from coding_agent_firewall_proxy.harnesses.components.native_hooks import callback, load_config
from coding_agent_firewall_proxy.harnesses.components.session_summary import summary
from coding_agent_firewall_proxy.harnesses.opencode import bridge
from coding_agent_firewall_proxy.state import Store
from setup_helpers import LOCAL, RULES, isolate, run_setup
from test_codex_hooks import allowed, event, rule, setup  # noqa: F401 - pytest fixture

NONE = {"supervisor_provider": "none", "supervisor_url": "", "supervisor_model": ""}


@pytest.fixture
def no_network(monkeypatch):
    import httpx

    def forbidden(*args, **kwargs):
        raise AssertionError("No model is used, so nothing may be contacted.")

    monkeypatch.setattr(httpx, "AsyncClient", forbidden)


@pytest.mark.parametrize("answer", ["approved", "denied"])
def test_what_no_rule_covers_is_asked_without_a_model(setup, no_network, answer):  # noqa: F811
    config, asked, began = {**setup, **NONE}, [], time.time()
    path = Path(setup["directory"]) / "hook-config.json"
    path.write_text(json.dumps(config))
    config = load_config(path)

    async def confirm(saved):
        asked.append(saved)
        return answer

    async def session():
        await callback(config, "UserPromptSubmit", event(config, "UserPromptSubmit", prompt="Show the status."))
        rule(config, "allow")
        assert allowed(await callback(config, "PreToolUse", event(config), confirm=confirm)) and not asked
        other = event(config, tool_use_id="call-two", tool_input={"command": "npm test"})
        assert allowed(await callback(config, "PreToolUse", other, confirm=confirm)) is (answer == "approved")
        rule(config, "deny")
        blocked = event(config, tool_use_id="call-three")
        assert not allowed(await callback(config, "PreToolUse", blocked, confirm=confirm)) and len(asked) == 1

    asyncio.run(session())
    assert verdict_lines(asked[0])[0] == "Your rules leave this to you."
    journal = Path(config["directory"]) / "sessions.sqlite3"
    events = Store.inspect_session(journal, config["session"], event_limit=100)["events"]
    rows = [row[1:] for row in live_view.Session(config["workspace"]).rows(events)]
    assert ("asks you", "Bash: npm test", "no rule") in rows
    person = "1 after you approved" if answer == "approved" else "1 you did not approve"
    said = summary([journal], began)
    assert said.startswith("It checked 3 actions: 1 ran by your rules, ") and person in said
    assert "1 blocked by your rules" in said and "npm" not in said
    assert summary([journal], time.time() + 1) is None  # An earlier launch of a resumed session does not count.


def test_opencode_asks_too(tmp_path, no_network):
    config = {"directory": str(tmp_path / "state"), "workspace": str(tmp_path), **NONE}

    def send(**data):
        return bridge.callback(config, {"workspace": str(tmp_path), "sessionID": "native", **data})

    send(operation="prompt", text="Run the tests.", messageID="m1")
    result = send(operation="review", id="c1", tool="shell", input={"command": "npm test"})
    assert result["effect"] == "ask" and "Your rules leave this to you." in result["question"]


def test_setup_skips_every_question_about_a_model(monkeypatch, tmp_path, capsys):
    isolate(monkeypatch, tmp_path)
    saved, seen = run_setup(monkeypatch, [("Who should check", "none"), *RULES, ("Your choices", "save")])
    assert saved["supervisor_provider"] == "none" and saved["supervisor_model"] == ""
    shown = seen.last("Your choices")["text"]
    assert "no model, only your rules" in shown and "tokens" not in shown and "Policy" not in shown
    assert "about everything your rules do not decide" in settings.when_it_asks(saved)
    assert model_memory.local_model(saved) is None
    messages.started(saved, "claude hooks status --watch")
    assert "your rules decide, without a model" in " ".join(capsys.readouterr().err.split())

    # Choosing a model later asks what was skipped, and only that.
    answers = [("Your choices", "where"), *LOCAL, ("When should", "auto"), ("How sure", "0.92"), ("MCP tools", "ask")]
    saved, _ = run_setup(monkeypatch, [*answers, ("How long", 49_152), ("Your choices", "save")], review=True)
    assert saved["supervisor_model"] == "llama3.2:1b" and saved["supervisor_context_limit"] == "49152"
    back, _ = run_setup(monkeypatch, [("Your choices", "where"), ("Who should", "none"), REST_SAVE], review=True)
    assert back["supervisor_provider"] == "none" and back["supervisor_url"] == ""


REST_SAVE = ("Your choices", "save")


def test_a_damaged_journal_never_stops_the_end_of_a_session(tmp_path):
    broken = tmp_path / "sessions.sqlite3"
    broken.write_bytes(b"not a database")
    assert summary([broken, tmp_path / "missing.sqlite3"], 0) is None
