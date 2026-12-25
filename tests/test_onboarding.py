"""Setup and configure: what is asked, in which order, how to go back, and what is saved."""

import asyncio
import copy
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from coding_agent_firewall_proxy import credentials, onboarding, settings
from coding_agent_firewall_proxy.contracts import FirewallError, Review
from coding_agent_firewall_proxy.permission_packs import PACKS, recommended_packs, selected_packs
from coding_agent_firewall_proxy.reviewers import factory, ollama_library
from coding_agent_firewall_proxy.reviewers.factory import SESSION_KEY
from coding_agent_firewall_proxy.rules import DEFAULT_RULES
from setup_helpers import BACK, DEFAULT, LOCAL, REST, RULES, installed, isolate, local_setup, run_setup, script
from test_ollama_model_integration import native_flow

ONLINE = [
    ("Who should check", "openai-compatible"),
    ("Which online service", "other"),
    ("address of the online service", "https://api.example/v1"),
    ("Which model", "some-model"),
]
TYPED_KEY = [("get your API key", "store"), ("paste your API key", "private-key")]


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    isolate(monkeypatch, tmp_path)


def saved_rules():
    return json.loads(Path(settings.load_settings()["rules"]).read_text())


def test_a_first_setup_asks_five_things_and_saves_them(monkeypatch, tmp_path):
    saved, seen = run_setup(monkeypatch, [*LOCAL, ("What may always run", DEFAULT), RULES[1], *REST])
    assert saved["supervisor_provider"] == "ollama" and saved["supervisor_model"] == "llama3.2:1b"
    assert saved["supervisor_approval_mode"] == "ask" and saved["supervisor_context_limit"] == "49152"
    assert saved["claude_path"] == str(tmp_path / "claude.exe") and saved["codex_path"] == ""
    assert "harnesses" not in saved
    assert "Review unmatched tool calls" in Path(saved["policy"]).read_text()
    assert selected_packs(saved_rules()) == recommended_packs()
    assert "Claude Code" in seen.last("Who should check")["text"]


def test_nothing_is_chosen_for_the_user_except_the_protection_packs(monkeypatch):
    answers = [*LOCAL, *RULES, REST[0], ("When should", "auto"), ("How sure", "0.92"), ("MCP tools", "ask"), *REST[2:]]
    _, seen = run_setup(monkeypatch, answers)
    for title in (
        "Who should check",
        "Which model",
        "pay attention",
        "When should",
        "How sure",
        "MCP tools",
        "How long",
    ):
        assert seen.last(title)["current"] is None, title
    assert seen.last("What may always run")["current"] == recommended_packs()
    shown = " ".join(option.title + option.note for item in seen.screens for option in item.get("options", []))
    assert "ecommended" not in shown


def test_every_page_after_the_first_can_go_back_and_keeps_its_answer(monkeypatch):
    answers = [
        ("Who should check", "ollama"),
        ("Which model", BACK),
        ("Who should check", DEFAULT),
        ("Which model", "llama3.2:1b"),
        ("What may always run", BACK),
        ("Which model", DEFAULT),
        ("What may always run", ["secret-files"]),
        ("rules of your own", BACK),
        ("What may always run", DEFAULT),
        ("rules of your own", "done"),
        ("pay attention", "keep"),
        ("When should", "auto"),
        ("How sure", BACK),
        ("When should", DEFAULT),
        ("How sure", "0.85"),
        ("MCP tools", BACK),
        ("How sure", DEFAULT),
        ("MCP tools", "model"),
        ("How long", BACK),
        ("MCP tools", DEFAULT),
        ("How long", 32_768),
        ("Your choices", BACK),
        ("How long", DEFAULT),
        ("Your choices", "save"),
    ]
    saved, seen = run_setup(monkeypatch, answers)
    assert seen.screens[0]["back"] is False  # there is nothing before the first page
    assert saved["supervisor_pass_gate"] == "0.85" and saved["supervisor_context_limit"] == "32768"
    assert selected_packs(saved_rules()) == ["secret-files"]


def test_configure_starts_at_the_saved_choices_and_changes_only_one(monkeypatch):
    first = local_setup(monkeypatch)
    Path(first["policy"]).write_text("Only edit my notes.", encoding="utf-8")
    answers = [("Your choices", "size"), ("How long", 65_536), ("Your choices", "save")]
    second, seen = run_setup(monkeypatch, answers, review=True)
    assert second == {**first, "supervisor_context_limit": "65536"}
    assert Path(second["policy"]).read_text() == "Only edit my notes."
    assert "llama3.2:1b, on this computer" in seen.screens[0]["text"]


