"""Installed-style setup and configuration changes across real firewall paths."""

import asyncio
import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from coding_agent_firewall_proxy import credentials, onboarding, settings
from coding_agent_firewall_proxy.contracts import FirewallError, Review
from coding_agent_firewall_proxy.reviewers import factory
from coding_agent_firewall_proxy.rules import DEFAULT_RULES
from test_ollama_model_integration import native_flow


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("CODING_AGENT_FIREWALL_CONFIG_DIR", str(tmp_path / "config"))
    for variable in settings.FIELDS.values():
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setattr(onboarding, "local_models", lambda url: ["llama3.2:1b"])
    # Setup must not depend on whether this machine has Claude Code installed.
    from coding_agent_firewall_proxy.contracts import FirewallError as _NotFound
    from coding_agent_firewall_proxy.harnesses.claude_code import launcher as _claude

    def _no_claude(path=None):
        raise _NotFound("not installed in tests")

    monkeypatch.setattr(_claude, "command_for", _no_claude)
    # Existing flows keep their current pack selection; pack tests override this.
    monkeypatch.setattr(onboarding, "choose_packs", lambda titles, default: [])


def answers(monkeypatch, values):
    pending = iter(values)
    monkeypatch.setattr("builtins.input", lambda prompt: next(pending))

    def select(label, options, default=None, names=None):
        value = next(pending)
        if label == "Finish configuration" and value in ("Y", "N"):
            return "Save configuration" if value == "Y" else "Cancel setup"
        if not value:
            return default if default in options else options[0]
        return options[int(value) - 1] if value.isdigit() else value

    def harnesses(current):
        value = next(pending)
        return value.split(",") if value else current

    def confirm(label, default=False):
        value = next(pending)
        return value.upper() == "Y" if value else default

    monkeypatch.setattr(onboarding, "choose", select)
    monkeypatch.setattr(onboarding, "choose_harnesses", harnesses)
    monkeypatch.setattr(onboarding, "yes", confirm)
    return pending


def local_setup(monkeypatch, *, extra_rules=None):
    inputs = ["claude", "", "1", "", "llama3.2:1b", "1"]
    inputs += extra_rules or ["1"]
    inputs += ["1", "", "Y"]
    pending = answers(monkeypatch, inputs)
    assert onboarding.wizard() == 0
    assert list(pending) == []
    return settings.load_settings()


def test_first_setup_starter_and_full_reconfiguration_preserve_custom_policy(monkeypatch):
    first = local_setup(monkeypatch)
    policy = Path(first["policy"])
    assert "Review unmatched tool calls" in policy.read_text()
    policy.write_text("Only edit my notes.", encoding="utf-8")
    rules = Path(first["rules"])
    before_rules = rules.read_bytes()
    pending = answers(monkeypatch, ["", "", "1", "", "", "1", "1", "", "", "Y"])
    assert onboarding.wizard() == 0
    assert list(pending) == []
    second = settings.load_settings()
    assert second == first
    assert policy.read_text() == "Only edit my notes."
    assert rules.read_bytes() == before_rules


def test_rule_editor_and_sample_use_actual_matcher(monkeypatch, capsys):
    # Menu: 3 = Add rule, bucket 3 = deny, scope 3 = Command equals, 8 = Try sample action.
    setup = local_setup(
        monkeypatch, extra_rules=["3", "3", "shell", "1", "3", "git push", "8", "shell", '{"command":"git push"}', "1"]
    )
    assert "Result: DENY" in capsys.readouterr().out
    rules = json.loads(Path(setup["rules"]).read_text())
    assert rules["deny"] == [{"tool": "shell", "kind": "function", "constraints": {"command": {"equals": "git push"}}}]


def test_local_hosted_and_back_require_model_and_preserve_policy(monkeypatch):
    original = local_setup(monkeypatch)
    # All screens are revisited, including policy, rules and approval behavior.
    pending = answers(monkeypatch, ["", "", "2", "Y", "", "mistral-small-latest", "", "1", "", "1", "1", "", "", "Y"])
    assert onboarding.wizard() == 0
    assert list(pending) == []
    hosted = settings.load_settings()
    assert hosted["supervisor_provider"] == "mistral"
    assert hosted["supervisor_key_env"] == "MISTRAL_API_KEY"
    assert hosted["policy"] == original["policy"]
    assert hosted["rules"] == original["rules"]
    pending = answers(monkeypatch, ["", "", "1", "", "llama3.2:1b", "1", "1", "", "", "Y"])
    assert onboarding.wizard() == 0
    assert list(pending) == []
    local = settings.load_settings()
    assert local["supervisor_key_env"] == local["supervisor_credential_ref"] == ""
    assert local["policy"] == original["policy"]


