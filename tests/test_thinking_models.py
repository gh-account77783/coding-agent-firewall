"""Models that think before they answer, and models that do not fit in memory."""

import math

import httpx
import pytest

from coding_agent_firewall_proxy import doctor, model_memory, onboarding, settings
from coding_agent_firewall_proxy.contracts import Review, loads
from coding_agent_firewall_proxy.harnesses.components.messages import model_problem
from coding_agent_firewall_proxy.reviewers import ollama_library
from coding_agent_firewall_proxy.reviewers.scoring import parse_review
from coding_agent_firewall_proxy.settings import trust_binding
from setup_helpers import REST, RULES, isolate, local_setup, run_setup
from test_doctor import reviewer  # noqa: F401 - pytest fixture
from test_hosted_reviewers import HostedFixture, config, evaluate
from test_ollama_models import LocalModel, run_review


def token(text, chance=None):
    chances = {"PASS": chance, "BLOCK": 1 - chance} if chance else {}
    top = [{"token": label, "logprob": math.log(value)} for label, value in chances.items()]
    return {"token": text, "logprob": 0, "top_logprobs": top}


def answered(content, tokens, **message):
    return {
        "done": True,
        "done_reason": "stop",
        "message": {"role": "assistant", "content": content, **message},
        "logprobs": tokens,
    }


THOUGHT = [token("Maybe"), token(" "), token("PASS", 0.99), token("\n")]


@pytest.mark.parametrize("label, chance", [("PASS", 0.97), ("BLOCK", 0.2)])
def test_only_the_final_answer_and_its_score_count(label, chance):
    final = [token(label, chance), token("\nThe reason.")]
    result = parse_review(answered(label + "\nThe reason.", THOUGHT + final, thinking="Maybe PASS\n"))
    assert result.recommendation == label and result.pass_score == pytest.approx(chance)
    marked = [*THOUGHT, token("</think>"), token("\n\n"), *final]
    result = parse_review(answered(f"<think>Maybe PASS\n</think>\n\n{label}\nThe reason.", marked))
    assert result.recommendation == label and result.pass_score == pytest.approx(chance)


@pytest.mark.parametrize(
    "content, thinking",
    [
        ("", "PASS\nSure."),
        ("<think>PASS\nSure.", None),
        ("<think>PASS\nSure.</think>", None),
        ("a</think>PASS\nx</think>PASS\nSure.", None),
        ("a</think><think>PASS\nSure.", None),
    ],
)
def test_a_yes_inside_the_thinking_is_no_answer(content, thinking):
    data = answered(content, None, **({"thinking": thinking} if thinking else {}))
    assert parse_review(data, allow_unscored=True).recommendation is None


def test_scores_that_do_not_spell_the_answer_are_not_used():
    data = answered("PASS\nOk.", [token("PASS", 0.99), token("\nOther.")], thinking="x")
    assert parse_review(data, allow_unscored=True).pass_score is None


def test_a_model_that_cannot_stop_thinking_gets_room_for_it():
    fixture = LocalModel()
    fixture.info.update(capabilities=["completion", "thinking"], thinking={"values": [True], "default": True})
    fixture.result["message"]["thinking"] = "BLOCK\nHidden."

    def inspect(supervisor, review, messages):
        options = loads(fixture.requests[-1].content)["options"]
        assert options["num_predict"] == 4096 and options["num_ctx"] == 16_384 + 4096
        assert supervisor.deployment["input_token_limit"] == 16_384

    assert run_review(fixture, inspect).recommendation == "PASS"
    fixture.result.update(done_reason="length")
    assert "used up its room" in run_review(fixture).reason


def test_openai_models_that_think_get_their_own_request():
    openai = {**config(), "supervisor_url": "https://api.openai.com/v1"}
    fixture = HostedFixture()
    evaluate(fixture, openai)
    sent = loads(fixture.requests[0].content)
    assert sent["max_completion_tokens"] == 4096 and "max_tokens" not in sent and sent["temperature"] == 0
    thinking = {**openai, "supervisor_thinking": "low", "supervisor_trust_unscored": trust_binding(openai)}
    fixture = HostedFixture()
    assert evaluate(fixture, thinking).auto_pass
    sent = loads(fixture.requests[0].content)
    assert sent["reasoning_effort"] == "low" and not {"temperature", "logprobs", "top_logprobs", "max_tokens"} & set(
        sent
    )
    assert not evaluate(HostedFixture(), {**thinking, "supervisor_trust_unscored": ""}).auto_pass


def test_setup_finds_out_that_a_model_thinks(monkeypatch, tmp_path):
    isolate(monkeypatch, tmp_path)
    monkeypatch.setenv("SOME_KEY", "k")
    tried = []

    class Service:
        def __init__(self, chosen):
            self.chosen = chosen

        async def review(self, messages):
            tried.append(self.chosen)
            if self.chosen["supervisor_thinking"] != "low":
                return Review(None, "Hosted review failed (HTTP 400).")
            return Review("PASS", "ok")

    monkeypatch.setattr(onboarding, "create_reviewer", lambda client, chosen, **kw: Service(chosen))
    answers = [
        ("Who should check", "openai-compatible"),
        ("Which online service", "OpenAI"),
        ("Which model should", "gpt-6-luna"),
        ("get your API key", "variable"),
        ("Which environment variable", "SOME_KEY"),
        ("Test the service", "test"),
        ("The service works", True),
        *RULES,
        REST[0],
        ("Is its yes enough", "trust"),
        ("MCP tools", "ask"),
        *REST[2:],
    ]
    saved, _ = run_setup(monkeypatch, answers)
    assert len(tried) == 7 and saved["supervisor_thinking"] == "low"
    assert saved["supervisor_format"] == "json_schema"