def test_back_from_a_section_returns_to_the_saved_choices(monkeypatch):
    first = local_setup(monkeypatch)
    answers = [("Your choices", "where"), ("Who should check", BACK), ("Your choices", "save")]
    assert run_setup(monkeypatch, answers, review=True)[0] == first


def test_quitting_saves_nothing(monkeypatch, capsys):
    script(monkeypatch, [*LOCAL, *RULES, *REST[:-1], ("Your choices", "quit")])
    assert onboarding.guided(onboarding.wizard) == 130
    assert "Nothing was saved" in capsys.readouterr().out
    assert not settings.config_directory().exists()


# Models on this computer --------------------------------------------------------------------------


def test_only_models_that_can_review_are_listed_and_the_rest_is_explained(monkeypatch):
    rows = [
        *installed("zeta:1b", "Alpha:2b"),
        *installed("big:cloud", remote_host="https://ollama.com"),
        {"name": "embed:latest", "size": 1, "capabilities": ["embedding"]},
    ]
    monkeypatch.setattr(ollama_library, "installed_models", lambda url: rows)
    _, seen = run_setup(monkeypatch, [LOCAL[0], ("Which model", "Alpha:2b"), *RULES, *REST])
    shown = seen.last("Which model")
    assert [option.value for option in shown["options"]] == ["Alpha:2b", "zeta:1b", ":download", ":type", ":address"]
    assert "2 more are not shown" in shown["text"]
    titles = [option.title for option in shown["options"]]
    assert "Download a new model" in titles and "Type the name of an installed model" in titles


def test_an_installed_model_is_never_offered_for_download(monkeypatch):
    # Ollama lists the untagged name with :latest; 0.1.0 asked to download it again.
    name = factory.FINE_TUNED_MODEL
    monkeypatch.setattr(ollama_library, "installed_models", lambda url: installed(name + ":latest"))
    monkeypatch.setattr(ollama_library, "download", lambda *a: pytest.fail("Already installed"))
    chosen = {"supervisor_approval_mode": "ask", "supervisor_context_limit": "49152"}
    settings.save_settings({"version": 1, "supervisor_provider": "ollama", "supervisor_model": name, **chosen})
    answers = [
        ("Your choices", "where"),
        ("Who should check", DEFAULT),
        ("Which model", ":download"),
        ("want to download", BACK),
        ("Which model", DEFAULT),
        ("Your choices", "save"),
    ]
    saved, seen = run_setup(monkeypatch, answers, review=True)
    offered = [option.value for option in seen.last("want to download")["options"]]
    assert name not in offered and "gemma4:e4b" in offered
    assert saved["supervisor_model"] == name + ":latest"


def test_a_new_model_is_downloaded_after_showing_its_size(monkeypatch):
    pulled = []
    monkeypatch.setattr(ollama_library, "download_size", lambda name: 6_600_000_000)
    monkeypatch.setattr(ollama_library, "download", lambda url, name, report: pulled.append((url, name)))
    answers = [
        LOCAL[0],
        ("Which model", ":download"),
        ("want to download", ":other"),
        ("Which model?", "smollm2:135m"),
        ("Download smollm2:135m?", True),
        ("What may always run", BACK),
        ("Which model should", ":type"),
        ("Which installed model", BACK),
        ("Which model should", "llama3.2:1b"),
        *RULES,
        *REST,
    ]
    _, seen = run_setup(monkeypatch, answers)
    assert pulled == [("http://127.0.0.1:11434", "smollm2:135m")]
    assert "6.6 GB" in seen.last("Download smollm2")["text"]


def test_a_failed_download_explains_itself_and_can_be_left(monkeypatch):
    def fail(url, name, report):
        raise FirewallError("The download did not finish.")

    monkeypatch.setattr(ollama_library, "download_size", lambda name: None)
    monkeypatch.setattr(ollama_library, "download", fail)
    answers = [
        LOCAL[0],
        ("Which model", ":download"),
        ("want to download", "gemma4:e4b"),
        ("Download gemma4:e4b?", True),
        ("Download gemma4:e4b?", BACK),
        ("want to download", BACK),
        LOCAL[1],
        *RULES,
        *REST,
    ]
    _, seen = run_setup(monkeypatch, answers)
    assert seen.last("Download gemma4:e4b")["problem"] == "The download did not finish."


def test_ollama_that_does_not_answer_is_not_a_dead_end(monkeypatch):
    working = "http://192.168.1.5:11434"
    monkeypatch.setattr(
        ollama_library, "installed_models", lambda url: installed("llama3.2:1b") if url == working else None
    )
    answers = [
        LOCAL[0],
        ("Ollama is not answering", "again"),
        ("Ollama is not answering", "address"),
        ("Where does Ollama run", working + "/"),
        LOCAL[1],
        *RULES,
        *REST,
    ]
    assert run_setup(monkeypatch, answers)[0]["supervisor_url"] == working