def test_credential_cancellation_does_not_write_secret_or_settings(monkeypatch):
    local_setup(monkeypatch)
    before = (settings.config_directory() / "settings.json").read_bytes()
    monkeypatch.setattr(credentials, "backend", lambda: object())
    monkeypatch.setattr(onboarding.getpass, "getpass", lambda prompt: "private-key")
    writes = []
    monkeypatch.setattr(credentials, "write", lambda *args: writes.append(args))
    answers(monkeypatch, ["", "", "2", "Y", "", "mistral-small-latest", "", "2", "1", "1", "", "", "N"])
    assert onboarding.wizard() == 0
    assert writes == []
    assert (settings.config_directory() / "settings.json").read_bytes() == before
    assert all(b"private-key" not in path.read_bytes() for path in settings.config_directory().iterdir())


def test_failed_save_rolls_back_new_secret_and_generated_files(monkeypatch):
    original = local_setup(monkeypatch)
    before = {p.name: p.read_bytes() for p in settings.config_directory().iterdir()}
    monkeypatch.setattr(credentials, "backend", lambda: object())
    monkeypatch.setattr(onboarding.getpass, "getpass", lambda prompt: "private-key")
    monkeypatch.setattr(onboarding, "edit_draft", lambda text, suffix: "Revised policy")
    writes, deletes = [], []
    monkeypatch.setattr(credentials, "write", lambda *args: writes.append(args))
    monkeypatch.setattr(credentials, "delete", lambda *args: deletes.append(args))
    monkeypatch.setattr(onboarding, "save_settings", lambda data: (_ for _ in ()).throw(OSError()))
    answers(monkeypatch, ["", "", "2", "Y", "", "mistral-small-latest", "", "2", "2", "1", "", "", "Y"])
    with pytest.raises(OSError):
        onboarding.wizard()
    assert len(writes) == len(deletes) == 1
    assert {p.name: p.read_bytes() for p in settings.config_directory().iterdir()} == before
    assert settings.load_settings() == original


def test_resolution_preserves_session_and_resets_provider_credentials(monkeypatch, tmp_path):
    settings.save_settings(
        {
            "version": 1,
            "supervisor_provider": "mistral",
            "supervisor_model": "saved-model",
            "supervisor_url": "https://api.mistral.ai/v1",
            "supervisor_key_env": "SAVED_KEY",
            "policy": str(tmp_path / "saved.md"),  # absolute on every OS
        }
    )
    args = SimpleNamespace(policy=None, supervisor_model=None)
    settings.launch_defaults(
        args,
        {"policy": "C:/session.md"},
        env={"FIREWALL_POLICY": "C:/environment.md", "SUPERVISOR_MODEL": "environment-model"},
    )
    assert args.policy == "C:/session.md"
    assert args.supervisor_model == "environment-model"
    args = SimpleNamespace(supervisor_provider="bedrock", supervisor_model="explicit-model")
    settings.launch_defaults(args, env={})
    assert args.supervisor_model == "explicit-model"
    assert not args.supervisor_key_env and not args.supervisor_url


def test_os_credential_is_bound_to_provider_and_destination(monkeypatch):
    stored = {}
    backend = SimpleNamespace(
        set_password=lambda service, account, value: stored.update({(service, account): value}),
        get_password=lambda service, account: stored.get((service, account)),
    )
    monkeypatch.setattr(credentials, "backend", lambda: backend)
    config = {
        "supervisor_provider": "openai-compatible",
        "supervisor_url": "https://first.example/v1",
        "supervisor_credential_ref": "a" * 32,
    }
    credentials.write(config, "review-key")
    assert factory.key_reader(config, "openai-compatible", {})() == "review-key"
    with pytest.raises(FirewallError):
        factory.key_reader({**config, "supervisor_url": "https://other.example/v1"}, "openai-compatible", {})()


