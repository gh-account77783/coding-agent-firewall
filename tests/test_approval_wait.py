"""Unlimited approval waits never let a native hook time out into execution."""

import asyncio
import json
import time
from unittest.mock import AsyncMock

import pytest

from coding_agent_firewall_proxy.contracts import FirewallError, Review
from coding_agent_firewall_proxy.harnesses.codex import hooks
from coding_agent_firewall_proxy.harnesses.codex.hook_adapter import (
    APPROVAL_LIMIT,
    CALLBACK_LIMIT,
    HOOK_TIMEOUT,
    approval_seconds,
)
from coding_agent_firewall_proxy.harnesses.opencode.native import NativeAdapter
from coding_agent_firewall_proxy.rules import DEFAULT_RULES


def test_codex_waits_end_with_a_decision_before_the_native_hook_timeout(tmp_path):
    assert APPROVAL_LIMIT < CALLBACK_LIMIT < HOOK_TIMEOUT
    assert approval_seconds({"approval_timeout": None}) == APPROVAL_LIMIT
    assert approval_seconds({"approval_timeout": 30}) == 30
    config = tmp_path / "hook-config.json"
    base = {
        "version": 1,
        "directory": str(tmp_path),
        "session": "s",
        "workspace": str(tmp_path),
        "supervisor_url": "http://127.0.0.1:11434",
        "supervisor_model": "gemma4:e4b",
    }
    config.write_text(json.dumps({**base, "approval_timeout": None}))
    assert hooks.load_config(config)["approval_timeout"] is None
    config.write_text(json.dumps({**base, "approval_timeout": HOOK_TIMEOUT}))
    with pytest.raises(FirewallError):
        hooks.load_config(config)  # A finite wait may not reach the native budget either.
    overrides = " ".join(hooks.hook_overrides(config))
    assert f'"timeout"={HOOK_TIMEOUT}' in overrides and f'"tool_timeout_sec"={HOOK_TIMEOUT}' in overrides


def test_opencode_unlimited_approval_has_no_deadline(tmp_path, monkeypatch):
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps(DEFAULT_RULES))
    config = {
        "directory": str(tmp_path),
        "workspace": str(tmp_path),
        "rules": str(rules),
        "review_timeout": 0.05,
        "approval_timeout": None,
    }
    supervisor = type(
        "Supervisor", (), {"deployment": {}, "review": AsyncMock(return_value=Review("BLOCK", "fixture", 0.01))}
    )()
    adapter = NativeAdapter(config, "ses_fixture", supervisor)
    try:
        asyncio.run(adapter.process({"operation": "prompt", "text": "Read fixture.txt", "messageID": "u1"}))
        event = {"operation": "review", "tool": "read", "input": {"path": "fixture.txt"}, "id": "call_1"}
        asked = asyncio.run(adapter.process(event))
        assert asked["effect"] == "ask" and asked["deadline"] is None
        # Much later, the saved approval is still valid and can be answered.
        later = time.time() + 10 * 86_400
        monkeypatch.setattr(time, "time", lambda: later)
        check = asyncio.run(adapter.process({"operation": "check", "batch": asked["batch"], "action": event}))
        assert check["effect"] == "ask"
    finally:
        adapter.close()


@pytest.mark.parametrize("forms, lines", [(True, 40), (False, 19)])
def test_a_long_action_comes_with_its_parts_for_the_window_it_is_shown_in(tmp_path, forms, lines):
    """`opencode mini` gives a question few lines in any window."""
    (tmp_path / "window.json").write_text(json.dumps({"columns": 100, "lines": 40}))
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps(DEFAULT_RULES))
    config = {
        "directory": str(tmp_path),
        "workspace": str(tmp_path),
        "rules": str(rules),
        "review_timeout": 0.05,
        "approval_timeout": None,
        "native_choice_forms": forms,
    }
    review = AsyncMock(return_value=Review("BLOCK", "fixture", 0.01))
    adapter = NativeAdapter(config, "ses_fixture", type("Supervisor", (), {"deployment": {}, "review": review})())
    command = "\n".join(f"echo {number}" for number in range(90))
    try:
        asyncio.run(adapter.process({"operation": "prompt", "text": "Run it", "messageID": "u1"}))
        asked = [
            asyncio.run(
                adapter.process({"operation": "review", "tool": "shell", "input": {"command": text}, "id": text[-6:]})
            )
            for text in (command, "echo hi")
        ]
    finally:
        adapter.close()
    rows = [len(text.splitlines()) + 3 + 10 for text in (asked[0]["question"], *asked[0]["parts"])]
    assert max(rows) == lines and "echo 45" in "".join(asked[0]["parts"])
    assert asked[1]["effect"] == "ask" and asked[1]["parts"] == []