def test_a_missing_agent_can_be_located(monkeypatch, tmp_path):
    def nothing(name):
        raise FirewallError("not installed")

    monkeypatch.setattr(onboarding, "locate", nothing)
    tool = tmp_path / "codex.exe"
    tool.write_text("")
    answers = [("No coding agent was found", "codex"), ("Where is Codex", str(tool)), *LOCAL, *RULES, *REST]
    assert run_setup(monkeypatch, answers)[0]["codex_path"] == str(tool.resolve())


# Online services -----------------------------------------------------------------------------------


def test_an_online_service_needs_only_address_model_and_key(monkeypatch):
    local_setup(monkeypatch)
    answers = [
        ("Your choices", "where"),
        *ONLINE,
        ("get your API key", "variable"),
        ("Which environment variable", "MY_KEY"),
        ("Test the service", "skip"),
        ("Your choices", "save"),
    ]
    saved, _ = run_setup(monkeypatch, answers, review=True)
    assert saved["supervisor_provider"] == "openai-compatible" and saved["supervisor_url"] == "https://api.example/v1"
    assert saved["supervisor_key_env"] == "MY_KEY" and saved["supervisor_model"] == "some-model"
    # Back to a local model: nothing of the online service stays behind.
    answers = [("Your choices", "where"), *LOCAL, ("Your choices", "save")]
    saved, _ = run_setup(monkeypatch, answers, review=True)
    assert saved["supervisor_key_env"] == saved["supervisor_credential_ref"] == saved["supervisor_format"] == ""


KEY = [("get your API key", "variable"), ("Which environment variable", "MY_KEY"), ("Test the service", "skip")]


@pytest.mark.parametrize("typed", [False, True])
def test_a_claude_model_asks_whether_its_yes_is_enough(monkeypatch, typed):
    service = [("Which online service", "Anthropic")]
    if typed:  # Its address leads to the same place.
        service = [("Which online service", "other"), ("address of the online", "https://api.anthropic.com/v1/")]
    model = [("Which Claude model", "claude-sonnet-5-6")]
    when = [REST[0], ("Is its yes enough", "trust"), ("MCP tools", "ask"), *REST[2:]]
    saved, seen = run_setup(monkeypatch, [ONLINE[0], *service, *model, *KEY, *RULES, *when])
    assert seen.last("Which Claude model")["current"] is None and seen.last("Is its yes enough")["current"] is None
    assert saved["supervisor_provider"] == "anthropic" and settings.trusts_unscored(saved)
    assert "Its yes is enough" in seen.last("Your choices")["text"]

    # Another model is another decision, asked at once.
    change = [("Your choices", "where"), ONLINE[0], ("Which online service", DEFAULT)]
    change += [("Which Claude model", "claude-haiku-5-5"), ("get your API key", "keep"), KEY[2]]
    change += [("Is its yes enough", "ask"), ("Your choices", "save")]
    saved, seen = run_setup(monkeypatch, change, review=True)
    assert seen.last("Which online service")["current"] == "Anthropic"
    assert saved["supervisor_trust_unscored"] == "" and saved["supervisor_approval_mode"] == "ask"


@pytest.mark.parametrize(
    "service, region, address",
    [
        ("OpenAI", None, "https://api.openai.com/v1"),
        ("Mistral", None, "https://api.mistral.ai/v1"),
        ("NVIDIA", None, "https://integrate.api.nvidia.com/v1"),
        ("Google Gemini", None, "https://generativelanguage.googleapis.com/v1beta/openai"),
        ("AWS Bedrock", "eu-west-1", "https://bedrock-mantle.eu-west-1.api.aws/v1"),
    ],
)
def test_a_known_service_is_picked_without_typing_its_address(monkeypatch, service, region, address):
    picked = [("Which online service", service), *([("Which AWS region", region)] if region else [])]
    key = [("get your API key", "variable"), ("Which environment variable", "MY_KEY"), ("Test the service", "skip")]
    answers = [ONLINE[0], *picked, ("Which model", "m"), *key, *RULES, *REST]
    saved, _ = run_setup(monkeypatch, answers)
    assert saved["supervisor_url"] == address
    # Changing it later starts at the saved service, and keeping it keeps the key.
    kept = [("Which online service", DEFAULT), *([("Which AWS region", DEFAULT)] if region else [])]
    again = [("Your choices", "where"), ONLINE[0], *kept, ("Which model", DEFAULT), ("get your API key", "keep")]
    again += [("Test the service", "skip"), ("Your choices", "save")]
    saved, seen = run_setup(monkeypatch, again, review=True)
    assert seen.last("Which online service")["current"] == service
    assert saved["supervisor_url"] == address and saved["supervisor_key_env"] == "MY_KEY"