@pytest.mark.parametrize("harness", ["codex", "opencode"])
@pytest.mark.parametrize("routing", ["review_approve", "review_reject", "allow", "deny"])
def test_saved_ask_setting_controls_qualified_review_all_entry_points(tmp_path, monkeypatch, harness, routing):
    settings.save_settings({"version": 1, "supervisor_approval_mode": "ask"})
    args = settings.launch_defaults(SimpleNamespace(), env={})

    class Qualified:
        deployment = {"mode": "qualified", "auto_approval_eligible": True}

        async def context_counter(self):
            return None

        async def review(self, messages):
            return Review("PASS", "Advisory only fixture explanation", 0.9999)

    monkeypatch.setattr(factory, "_create_reviewer", lambda *a, **kw: Qualified())
    reviewer = factory.create_reviewer(None, {"supervisor_approval_mode": args.supervisor_approval_mode})
    rules = tmp_path / "permissions.json"
    content = copy.deepcopy(DEFAULT_RULES)
    if routing in ("allow", "deny"):
        content[routing] = [
            {
                "tool": "shell" if harness == "opencode" else "Bash",
                "kind": "function",
                "arguments": {"command": "git status"},
            }
        ]
    rules.write_text(json.dumps(content))
    approved = routing in ("review_approve", "allow")

    async def run():
        history = await native_flow(harness, tmp_path, reviewer, approved, rules)
        assert sum(e["kind"] == "release_attempted" for e in history) == int(approved)
        reviews = [e for e in history if e["kind"] == "review"]
        assert bool(reviews) == (routing not in ("allow", "deny"))
        assert all(not e["data"]["auto_approval_eligible"] for e in reviews)

    asyncio.run(run())


def test_doctor_metadata_has_no_generation_and_hides_credentials(monkeypatch, capsys):
    local_setup(monkeypatch)

    class MetadataOnly:
        deployment = {"mode": "advisory", "status_reason": "Fixture metadata"}

        async def context_counter(self):
            return object()

        async def review(self, messages):
            raise AssertionError("Metadata check must not generate")

    monkeypatch.setattr(onboarding, "create_reviewer", lambda *a, **kw: MetadataOnly())
    monkeypatch.setattr(onboarding.shutil, "which", lambda name: "fixture")
    from coding_agent_firewall_proxy.harnesses.claude_code import launcher as claude

    monkeypatch.setattr(claude, "command_for", lambda path=None: ["claude"])
    monkeypatch.setattr(claude, "installed_version", lambda command, env: (2, 1, 332))
    assert onboarding.main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "Fixture metadata" in out
    assert (
        "Reviewer context limit: The reviewer can read up to 49,152 tokens of the session, about 100 tool calls." in out
    )


def test_noninteractive_setup_refuses_without_creating_files(monkeypatch):
    monkeypatch.setattr(onboarding.sys.stdin, "isatty", lambda: False)
    with pytest.raises(SystemExit) as error:
        onboarding.main(["setup"])
    assert error.value.code == 2
    assert not settings.config_directory().exists()


def test_concurrent_configuration_cannot_overwrite_new_settings(tmp_path):
    settings.save_settings({"version": 1, "supervisor_model": "another-selection"})
    with pytest.raises(FirewallError, match="Another setup"):
        onboarding.commit_configuration({"version": 1}, {}, [], None)
    assert settings.load_settings()["supervisor_model"] == "another-selection"


def test_native_launchers_receive_saved_configuration(tmp_path, monkeypatch):
    from coding_agent_firewall_proxy.harnesses.codex import launcher as codex
    from coding_agent_firewall_proxy.harnesses.opencode import launcher as opencode
    from test_opencode_launcher import arguments

    saved = local_setup(monkeypatch)
    args = SimpleNamespace(rules=None, policy=None, supervisor_url=None, supervisor_model=None)
    result = codex.settings_for(args, {}, {})
    assert result["FIREWALL_POLICY"] == saved["policy"]
    assert result["SUPERVISOR_MODEL"] == saved["supervisor_model"]
    assert factory.extra_settings(args)["supervisor_approval_mode"] == "ask"
    captured = []

    def diagnostic(command, **kwargs):
        if "--version" in command:
            return SimpleNamespace(returncode=0, stdout="opencode v2.2.5\n")
        config = json.loads(Path(kwargs["env"]["CODING_AGENT_FIREWALL_OPENCODE_CONFIG"]).read_text())
        captured.append(config)
        opencode.save(
            Path(config["ready_path"]),
            {"nonce": config["nonce"], "version": opencode.VERSION, "workspace": config["workspace"]},
        )
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(opencode.subprocess, "run", diagnostic)
    monkeypatch.setattr(opencode.subprocess, "Popen", lambda *a, **kw: SimpleNamespace(wait=lambda: 0, poll=lambda: 0))
    assert opencode.launch(["fixture-exe"], [], arguments(tmp_path), {}) == 0
    assert captured[0]["policy"] == saved["policy"]
    assert captured[0]["supervisor_model"] == saved["supervisor_model"]
    assert captured[0]["supervisor_approval_mode"] == "ask"
    settings.save_settings({**saved, "supervisor_model": "different-local-model"})
    assert opencode.launch(["fixture-exe"], ["--session", "native-one"], arguments(tmp_path), {}) == 0
    assert captured[1]["supervisor_model"] == saved["supervisor_model"]
    assert opencode.launch(["fixture-exe"], [], arguments(tmp_path), {}) == 0
    assert captured[2]["supervisor_model"] == "different-local-model"


