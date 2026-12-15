"""Read-only info before/after setup, including secret-safe failure output."""

import json

import pytest

from coding_agent_firewall_proxy import credentials, settings
from coding_agent_firewall_proxy.cli import main


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("CODING_AGENT_FIREWALL_CONFIG_DIR", str(tmp_path / "config"))
    for variable in settings.FIELDS.values():
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setattr(credentials, "read", lambda *a: pytest.fail("Info must not read credentials"))
    monkeypatch.setattr("httpx.AsyncClient", lambda *a, **kw: pytest.fail("Info must not open a network client"))


def invoke():
    with pytest.raises(SystemExit) as result:
        main(["info"])
    return result.value.code


def test_before_setup_reports_paths_without_creating_configuration(capsys):
    assert invoke() == 0
    output = capsys.readouterr().out
    assert str(settings.config_directory() / "settings.json") in output
    assert "Setup has not been run yet" in output
    assert "coding-agent-firewall --help" in output
    assert "CodingAgentFirewall" in output or "coding-agent-firewall" in output
    assert not settings.config_directory().exists()


@pytest.mark.parametrize("storage", ["os", "environment", "operator_file"])
def test_storage_summary_never_reads_or_prints_api_key(tmp_path, monkeypatch, capsys, storage):
    secret = "private-fixture-api-key"
    config = {
        "version": 1,
        "harnesses": ["codex"],
        "supervisor_provider": "openai-compatible",
        "supervisor_url": "https://api.mistral.ai/v1",
        "supervisor_model": "mistral-small-latest",
        "supervisor_approval_mode": "ask",
    }
    if storage == "os":
        config["supervisor_credential_ref"] = "a" * 32
    elif storage == "environment":
        config["supervisor_key_env"] = "REVIEW_KEY"
        monkeypatch.setenv("REVIEW_KEY", secret)
    else:
        path = tmp_path / "operator.env"
        path.write_text("SUPERVISOR_API_KEY=" + secret)
        config["supervisor_env_file"] = str(path)
    settings.save_settings(config)
    before = (settings.config_directory() / "settings.json").read_bytes()
    assert invoke() == 0
    output = capsys.readouterr().out
    assert "mistral-small-latest" in output and "about every action" in output
    assert secret not in output and "a" * 32 not in output
    assert (settings.config_directory() / "settings.json").read_bytes() == before
    if storage == "os":
        assert "password store" in output
    elif storage == "environment":
        assert "REVIEW_KEY" in output
    else:
        assert "plain text" in output and str(path) in output


def test_environment_overrides_and_selected_files_are_visible(tmp_path, monkeypatch, capsys):
    settings.save_settings({"version": 1, "supervisor_model": "saved-model"})
    monkeypatch.setenv("SUPERVISOR_MODEL", "environment-model")
    monkeypatch.setenv("FIREWALL_POLICY", str(tmp_path / "custom-policy.md"))
    assert invoke() == 0
    output = capsys.readouterr().out
    assert "environment-model" in output
    assert str(tmp_path / "custom-policy.md") in output
    assert "SUPERVISOR_MODEL in your environment overrides" in output


def test_invalid_endpoint_credentials_are_redacted(capsys):
    settings.save_settings(
        {
            "version": 1,
            "supervisor_provider": "openai-compatible",
            "supervisor_model": "fixture",
            "supervisor_url": "https://secret-user:private-key@example.com/v1?token=private-token",
        }
    )
    assert invoke() == 1
    output = capsys.readouterr().out
    assert "cannot be used" in output
    assert all(secret not in output for secret in ("secret-user", "private-key", "private-token"))


def test_invalid_saved_settings_still_shows_location_and_help(capsys):
    path = settings.config_directory() / "settings.json"
    settings.atomic_write(path, json.dumps({"unexpected_api_key": "private-key"}))
    assert invoke() == 1
    output = capsys.readouterr().out
    assert str(path) in output and "coding-agent-firewall --help" in output
    assert "private-key" not in output