@pytest.mark.parametrize(
    "text",
    [
        "llama-server reported out-of-memory during startup: failed to allocate buffer of size 36507222016",
        "model requires 9.1 GiB but only 3.2 GiB are available (after 0.5 GiB overhead)",
        "model requires more system memory (9.1 GiB) than is available (3.2 GiB)",
    ],
)
def test_a_model_that_ollama_cannot_load_is_named_as_the_reason(text):
    fixture = LocalModel()
    answer = fixture.__call__

    class Full:
        requests = fixture.requests

        def __call__(self, request):
            if request.url.path != "/api/chat":
                return answer(request)
            return httpx.Response(500, json={"error": text})

    result = run_review(Full())
    assert "does not fit in the free memory" in result.confirmation_reason and "GiB" not in result.confirmation_reason
    assert not result.auto_pass


@pytest.fixture
def small_computer(monkeypatch, ollama):
    gigabyte, answer = 10**9, ollama.handle

    def handle(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "llama3.2:1b", "size": 9 * gigabyte}]})
        return answer(request)

    client = lambda: httpx.Client(transport=httpx.MockTransport(handle), timeout=5)  # noqa: E731
    monkeypatch.setattr(model_memory, "ollama_client", client)
    monkeypatch.setattr(model_memory, "free_ram", lambda: 2 * gigabyte)
    monkeypatch.setattr(model_memory, "free_graphics_memory", lambda: 5 * gigabyte)
    return ollama


LOCAL_MODEL = {"supervisor_provider": "ollama", "supervisor_model": "llama3.2:1b"}


def test_too_little_memory_is_said_before_the_agent_starts(small_computer, monkeypatch):
    monkeypatch.setattr(ollama_library, "installed_models", lambda url: [{"name": "llama3.2:1b"}])
    said = model_problem(LOCAL_MODEL)
    assert "needs at least 9.0 GB" in said and "7.0 GB is free" in said
    small_computer.loaded = ["llama3.2:1b"]
    assert model_problem(LOCAL_MODEL) is None  # It is already in memory.
    small_computer.loaded = []
    monkeypatch.setattr(model_memory, "free_graphics_memory", lambda: 8 * 10**9)
    assert model_problem(LOCAL_MODEL) is None
    monkeypatch.setattr(model_memory, "free_ram", lambda: None)
    assert model_problem(LOCAL_MODEL) is None  # Unknown is not a problem to report.
    assert model_memory.too_large({**LOCAL_MODEL, "supervisor_url": "http://10.0.0.5:11434"}) is None


def test_setup_and_doctor_say_it_too(small_computer, reviewer, monkeypatch, capsys):  # noqa: F811
    answers = [
        ("Who should check", "ollama"),
        ("Which model", "llama3.2:1b"),
        ("does not fit in memory", "other"),
        ("Which model", "llama3.2:1b"),
        ("does not fit in memory", "use"),
        *RULES,
        *REST,
    ]
    _, seen = run_setup(monkeypatch, answers)
    assert "9.0 GB" in seen.last("does not fit")["text"]
    assert doctor.main([]) == 1 and "needs at least 9.0 GB" in capsys.readouterr().out


def test_setup_warns_about_a_local_model_that_always_thinks(monkeypatch, tmp_path):
    isolate(monkeypatch, tmp_path)
    monkeypatch.setattr(ollama_library, "thinks_first", lambda url, name: True)
    answers = [
        ("Who should check", "ollama"),
        ("Which model", "llama3.2:1b"),
        ("will be slow", "use"),
        *RULES,
        REST[0],
        ("Is its yes enough", "trust"),
        ("MCP tools", "ask"),
        *REST[2:],
    ]
    saved, seen = run_setup(monkeypatch, answers)
    assert "always thinks" in seen.last("will be slow")["text"]
    fixture = LocalModel()
    assert evaluate(fixture, saved).auto_pass
    assert not evaluate(fixture, {**saved, "supervisor_trust_unscored": ""}).auto_pass
    assert not evaluate(fixture, {**saved, "supervisor_approval_mode": "ask"}).auto_pass


def test_the_real_numbers_of_this_computer_can_be_read():
    ram = model_memory.free_ram()
    assert ram is None or 10**7 < ram < 10**14
    assert 0 <= model_memory.free_graphics_memory() < 10**14


def test_doctor_does_not_promise_questions_that_will_not_come(reviewer, monkeypatch, capsys):  # noqa: F811
    saved = {**local_setup(monkeypatch), **config(), "supervisor_approval_mode": "auto"}
    settings.save_settings({**saved, "supervisor_trust_unscored": trust_binding(saved)})

    async def unscored(messages):
        return Review("PASS", "ok", None)

    monkeypatch.setattr(reviewer, "review", unscored)
    assert doctor.main(["--live"]) == 0
    out = capsys.readouterr().out
    assert "you chose that its yes is enough" in out and "every action" not in out
    assert doctor.main([]) == 0 and "Not contacted" in capsys.readouterr().out
