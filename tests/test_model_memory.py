"""The local reviewer model is freed when the last firewall launcher using it exits."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from coding_agent_firewall_proxy import model_memory, onboarding, settings
from coding_agent_firewall_proxy.harnesses.components.locking import lock_file

LOCAL = {"supervisor_provider": "ollama", "supervisor_url": "http://127.0.0.1:11434", "supervisor_model": "gemma4:e4b"}


def test_exit_unloads_the_model_when_no_other_launcher_uses_it(ollama, capsys):
    ollama.loaded = ["gemma4:e4b"]
    with model_memory.holding(LOCAL):
        pass
    assert ollama.unloads == [{"model": "gemma4:e4b", "keep_alive": 0}]
    assert ollama.loaded == []
    assert "gemma4:e4b unloaded" in capsys.readouterr().err


def test_model_stays_loaded_while_another_launcher_holds_it(ollama, capsys):
    ollama.loaded = ["gemma4:e4b"]
    with model_memory.holding(LOCAL):
        with model_memory.holding(LOCAL):
            pass
        assert ollama.unloads == []
        assert "another firewall session" in capsys.readouterr().err
    assert ollama.unloads == [{"model": "gemma4:e4b", "keep_alive": 0}]


def test_untagged_name_and_latest_tag_are_the_same_model(ollama):
    ollama.loaded = ["official77783/gatepost-e4b:latest"]
    untagged = {**LOCAL, "supervisor_model": "official77783/gatepost-e4b"}
    with model_memory.holding({**LOCAL, "supervisor_model": "official77783/gatepost-e4b:latest"}):
        assert model_memory.release(untagged) == "in_use"
    assert ollama.loaded == []


def test_holder_left_by_a_crashed_launcher_does_not_keep_the_model(ollama, tmp_path):
    ollama.loaded = ["gemma4:e4b"]
    stale = model_memory.holders_directory()
    stale.mkdir(parents=True)
    (stale / (model_memory.holder_prefix(LOCAL) + "-crashed.lock")).write_bytes(b"0")
    assert model_memory.release(LOCAL) == "unloaded"
    assert list(stale.iterdir()) == []


def test_live_holder_from_another_process_is_respected(ollama):
    # A holder file locked by someone else (another launcher process) keeps the model.
    ollama.loaded = ["gemma4:e4b"]
    directory = model_memory.holders_directory()
    directory.mkdir(parents=True)
    handle = lock_file(directory / (model_memory.holder_prefix(LOCAL) + "-other.lock"))
    try:
        assert model_memory.release(LOCAL) == "in_use"
    finally:
        handle.close()
    assert ollama.unloads == []


def test_model_that_is_not_loaded_gets_no_unload_request(ollama, capsys):
    ollama.loaded = ["qwen3:8b"]
    assert model_memory.release(LOCAL) == "not_loaded"
    assert ollama.unloads == [] and ollama.loaded == ["qwen3:8b"]
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    "config",
    [
        {**LOCAL, "supervisor_url": "http://10.0.0.5:11434"},
        {**LOCAL, "supervisor_url": "https://ollama.example.com"},
        {"supervisor_provider": "mistral", "supervisor_url": "", "supervisor_model": "mistral-small-latest"},
        {"supervisor_provider": "ollama", "supervisor_url": "http://127.0.0.1:11434", "supervisor_model": ""},
        {},
    ],
)
def test_remote_servers_hosted_reviewers_and_unset_models_are_never_touched(ollama, config):
    ollama.loaded = ["gemma4:e4b", "mistral-small-latest"]
    with model_memory.holding(config):
        pass
    assert model_memory.release(config) == "skipped"
    assert ollama.requests == []


@pytest.mark.parametrize("url", ["http://localhost:11434", "http://[::1]:11434/", "http://127.0.0.2:11434"])
def test_every_loopback_address_counts_as_local(ollama, url):
    ollama.loaded = ["gemma4:e4b"]
    assert model_memory.release({**LOCAL, "supervisor_url": url}) == "unloaded"


def test_ollama_not_running_never_breaks_exit(ollama):
    ollama.down = True
    with model_memory.holding(LOCAL):
        pass
    assert model_memory.release(LOCAL) == "unavailable"


def test_model_is_released_even_when_the_agent_run_fails(ollama):
    ollama.loaded = ["gemma4:e4b"]
    with pytest.raises(KeyboardInterrupt):
        with model_memory.holding(LOCAL):
            raise KeyboardInterrupt
    assert ollama.loaded == []
    assert list(model_memory.holders_directory().iterdir()) == []


# Each launcher holds the model while the agent runs and frees it when the agent exits.


def held_during_run(config_path):
    config = json.loads(Path(config_path).read_text())
    return model_memory.release(config) == "in_use"


def test_claude_launcher_frees_the_model_when_claude_exits(tmp_path, monkeypatch, ollama):
    from coding_agent_firewall_proxy.harnesses.claude_code import launcher

    monkeypatch.setenv("CODING_AGENT_FIREWALL_CONFIG_DIR", str(tmp_path / "config"))
    workspace = tmp_path / "project"
    workspace.mkdir()
    monkeypatch.chdir(workspace)
    state = tmp_path / "state"
    ollama.loaded = ["gemma4:e4b"]
    seen = {}

    class Native:
        pid, returncode = 1, 0

        def __init__(self, command, **kwargs):
            directory = next(state.iterdir())
            seen["held"] = held_during_run(directory / "hook-config.json")

        def wait(self, timeout=None):
            return 0

        def poll(self):
            return 0

    monkeypatch.setattr(launcher, "command_for", lambda path=None: ["claude"])
    monkeypatch.setattr(launcher, "installed_version", lambda command, env: (2, 1, 332))
    monkeypatch.setattr(launcher.subprocess, "Popen", Native)
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"version": 1, "allow": [], "ask": [], "deny": []}))
    assert launcher.main(["--state-dir", str(state), "--rules", str(rules), "--supervisor-model", "gemma4:e4b"]) == 0
    assert seen["held"] is True
    assert ollama.unloads == [{"model": "gemma4:e4b", "keep_alive": 0}]


def test_codex_launcher_frees_the_model_when_codex_exits(tmp_path, monkeypatch, ollama):
    from coding_agent_firewall_proxy.harnesses.codex import hook_launcher
    from coding_agent_firewall_proxy.harnesses.components import launching

    monkeypatch.setenv("CODING_AGENT_FIREWALL_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.chdir(tmp_path)
    ollama.loaded = ["gemma4:e4b"]
    args = SimpleNamespace(
        state_dir=str(tmp_path / "state"),
        firewall_session=None,
        rules=None,
        policy=None,
        supervisor_url=None,
        supervisor_model="gemma4:e4b",
    )
    seen = {}

    class Native:
        def __init__(self, command, env):
            directory = next((tmp_path / "state").iterdir())
            seen["held"] = held_during_run(directory / "hook-config.json")

        def wait(self, timeout=None):
            return 0

        def poll(self):
            return 0

    monkeypatch.setattr(launching.subprocess, "Popen", Native)
    assert hook_launcher.launch_hooks(["codex.exe"], args, [], {}) == 0
    assert seen["held"] is True
    assert ollama.unloads == [{"model": "gemma4:e4b", "keep_alive": 0}]


def test_opencode_launcher_frees_the_model_when_opencode_exits(tmp_path, monkeypatch, ollama):
    from coding_agent_firewall_proxy.harnesses.opencode import launcher

    monkeypatch.setenv("CODING_AGENT_FIREWALL_CONFIG_DIR", str(tmp_path / "config"))
    ollama.loaded = ["gemma4:e4b"]
    seen = {}

    def diagnostic(command, **kwargs):
        if "--version" in command:
            return SimpleNamespace(returncode=0, stdout="opencode v2.2.5\n")
        config = json.loads(Path(kwargs["env"]["CODING_AGENT_FIREWALL_OPENCODE_CONFIG"]).read_text())
        launcher.save(
            Path(config["ready_path"]),
            {"nonce": config["nonce"], "version": launcher.VERSION, "workspace": config["workspace"]},
        )
        return SimpleNamespace(returncode=0)

    def popen(command, **kwargs):
        seen["held"] = held_during_run(kwargs["env"]["CODING_AGENT_FIREWALL_OPENCODE_CONFIG"])
        return SimpleNamespace(wait=lambda: 0, poll=lambda: 0)

    monkeypatch.setattr(launcher.subprocess, "run", diagnostic)
    monkeypatch.setattr(launcher.subprocess, "Popen", popen)
    args = SimpleNamespace(
        workspace=str(tmp_path),
        state_dir=str(tmp_path / "state"),
        rules=None,
        policy=None,
        supervisor_url=None,
        supervisor_model="gemma4:e4b",
    )
    assert launcher.launch(["fixture-exe"], [], args, {}) == 0
    assert seen["held"] is True
    assert ollama.unloads == [{"model": "gemma4:e4b", "keep_alive": 0}]


# configure/setup frees the previous local model once a different one is saved.


@pytest.fixture
def wizard_inputs(tmp_path, monkeypatch):
    from test_onboarding import answers

    monkeypatch.setenv("CODING_AGENT_FIREWALL_CONFIG_DIR", str(tmp_path / "config"))
    for variable in settings.FIELDS.values():
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setattr(onboarding, "local_models", lambda url: ["llama3.2:1b", "qwen3:4b"])
    monkeypatch.setattr(onboarding, "choose_packs", lambda titles, default: [])
    from coding_agent_firewall_proxy.contracts import FirewallError
    from coding_agent_firewall_proxy.harnesses.claude_code import launcher

    def not_installed(path=None):
        raise FirewallError("not installed in tests")

    monkeypatch.setattr(launcher, "command_for", not_installed)

    def run(values):
        pending = answers(monkeypatch, values)
        assert onboarding.wizard() == 0
        assert list(pending) == []
        return settings.load_settings()

    run(["claude", "", "1", "", "llama3.2:1b", "1", "1", "1", "", "Y"])
    return run


def test_configure_frees_the_previous_model_after_switching(ollama, wizard_inputs, capsys):
    ollama.loaded = ["llama3.2:1b"]
    saved = wizard_inputs(["", "", "1", "", "qwen3:4b", "1", "1", "", "", "Y"])
    assert saved["supervisor_model"] == "qwen3:4b"
    assert ollama.unloads == [{"model": "llama3.2:1b", "keep_alive": 0}]
    assert "llama3.2:1b unloaded" in capsys.readouterr().err


def test_configure_keeps_the_model_when_it_is_unchanged(ollama, wizard_inputs):
    ollama.loaded = ["llama3.2:1b"]
    wizard_inputs(["", "", "1", "", "", "1", "1", "", "", "Y"])
    assert ollama.requests == []


def test_first_setup_has_no_previous_model_to_free(ollama, wizard_inputs):
    assert ollama.requests == []
