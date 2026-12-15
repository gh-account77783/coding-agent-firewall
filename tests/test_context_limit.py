"""The reviewer input limit: 48K by default, chosen by the operator in setup, honored by every reviewer."""

import argparse

import pytest

from coding_agent_firewall_proxy import settings
from coding_agent_firewall_proxy.contracts import FirewallError, input_token_limit
from coding_agent_firewall_proxy.reviewers import factory
from coding_agent_firewall_proxy.reviewers.advisory import CompatibilityError


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("CODING_AGENT_FIREWALL_CONFIG_DIR", str(tmp_path / "config"))
    for name in ("SUPERVISOR_PROVIDER", "SUPERVISOR_CONTEXT_LIMIT"):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize(
    "value,expected",
    [(None, 49_152), ("", 49_152), ("48k", 49_152), ("16384", 16_384), ("32K", 32_768), ("65,536", 65_536)],
)
def test_limit_parses_tokens_and_k_suffix(value, expected):
    assert input_token_limit(value) == expected


@pytest.mark.parametrize("value", ["abc", "4k", "200k", "-16384", "16.5k", "１６３８４"])
def test_limit_outside_range_or_not_a_number_is_refused(value):
    with pytest.raises(FirewallError):
        input_token_limit(value)


def test_local_reviewer_reserves_the_selected_window():
    default = factory.create_reviewer(None, {"supervisor_provider": "ollama"})
    chosen = factory.create_reviewer(None, {"supervisor_provider": "ollama", "supervisor_context_limit": "32k"})
    assert default.input_token_limit == 49_152 and chosen.input_token_limit == 32_768
    with pytest.raises(CompatibilityError, match="between"):
        factory.create_reviewer(None, {"supervisor_provider": "ollama", "supervisor_context_limit": "1k"})


def test_hosted_reviewer_byte_budget_follows_the_selected_limit():
    config = {
        "supervisor_provider": "openai-compatible",
        "supervisor_url": "https://api.example/v1",
        "supervisor_model": "fixture",
        "supervisor_key_env": "KEY",
    }
    hosted = factory.create_reviewer(None, {**config, "supervisor_context_limit": "16k"}, env={"KEY": "k"})
    assert hosted.counter.limit == 65_536 and hosted.deployment["input_token_limit"] == 65_536
    assert factory.create_reviewer(None, config, env={"KEY": "k"}).counter.limit == 196_608


def test_saved_limit_is_validated_and_survives_a_provider_change():
    with pytest.raises(FirewallError):
        settings.save_settings({"version": 1, "supervisor_context_limit": "lots"})
    settings.save_settings({"version": 1, "supervisor_provider": "ollama", "supervisor_context_limit": "32768"})
    args = argparse.Namespace(supervisor_provider="openai-compatible")
    settings.launch_defaults(args, env={})
    assert args.supervisor_context_limit == "32768"
    assert factory.extra_settings(args, env={})["supervisor_context_limit"] == "32768"


def test_cli_flag_selects_the_limit():
    parser = argparse.ArgumentParser()
    factory.add_arguments(parser)
    args = parser.parse_args(["--supervisor-context-limit", "64k"])
    assert factory.extra_settings(args, env={})["supervisor_context_limit"] == "64k"


def test_sizes_are_explained_in_actions_and_memory():
    assert settings.tool_calls_for(16_384) == 30 and round(settings.gpu_gigabytes(16_384), 1) == 3.4
    assert settings.tool_calls_for(131_072) == 280 and round(settings.gpu_gigabytes(131_072), 1) == 5.2
