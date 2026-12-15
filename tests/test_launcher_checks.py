"""`--check` in every launcher: read-only checks that never start the coding agent or run a model."""

import json

import pytest

from coding_agent_firewall_proxy.harnesses.claude_code import launcher as claude
from coding_agent_firewall_proxy.harnesses.codex import launcher as codex
from coding_agent_firewall_proxy.harnesses.opencode import launcher as opencode
from coding_agent_firewall_proxy.reviewers import factory


class StubReviewer:
    deployment = {"mode": "automatic_profile", "status_reason": "stub metadata"}

    ready = True

    async def context_counter(self):
        return object() if self.ready else None


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("CODING_AGENT_FIREWALL_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-home"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(factory, "create_reviewer", lambda client, config, env=None: StubReviewer())
    for module in (claude, codex, opencode):
        monkeypatch.setattr(module.subprocess, "Popen", lambda *a, **k: pytest.fail("--check must not launch"))
        monkeypatch.setattr(module.subprocess, "call", lambda *a, **k: pytest.fail("--check must not launch"))
    monkeypatch.setattr(claude, "command_for", lambda path=None: ["claude"])
    monkeypatch.setattr(claude, "installed_version", lambda command, env: (2, 1, 332))
    monkeypatch.setattr(codex, "command_for", lambda path=None: ["codex"])
    monkeypatch.setattr(
        codex, "native_info", lambda command, env: {"version": "0.172.0", "login": "chatgpt", "hooks": True}
    )
    monkeypatch.setattr(codex, "compatible", lambda info: True)
    monkeypatch.setattr(opencode, "command_for", lambda path=None, state_dir=None: ["opencode"])
    monkeypatch.setattr(opencode, "verify_version", lambda command, env=None: "2.2.5")
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"version": 1, "allow": [], "ask": [], "deny": []}))
    return tmp_path, rules


LAUNCHERS = {
    "claude": lambda argv: claude.main(argv),
    "codex": lambda argv: codex.main(argv),
    "opencode": lambda argv: opencode.main(argv),
}


@pytest.mark.parametrize("name", LAUNCHERS)
def test_check_reports_rules_and_reviewer_without_launching(isolated, capsys, name):
    _, rules = isolated
    assert LAUNCHERS[name](["--check", "--rules", str(rules)]) == 0
    out = capsys.readouterr().out
    assert "Rules and policy: valid" in out
    assert "can be used" in out and "Nothing was started" in out
    assert "automatic_profile" not in out


@pytest.mark.parametrize("name", LAUNCHERS)
def test_check_fails_when_the_model_cannot_be_used(isolated, monkeypatch, capsys, name):
    monkeypatch.setattr(StubReviewer, "ready", False)
    try:
        code = LAUNCHERS[name](["--check"])
    except SystemExit as exit:
        code = exit.code
    assert code != 0 and "The model cannot be used. stub metadata" in capsys.readouterr().err


@pytest.mark.parametrize("name", LAUNCHERS)
def test_check_fails_on_an_invalid_rules_file(isolated, capsys, name):
    tmp_path, _ = isolated
    broken = tmp_path / "broken.json"
    broken.write_text("{not json")
    try:
        code = LAUNCHERS[name](["--check", "--rules", str(broken)])
    except SystemExit as exit:  # OpenCode reports launcher errors through argparse.
        code = exit.code
    assert code != 0


def test_claude_check_also_reports_an_impostor_review_server(isolated, capsys):
    tmp_path, rules = isolated
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {"coding_agent_firewall": {"command": "x"}}}))
    assert claude.main(["--check", "--rules", str(rules)]) == 1
    assert "coding_agent_firewall" in capsys.readouterr().err