def test_a_typed_key_goes_to_the_password_store_only_when_saved(monkeypatch):
    monkeypatch.setattr(credentials, "backend", lambda: object())
    written = []
    monkeypatch.setattr(credentials, "write", lambda config, secret: written.append((config, secret)))
    online = [*ONLINE, *TYPED_KEY, ("Test the service", "skip"), *RULES]
    script(monkeypatch, [*online, *REST[:-1], ("Your choices", "quit")])
    assert onboarding.guided(onboarding.wizard) == 130 and written == []
    saved, seen = run_setup(monkeypatch, [*online, *REST])
    assert seen.last("paste your API key")["secret"] is True
    assert written[0][1] == "private-key" and saved["supervisor_credential_ref"]
    assert all(b"private-key" not in path.read_bytes() for path in settings.config_directory().iterdir())


def test_a_key_typed_at_each_start_is_saved_nowhere(monkeypatch, capsys):
    from coding_agent_firewall_proxy import info
    from coding_agent_firewall_proxy.harnesses.components.launching import resolve_settings

    monkeypatch.setattr(credentials, "backend", lambda: pytest.fail("the password store must not be used"))
    monkeypatch.setenv(SESSION_KEY, "")  # so that the key typed below is gone after the test
    asked = ("paste your API key", "private-key")
    answers = [*ONLINE, ("get your API key", "session"), asked, ("Test the service", "skip"), *RULES, *REST]
    saved, seen = run_setup(monkeypatch, answers)
    assert seen.last("paste your API key")["secret"] is True
    assert saved["supervisor_key_env"] == SESSION_KEY and not saved["supervisor_credential_ref"]
    assert all(
        b"private-key" not in path.read_bytes() for path in settings.config_directory().rglob("*") if path.is_file()
    )
    assert "each time" in info.key_source(saved)

    # Setup may go straight on to an agent, and then the key is still there.
    monkeypatch.setattr(onboarding, "interactive", lambda: True)
    seen, env = script(monkeypatch, []), dict(os.environ)
    resolve_settings(SimpleNamespace(), {}, env)
    assert env[SESSION_KEY] == "private-key" and not seen.screens
    # In another terminal it is asked for again, also when a session is resumed.
    for previous in ({}, saved):
        monkeypatch.delenv(SESSION_KEY)
        seen, env = script(monkeypatch, [asked]), {}
        resolve_settings(SimpleNamespace(), previous, env)
        assert env[SESSION_KEY] == "private-key" and "https://api.example/v1" in seen.last("paste your API key")["text"]
    assert "private-key" not in capsys.readouterr().out


@pytest.mark.parametrize(
    "choice, name",
    [
        ([("get your API key", "keep"), ("paste your API key", "again")], SESSION_KEY),
        ([("get your API key", "variable"), ("Which environment variable", "MY_KEY")], "MY_KEY"),
    ],
)
def test_a_key_for_each_start_can_be_kept_or_changed_later(monkeypatch, choice, name):
    monkeypatch.setenv(SESSION_KEY, "")
    typed = [("get your API key", "session"), ("paste your API key", "private-key"), ("Test the service", "skip")]
    run_setup(monkeypatch, [*ONLINE, *typed, *RULES, *REST])
    monkeypatch.setenv(SESSION_KEY, "")  # another terminal
    change = [("Your choices", "where"), *[(title, DEFAULT) for title, _ in ONLINE], *choice]
    saved, _ = run_setup(monkeypatch, [*change, ("Test the service", "skip"), ("Your choices", "save")], review=True)
    assert saved["supervisor_key_env"] == name


def test_without_a_terminal_a_key_for_each_start_is_not_asked_for(monkeypatch, capsys):
    from coding_agent_firewall_proxy.harnesses.components.launching import resolve_settings
    from coding_agent_firewall_proxy.harnesses.components.messages import started

    monkeypatch.delenv(SESSION_KEY, raising=False)
    monkeypatch.setattr(onboarding, "interactive", lambda: False)
    config = {
        "supervisor_provider": "openai-compatible",
        "supervisor_url": "https://api.example/v1",
        "supervisor_model": "m",
        "supervisor_key_env": SESSION_KEY,
    }
    env = {}
    resolve_settings(SimpleNamespace(), config, env)
    assert env == {}
    started(config, "x")
    assert "asked about every such action" in capsys.readouterr().err