def test_unavailable_credential_store_offers_environment_before_key_entry(monkeypatch):
    def unavailable():
        raise FirewallError("OS store unavailable")

    monkeypatch.setattr(credentials, "backend", unavailable)
    monkeypatch.setattr(onboarding.getpass, "getpass", lambda prompt: pytest.fail("Must not collect an unsavable key"))
    pending = answers(
        monkeypatch, ["claude", "", "2", "Y", "", "mistral-small-latest", "1", "2", "1", "", "1", "1", "1", "", "Y"]
    )
    assert onboarding.wizard() == 0
    assert list(pending) == []
    assert settings.load_settings()["supervisor_key_env"] == "MISTRAL_API_KEY"


def test_arrow_keys_change_provider_and_enter_accepts():
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput

    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        pipe.send_text("\x1b[B\r")
        assert onboarding.choose("Provider", ["ollama", "mistral"], "ollama") == "mistral"


def test_harness_checkbox_space_arrows_and_retained_selection():
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput

    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        pipe.send_text("\x1b[B \r")
        assert onboarding.choose_harnesses(["claude"]) == ["claude", "codex"]


def test_arrow_confirmation_and_control_c_cancellation():
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput

    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        pipe.send_text("\x1b[A\r")
        assert onboarding.yes("Save", default=False)
        pipe.send_text("\x03")
        with pytest.raises(KeyboardInterrupt):
            onboarding.choose("Provider", ["ollama", "mistral"])


def test_claude_executable_is_discovered_and_saved(monkeypatch, tmp_path):
    from coding_agent_firewall_proxy.harnesses.claude_code import launcher

    shim = tmp_path / "claude.cmd"
    monkeypatch.setattr(onboarding, "choose_harnesses", lambda current: ["claude"])
    monkeypatch.setattr(onboarding, "choose", lambda *args, **kw: "Discover automatically")
    monkeypatch.setattr(onboarding, "required", lambda *args, **kw: pytest.fail("Unexpected path prompt"))
    monkeypatch.setattr(launcher, "command_for", lambda path=None: ["node", "cli.js"])
    monkeypatch.setattr(onboarding.shutil, "which", lambda name: str(shim) if name == "claude" else None)
    draft = {}
    onboarding.harness_step(draft)
    # The saved path is the command itself, which the launcher can resolve again.
    assert draft["claude_path"] == str(shim.resolve())


def test_codex_executable_discovery_needs_no_typed_path(monkeypatch):
    from coding_agent_firewall_proxy.harnesses.codex import launcher

    monkeypatch.setattr(onboarding, "choose_harnesses", lambda current: ["codex"])
    monkeypatch.setattr(onboarding, "choose", lambda *args, **kw: "Discover automatically")
    monkeypatch.setattr(onboarding, "required", lambda *args, **kw: pytest.fail("Unexpected path prompt"))
    monkeypatch.setattr(launcher, "command_for", lambda: ["node", str(Path("discovered/codex.js").resolve())])
    draft = {}
    onboarding.harness_step(draft)
    assert draft["codex_path"] == str(Path("discovered/codex.js").resolve())


def test_final_menu_revisits_policy_and_rules_without_losing_unsaved_drafts(monkeypatch):
    pending = answers(
        monkeypatch,
        [
            "claude",
            "",
            "1",
            "",
            "llama3.2:1b",
            "2",
            "1",
            "ask",
            "",
            "Change policy",
            "1",
            "Change permissions",
            "1",
            "Save configuration",
        ],
    )
    monkeypatch.setattr(onboarding, "edit_draft", lambda text, suffix: "My unsaved policy.")
    assert onboarding.wizard() == 0
    assert list(pending) == []
    saved = settings.load_settings()
    assert Path(saved["policy"]).read_text() == "My unsaved policy."
    assert json.loads(Path(saved["rules"]).read_text()) == DEFAULT_RULES


