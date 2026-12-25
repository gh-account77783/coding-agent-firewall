"""The launch leaves the user's own choices alone: it does not switch hooks on again that they switched off, does not
replace a server of theirs, and does not start where an organization allows only its own hooks."""

import json
import os
from pathlib import Path

import pytest

from coding_agent_firewall_proxy import doctor
from coding_agent_firewall_proxy.contracts import FirewallError
from coding_agent_firewall_proxy.harnesses.claude_code import launcher as claude
from coding_agent_firewall_proxy.harnesses.codex import hook_launcher as codex


@pytest.fixture
def places(tmp_path, monkeypatch):
    for name in ("home", "project/.claude", "project/.codex", "managed/managed-settings.d"):
        (tmp_path / name).mkdir(parents=True)
    monkeypatch.setattr(claude, "managed_folder", lambda: tmp_path / "managed")
    monkeypatch.setattr(codex, "requirements_file", lambda: tmp_path / "managed" / "requirements.toml")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "home"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path / "project")
    return tmp_path


def refused_by_claude(places, **files):
    names = {
        "user": "home/settings.json",
        "project": "project/.claude/settings.json",
        "local": "project/.claude/settings.local.json",
        "managed": "managed/managed-settings.json",
        "extra": "managed/managed-settings.d/10-hooks.json",
    }
    for name, value in files.items():
        (places / names[name]).write_text(json.dumps(value), encoding="utf-8")
    return claude.hooks_refused(str(places / "project"), {"CLAUDE_CONFIG_DIR": str(places / "home")})


OFF, ON = {"disableAllHooks": True}, {"disableAllHooks": False}


@pytest.mark.parametrize(
    "files, named",
    [
        ({}, None),
        ({"user": {"hooks": {}}}, None),
        ({"user": OFF}, "home"),
        ({"user": ON, "project": OFF}, ".claude"),
        ({"user": OFF, "project": ON}, None),
        ({"project": ON, "local": OFF}, "settings.local.json"),
        ({"managed": {"allowManagedHooksOnly": True}}, "Your organization"),
        ({"extra": OFF}, "Your organization"),
    ],
)
def test_claude_code_is_not_started_against_switched_off_hooks(places, files, named):
    refused = refused_by_claude(places, **files)
    assert refused is None if named is None else named in refused


def test_unreadable_settings_of_claude_code_do_not_stop_the_start(places):
    (places / "home" / "settings.json").write_text("{ not json", encoding="utf-8")
    assert refused_by_claude(places) is None


@pytest.mark.parametrize("reader", [True, False], ids=["toml", "python 3.10"])
@pytest.mark.parametrize(
    "home, project, named",
    [
        ("", "", None),
        ('[mcp_servers.mine]\ncommand = "x"\n[features]\nhooks = true\n', "", None),
        ('[mcp_servers.coding_agent_firewall]\ncommand = "x"\n', "", "reserved"),
        ("", '[mcp_servers."coding_agent_firewall".env]\nA = "1"\n', "reserved"),
        ("[features]\nhooks = false\n", "", "switched off"),
        ("features.hooks = false\n", "[features]\nhooks = true\n", None),
        ("", "[features]\nhooks = false\n", "switched off"),
    ],
)
def test_codex_is_not_started_against_the_users_settings(places, monkeypatch, reader, home, project, named):
    if not reader:
        monkeypatch.setattr(codex, "_toml", lambda text: None)
    elif codex._toml("a = 1") is None:
        pytest.skip("this Python has no reader for TOML")
    (places / "home" / "config.toml").write_text(home, encoding="utf-8")
    (places / "project" / ".codex" / "config.toml").write_text(project, encoding="utf-8")
    conflict = codex.settings_conflict([], {"CODEX_HOME": str(places / "home")}, str(places / "project"))
    assert conflict is None if named is None else named in conflict


def test_codex_settings_of_a_profile_and_of_an_organization_count(places):
    env, project = {"CODEX_HOME": str(places / "home")}, str(places / "project")
    (places / "home" / "work.config.toml").write_text("[features]\nhooks = false\n", encoding="utf-8")
    assert codex.settings_conflict([], env, project) is None
    assert "work.config.toml" in codex.settings_conflict(["--profile", "work"], env, project)
    (places / "managed" / "requirements.toml").write_text("allow_managed_hooks_only = true\n", encoding="utf-8")
    assert "Your organization" in codex.settings_conflict([], env, project)


def test_nothing_is_started_and_doctor_says_why(places, monkeypatch, capsys):
    refused_by_claude(places, user=OFF)
    (places / "home" / "config.toml").write_text("[features]\nhooks = false\n", encoding="utf-8")
    monkeypatch.setattr(claude, "run_native", lambda *a, **k: pytest.fail("Claude Code must not start"))
    with pytest.raises(FirewallError, match="switched off"):
        claude.run(["claude"], None, [], dict(os.environ), "s", places, str(Path.cwd()), {})
    monkeypatch.setattr(claude, "command_for", lambda path=None: ["claude"])
    monkeypatch.setattr(claude, "installed_version", lambda command, env: (9, 0, 0))
    assert doctor.check_claude(None) is False
    said = capsys.readouterr().out
    assert "Hooks are switched off for Claude Code" in said and "disableAllHooks" in said