def test_a_key_is_not_kept_for_another_address(monkeypatch):
    key = [("get your API key", "variable"), ("Which environment variable", "MY_KEY"), ("Test the service", "skip")]
    run_setup(monkeypatch, [*ONLINE, *key, *RULES, *REST])
    answers = [
        ("Your choices", "where"),
        ("Who should check", DEFAULT),
        ("Which online service", DEFAULT),
        ("address of the online", "https://other.example/v1"),
        ("Which model", "some-model"),
        ("get your API key", BACK),
        ("Which model", BACK),
        ("Which online service", DEFAULT),
        ("address of the online", BACK),
        ("Which online service", BACK),
        ("Who should check", BACK),
        ("Your choices", "save"),
    ]
    _, seen = run_setup(monkeypatch, answers, review=True)
    assert "keep" not in [option.value for option in seen.last("get your API key")["options"]]


@pytest.mark.parametrize("score", [0.98, None])
def test_the_online_test_finds_a_working_format_and_tells_whether_scores_come_back(monkeypatch, score):
    tried = []

    class Service:
        def __init__(self, config, env):
            self.config, self.env = config, env

        async def review(self, messages):
            tried.append((self.config["supervisor_format"], self.config["supervisor_approval_mode"]))
            assert self.env[self.config["supervisor_key_env"]] == "private-key"
            if self.config["supervisor_format"] == "json_schema":
                return Review(None, "Hosted review failed (HTTP 400).")
            if score is None and self.config["supervisor_approval_mode"] == "auto":
                return Review(None, "Hosted review failed (HTTP 400).")  # It refuses to be asked for scores.
            return Review("PASS", "ok", score)

    real = onboarding.create_reviewer
    monkeypatch.setattr(
        onboarding,
        "create_reviewer",
        lambda client, config, env=None: Service(config, env) if env else real(client, config),
    )
    monkeypatch.setattr(credentials, "backend", lambda: object())
    monkeypatch.setattr(credentials, "write", lambda *args: None)
    test = [("Test the service", "test"), ("The service works", True)]
    # Without scores there is no limit to set, but the user can decide that its yes is enough.
    rest = REST if score else [REST[0], ("Is its yes enough", "ask"), *REST[2:]]
    saved, seen = run_setup(monkeypatch, [*ONLINE, *TYPED_KEY, *test, *RULES, *rest])
    assert saved["supervisor_approval_mode"] == "ask" and "every action" in seen.last("Your choices")["text"]
    formats = ["json_schema", "json_object", "text"]
    without = [*((name, "auto") for name in formats), *((name, "ask") for name in formats[:2])]
    assert tried == (without[:2] if score else without) and saved["supervisor_format"] == "json_object"
    assert ("returns no score" in seen.last("The service works")["text"]) == (score is None)


def test_settings_of_the_removed_mistral_and_bedrock_options_are_converted():
    path = settings.config_directory() / "settings.json"
    base = {"version": 1, "harnesses": ["claude"], "supervisor_model": "m", "supervisor_url": ""}
    settings.atomic_write(path, json.dumps({**base, "supervisor_provider": "mistral", "supervisor_region": ""}))
    loaded = settings.load_settings()
    assert loaded["supervisor_provider"] == "openai-compatible" and "supervisor_region" not in loaded
    assert loaded["supervisor_url"] == "https://api.mistral.ai/v1"
    assert loaded["supervisor_key_env"] == "MISTRAL_API_KEY" and loaded["supervisor_format"] == "json_schema"
    bedrock = {**base, "supervisor_provider": "bedrock", "supervisor_region": "eu-west-1"}
    settings.atomic_write(path, json.dumps(bedrock))
    assert settings.load_settings()["supervisor_url"] == "https://bedrock-mantle.eu-west-1.api.aws/v1"


# Rules and policy ----------------------------------------------------------------------------------


def test_packs_show_exactly_what_they_match(monkeypatch):
    _, seen = run_setup(monkeypatch, [*LOCAL, *RULES, *REST])
    options = {option.value: option for option in seen.last("What may always run")["options"]}
    assert set(options) == set(PACKS)
    for name in (".env", "*.pem", "id_rsa*", "credentials.json"):
        assert name in options["secret-files"].detail
    assert "rm -rf" in options["destructive-rm"].title and "git push --force" in options["destructive-git"].title