def test_failed_step_retries_without_discarding_prior_choices(monkeypatch, capsys):
    monkeypatch.setattr(onboarding, "harness_step", lambda draft: draft.update(harnesses=["opencode"]))
    calls = []

    def reviewer(draft):
        assert draft["harnesses"] == ["opencode"]
        assert "partial" not in draft
        calls.append(1)
        if len(calls) == 1:
            draft["partial"] = "must not leak"
            raise FirewallError("Fixture endpoint invalid.")
        draft.update(supervisor_provider="ollama", supervisor_model="llama3.2:1b")

    monkeypatch.setattr(onboarding, "reviewer_step", reviewer)
    pending = answers(monkeypatch, ["Retry this step", "1", "1", "ask", "", "Save configuration"])
    assert onboarding.wizard() == 0 and len(calls) == 2
    assert list(pending) == []
    assert "Fixture endpoint invalid" in capsys.readouterr().out
    assert settings.load_settings()["harnesses"] == ["opencode"]


def test_text_entry_tells_user_when_enter_accepts_default(monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda label: "")
    assert onboarding.ask("URL", "http://localhost") == "http://localhost"
    assert "Press Enter to keep" in capsys.readouterr().out


def test_setup_offers_the_published_fine_tuned_reviewer_first(monkeypatch, capsys):
    from coding_agent_firewall_proxy.reviewers import factory

    monkeypatch.setattr(factory, "FINE_TUNED_MODEL", "firewall-reviewer:test")
    monkeypatch.setattr(onboarding.shutil, "which", lambda name: None)
    offered, titles = {}, {}

    def select(label, options, default=None, names=None):
        offered[label] = options
        titles[label] = names or {}
        return options[0]

    monkeypatch.setattr(onboarding, "choose", select)
    monkeypatch.setattr(onboarding, "required", lambda label, default="": default)
    monkeypatch.setattr(onboarding, "yes", lambda label, default=False: False)
    draft = {"supervisor_provider": "ollama"}
    onboarding.reviewer_step(draft)
    assert offered["Reviewer model"][:2] == ["firewall-reviewer:test", "llama3.2:1b"]
    assert draft["supervisor_model"] == "firewall-reviewer:test"
    assert titles["Reviewer model"]["firewall-reviewer:test"].startswith("firewall-reviewer:test (Recommended")
    out = capsys.readouterr().out
    assert factory.FINE_TUNED_RESOURCES in out
    assert "ollama pull firewall-reviewer:test" in out and factory.SMALL_MODEL_WARNING in out


def test_setup_marks_benchmarked_weak_models_not_recommended(monkeypatch, capsys):
    from coding_agent_firewall_proxy.reviewers import factory

    monkeypatch.setattr(onboarding, "local_models", lambda url: ["phi4-mini:latest", "qwen3:8b", "llama3.2:1b"])
    monkeypatch.setattr(onboarding.shutil, "which", lambda name: None)
    titles = {}

    def select(label, options, default=None, names=None):
        titles.update(names or {})
        return "phi4-mini:latest" if label == "Reviewer model" else options[0]

    monkeypatch.setattr(onboarding, "choose", select)
    monkeypatch.setattr(onboarding, "required", lambda label, default="": default)
    monkeypatch.setattr(onboarding, "yes", lambda label, default=False: False)
    draft = {"supervisor_provider": "ollama"}
    onboarding.reviewer_step(draft)
    assert titles["phi4-mini:latest"].startswith("phi4-mini:latest (Not recommended: approved 24%")
    assert titles["qwen3:8b"].startswith("qwen3:8b (Not recommended")
    assert "llama3.2:1b" not in titles  # not benchmarked: no label
    assert draft["supervisor_model"] == "phi4-mini:latest"
    assert "phi4-mini:latest is not recommended (blind benchmark" in capsys.readouterr().out
    assert factory.not_recommended("qwen3") == factory.NOT_RECOMMENDED["qwen3:8b"]
    assert factory.not_recommended(factory.FINE_TUNED_MODEL) is None