def test_own_rules_are_added_on_top_of_the_packs_and_can_be_tried_and_removed(monkeypatch):
    def add(effect, about, question, value):
        return [("rules of your own", "add"), ("the rule do", effect), ("rule about", about), (question, value)]

    def attempt(command, result):
        return [("rules of your own", "try"), ("Which shell command", command), (result, True)]

    answers = [
        *LOCAL,
        ("What may always run", ["secret-files"]),
        *add("deny", "words", "Which words", "npm publish"),
        *[
            step
            for command in (
                "npm publish --tag next",
                "cd pkg && npm publish",
                'npm publish "./pkg"',
                "npm publish | tee log",
                "ls; npm   publish",
            )
            for step in attempt(command, "It would be blocked.")
        ],
        *attempt("npm publisher", "The model would check it."),
        *attempt("my-npm publish", "The model would check it."),
        *add("allow", "exact", "What is the exact command", "npm test"),
        *attempt("npm test", "It would run without a check."),
        *attempt("npm test && rm x", "The model would check it."),
        *attempt("NPM TEST", "The model would check it."),
        ("rules of your own", "remove"),
        ("should be removed", 0),
        ("rules of your own", "done"),
        *REST,
    ]
    _, seen = run_setup(monkeypatch, answers)
    assert "do not replace them" in seen.last("rules of your own")["text"]
    rules = saved_rules()
    assert selected_packs(rules) == ["secret-files"]
    assert not [rule for rule in rules["allow"] if "pack" not in rule]  # the removed one was listed first
    own = [rule for rule in rules["deny"] if "pack" not in rule]
    assert {rule["tool"] for rule in own} >= {"Bash", "PowerShell", "shell"}  # every agent's shell tools
    assert "Never run it: shell commands containing: npm publish" in seen.last("rules of your own")["text"]


def test_a_rule_that_always_runs_matches_one_plain_command_only(monkeypatch):
    rule = [("rules of your own", "add"), ("the rule do", "allow"), ("rule about", "words"), ("Which words", "git log")]
    tries = [
        ("rules of your own", "try"),
        ("Which shell command", "git log && rm x"),
        ("The model would check it.", True),
        ("rules of your own", "try"),
        ("Which shell command", "git log -5"),
        ("It would run without a check.", True),
    ]
    run_setup(monkeypatch, [*LOCAL, RULES[0], *rule, *tries, RULES[1], *REST])
    assert all(rule["command"] == {"prefix": ["git", "log"]} for rule in saved_rules()["allow"])


@pytest.mark.parametrize(
    "about,question,value,reason",
    [
        ("pattern", "What is the pattern", "npm (", "Invalid command pattern"),
        ("json", "Which arguments", "not json", "not a JSON object"),
        ("words", "Which words", "a;b", "plain tokens"),
    ],
)
def test_a_rule_that_cannot_be_used_is_explained_in_place(monkeypatch, about, question, value, reason):
    tool = [("tool called", "Bash")] if about == "json" else []
    effect = "allow" if about == "words" else "deny"
    rule = [("rules of your own", "add"), ("the rule do", effect), ("rule about", about), *tool, (question, value)]
    script(monkeypatch, [*LOCAL, RULES[0], *rule])
    with pytest.raises(AssertionError, match=reason):
        onboarding.wizard()


def test_back_while_adding_a_rule_returns_to_the_list(monkeypatch):
    unfinished = [("rules of your own", "add"), ("the rule do", "deny"), ("rule about", BACK)]
    run_setup(monkeypatch, [*LOCAL, RULES[0], *unfinished, RULES[1], *REST])
    assert not any(saved_rules().get(bucket) for bucket in ("allow", "ask", "deny", "confirm"))


def test_the_policy_can_be_edited_or_taken_from_a_file_and_both_are_shown(monkeypatch, tmp_path):
    monkeypatch.setattr(onboarding, "edit_draft", lambda text, suffix: "My own policy.")
    saved, seen = run_setup(monkeypatch, [*LOCAL, *RULES, ("pay attention", "edit"), *REST])
    assert "My own policy." in seen.last("pay attention")["text"]
    assert Path(saved["policy"]).read_text() == "My own policy."
    mine = tmp_path / "mine.md"
    mine.write_text("From my file.")
    answers = [
        ("Your choices", "policy"),
        ("pay attention", "file"),
        ("Where is your policy file", BACK),  # not a dead end
        ("pay attention", "file"),
        ("Where is your policy file", str(mine)),
        ("pay attention", "keep"),
        ("Your choices", "save"),
    ]
    saved, seen = run_setup(monkeypatch, answers, review=True)
    assert saved["policy"] == str(mine.resolve()) and "From my file." in seen.last("pay attention")["text"]


@pytest.mark.parametrize("policy", ["\n".join(f"Line {n}." for n in range(60)), "word " * 900 + "Line 59."])
def test_a_long_policy_is_shortened_and_can_be_shown_whole(monkeypatch, policy):
    monkeypatch.setattr(onboarding, "edit_draft", lambda text, suffix: policy)
    long = [("pay attention", "edit"), ("pay attention", "show"), ("Your policy", BACK)]
    _, seen = run_setup(monkeypatch, [*LOCAL, *RULES, *long, *REST])
    assert "more lines" in seen.last("pay attention")["text"] and "Line 59." not in seen.last("pay attention")["text"]
    assert "Line 59." in seen.last("Your policy")["shown"]


def test_a_short_policy_is_shown_whole_without_an_extra_choice(monkeypatch):
    monkeypatch.setattr(onboarding, "edit_draft", lambda text, suffix: "Short.")
    _, seen = run_setup(monkeypatch, [*LOCAL, *RULES, ("pay attention", "edit"), *REST])
    page = seen.last("pay attention")
    assert "more lines" not in page["text"] and "show" not in [option.value for option in page["options"]]


def test_a_failed_save_leaves_the_earlier_setup_untouched(monkeypatch):
    original = local_setup(monkeypatch)
    before = {p.name: p.read_bytes() for p in settings.config_directory().iterdir()}
    monkeypatch.setattr(credentials, "backend", lambda: object())
    monkeypatch.setattr(onboarding, "edit_draft", lambda text, suffix: "Revised policy")
    writes, deletes = [], []
    monkeypatch.setattr(credentials, "write", lambda *args: writes.append(args))
    monkeypatch.setattr(credentials, "delete", lambda *args: deletes.append(args))
    monkeypatch.setattr(onboarding, "save_settings", lambda data: (_ for _ in ()).throw(OSError()))
    answers = [
        ("Your choices", "where"),
        *ONLINE,
        *TYPED_KEY,
        ("Test the service", "skip"),
        ("Your choices", "policy"),
        ("pay attention", "edit"),
        ("pay attention", "keep"),
        ("Your choices", "save"),
    ]
    script(monkeypatch, answers)
    with pytest.raises(OSError):
        onboarding.wizard(review=True)
    assert len(writes) == len(deletes) == 1
    assert {p.name: p.read_bytes() for p in settings.config_directory().iterdir()} == before
    assert settings.load_settings() == original


def test_the_session_size_page_says_what_happens_when_it_is_full(monkeypatch):
    _, seen = run_setup(monkeypatch, [*LOCAL, *RULES, *REST])
    shown = seen.last("How long can a session")
    assert "refuses every action" in shown["text"] and "start a new session" in shown["text"]
    notes = {option.value: option.note for option in shown["options"]}
    assert "about 100 actions" in notes[49_152] and "3.9 GB" in notes[49_152]


def test_the_session_size_is_honest_about_models_that_are_counted_cautiously(monkeypatch):
    rows = installed("llama3.2:1b", details={"family": "llama"})
    monkeypatch.setattr(ollama_library, "installed_models", lambda url: rows)
    _, seen = run_setup(monkeypatch, [*LOCAL, *RULES, *REST])
    notes = {option.value: option.note for option in seen.last("How long can a session")["options"]}
    assert "about 30 actions" in notes[49_152]


# Starting ------------------------------------------------------------------------------------------


def test_the_first_start_runs_setup_and_later_ones_do_not(monkeypatch):
    monkeypatch.setattr(onboarding, "interactive", lambda: True)
    seen = script(monkeypatch, [*LOCAL, *RULES, *REST])
    assert onboarding.ready_to_launch() and seen.pending == []
    assert onboarding.ready_to_launch()  # no further question


def test_cancelling_the_first_setup_does_not_start_the_agent(monkeypatch):
    monkeypatch.setattr(onboarding, "interactive", lambda: True)
    script(monkeypatch, [("Who should check", KeyboardInterrupt)])
    assert not onboarding.ready_to_launch()


def test_environment_configuration_and_scripts_need_no_setup(monkeypatch):
    script(monkeypatch, [])
    monkeypatch.setattr(onboarding, "interactive", lambda: False)
    assert onboarding.ready_to_launch()
    monkeypatch.setattr(onboarding, "interactive", lambda: True)
    monkeypatch.setenv("SUPERVISOR_MODEL", "gemma4:e4b")
    assert onboarding.ready_to_launch()


def test_the_command_alone_sets_up_once_and_then_offers_the_agents(monkeypatch):
    seen = script(monkeypatch, [*LOCAL, *RULES, *REST, ("What do you want to do", "claude")])
    assert onboarding.home() == "claude"
    values = [option.value for option in seen.screens[-1]["options"]]
    assert values == ["claude", "configure", "doctor", "--help"]
    script(monkeypatch, [("What do you want to do", KeyboardInterrupt)])
    assert onboarding.home() == ":quit"


# What launches receive -----------------------------------------------------------------------------


def test_resolution_preserves_session_and_resets_provider_credentials(monkeypatch, tmp_path):
    settings.save_settings(
        {
            "version": 1,
            "supervisor_provider": "openai-compatible",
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
    args = SimpleNamespace(supervisor_provider="ollama", supervisor_model="explicit-model")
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
    assert factory.key_reader(config, {})() == "review-key"
    with pytest.raises(FirewallError):
        factory.key_reader({**config, "supervisor_url": "https://other.example/v1"}, {})()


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


def test_a_rules_file_that_cannot_be_used_says_why(tmp_path):
    path = tmp_path / "rules.json"
    assert "No file exists" in onboarding.rules_file_problem(str(path))
    path.write_text('{"version": 2,\n "deny": [}', encoding="utf-8")
    assert "not valid JSON. Line 2, column 11" in onboarding.rules_file_problem(str(path))
    path.write_text("{}", encoding="utf-8")
    assert onboarding.rules_file_problem(str(path))
    path.write_text(json.dumps(onboarding.DEFAULT_RULES), encoding="utf-8")
    assert onboarding.rules_file_problem(str(path)) is None


def test_a_resumed_session_says_which_saved_settings_it_does_not_use(monkeypatch):
    from coding_agent_firewall_proxy.harnesses.components.messages import kept_settings

    saved = local_setup(monkeypatch)
    previous = {**saved, "supervisor_approval_mode": "auto", "supervisor_pass_gate": "0.85"}
    args = settings.launch_defaults(SimpleNamespace(), previous, env={})
    assert args.supervisor_approval_mode == "auto"  # Unchanged: a resumed session keeps what it was started with.
    first, second = kept_settings(args)
    assert "You have since changed when it asks you." in first
    assert second.endswith("resume with: --supervisor-approval-mode ask")
    chosen = settings.launch_defaults(SimpleNamespace(supervisor_approval_mode="ask"), previous, env={})
    assert kept_settings(chosen) == []
    assert kept_settings(settings.launch_defaults(SimpleNamespace(), env={})) == []
    assert kept_settings(settings.launch_defaults(SimpleNamespace(), saved, env={})) == []


def test_the_launch_says_when_the_key_of_an_online_service_is_missing(monkeypatch, capsys):
    from coding_agent_firewall_proxy.harnesses.components.messages import started

    config = {
        "supervisor_provider": "openai-compatible",
        "supervisor_model": "m",
        "supervisor_url": "https://example.test/v1",
        "supervisor_key_env": "FIREWALL_TEST_KEY",
    }
    monkeypatch.delenv("FIREWALL_TEST_KEY", raising=False)
    started(config, "x")
    assert "FIREWALL_TEST_KEY is not set in this terminal" in capsys.readouterr().err
    monkeypatch.setenv("FIREWALL_TEST_KEY", "private-value")
    started(config, "x")
    err = capsys.readouterr().err
    assert "not set" not in err and "private-value" not in err


@pytest.mark.parametrize("new", [True, False])
def test_resuming_after_a_change_asks_which_settings_to_use(monkeypatch, new):
    from coding_agent_firewall_proxy.harnesses.components.launching import resolve_settings

    saved = local_setup(monkeypatch)
    previous = {**saved, "supervisor_approval_mode": "auto", "supervisor_pass_gate": "0.85"}
    monkeypatch.setattr(onboarding, "interactive", lambda: True)
    seen = script(monkeypatch, [("settings have changed", new)])
    args = resolve_settings(SimpleNamespace(rules=None), previous, {})
    text = seen.last("settings have changed")["text"]
    assert "0.85 or lower" in text and "about every action" in text and "Model" not in text
    assert args.supervisor_approval_mode == ("ask" if new else "auto")
    assert (args.supervisor_pass_gate == "") == new and args.rules == saved["rules"]
    assert args.newer_settings == {}  # Decided here, so the launch does not repeat it.
    # An option on the command line is the user's decision already.
    args = resolve_settings(SimpleNamespace(supervisor_approval_mode="ask"), previous, {})
    assert args.supervisor_approval_mode == "ask" and len(seen.screens) == 1


def test_the_last_page_shows_where_the_key_comes_from(monkeypatch):
    state = onboarding.starting_state()
    state.draft.update(
        supervisor_provider="openai-compatible", supervisor_model="m", supervisor_url="https://x.test/v1"
    )
    state.draft["supervisor_key_env"] = "FIREWALL_TEST_KEY"
    monkeypatch.delenv("FIREWALL_TEST_KEY", raising=False)
    rows = dict(onboarding.overview(state))
    assert rows["API key"] == "FIREWALL_TEST_KEY, NOT set in this terminal" and rows["Tested"] == "not in this setup"
    monkeypatch.setenv("FIREWALL_TEST_KEY", "private-value")
    state.scores = False
    rows = dict(onboarding.overview(state))
    assert rows["API key"] == "FIREWALL_TEST_KEY, set in this terminal" and "no scores" in rows["Tested"]
    assert "private-value" not in str(rows) and "unencrypted" in rows["Session"]
