"""Models without scores: a yes is enough only for the one model the user chose to trust. Claude models are one case."""

import json
import math

import httpx
import pytest

from coding_agent_firewall_proxy.contracts import FirewallError, Review, loads
from coding_agent_firewall_proxy.harnesses.components.live_view import verdict
from coding_agent_firewall_proxy.reviewers import anthropic
from coding_agent_firewall_proxy.reviewers.factory import create_reviewer
from coding_agent_firewall_proxy.settings import trust_binding, validate_settings, when_it_asks
from coding_agent_firewall_proxy.supervisor import messages_for
from coding_agent_firewall_proxy.rules import Policy
from test_hosted_reviewers import HostedFixture, config, evaluate

CLAUDE = {
    "supervisor_provider": "anthropic",
    "supervisor_model": "claude-opus-5-6",
    "supervisor_url": anthropic.ADDRESS,
    "supervisor_key_env": "REVIEWER_KEY",
}


def trusting(settings):
    return {**settings, "supervisor_trust_unscored": trust_binding(settings)}


def test_a_trusted_yes_without_a_score_runs_and_is_recorded_as_such():
    fixture = HostedFixture()
    result = evaluate(fixture, trusting(config()))
    assert result.auto_pass and result.pass_score is None and result.trusted_unscored
    assert "logprobs" not in loads(fixture.requests[0].content)  # Some models refuse a request that wants scores.
    assert verdict(result.record()) == "model: yes, no score"
    assert not evaluate(HostedFixture(), config()).auto_pass


@pytest.mark.parametrize(
    "change",
    [
        {"supervisor_model": "another"},
        {"supervisor_url": "https://other.example/v1"},
        {"supervisor_approval_mode": "ask"},
        {"supervisor_trust_unscored": "yes"},
        {"supervisor_trust_unscored": " "},
    ],
)
def test_trust_ends_when_anything_it_was_about_changes(change):
    assert not evaluate(HostedFixture(), {**trusting(config()), **change}).auto_pass


@pytest.mark.parametrize("content", ['{"decision":"BLOCK","reason":"No."}', "PASS", "yes", "", '{"decision":"PASS"}'])
def test_trust_covers_only_a_clear_yes(content):
    fixture = HostedFixture()
    fixture.body["choices"][0]["message"]["content"] = content
    assert not evaluate(fixture, trusting(config())).auto_pass


def test_trust_does_not_loosen_the_limit_of_a_scored_answer():
    fixture = HostedFixture()
    alternatives = [{"token": "PASS", "logprob": math.log(0.6)}, {"token": "BLOCK", "logprob": math.log(0.4)}]
    fixture.body["choices"][0]["message"]["content"] = "PASS\nRequested."
    fixture.body["choices"][0]["logprobs"] = {
        "content": [
            {"token": "PASS", "logprob": math.log(0.6), "top_logprobs": alternatives},
            {"token": "\nRequested.", "logprob": 0, "top_logprobs": []},
        ]
    }
    result = evaluate(fixture, {**trusting(config()), "supervisor_format": "text"})
    assert result.pass_score == pytest.approx(0.6) and not result.auto_pass


def test_a_review_cannot_claim_trust_with_a_score_or_without_a_yes():
    assert Review("PASS", "ok", trusted_unscored=True).auto_pass
    assert not Review("PASS", "ok", 0.6, trusted_unscored=True).auto_pass
    assert not Review("BLOCK", "no", trusted_unscored=True).auto_pass
    assert not Review("PASS", "ok", trusted_unscored="yes").auto_pass
    assert not Review("PASS", "ok", trusted_unscored=True, auto_approval_eligible=False).auto_pass
    assert not Review("PASS", "ok").auto_pass


def test_every_screen_says_that_the_yes_is_enough():
    assert "without a score" in when_it_asks(trusting(CLAUDE))
    assert "without a score" not in when_it_asks({**trusting(CLAUDE), "supervisor_model": "claude-haiku-5-5"})
    with pytest.raises(FirewallError):
        validate_settings({"version": 1, "supervisor_mcp_tools": "always"})


class ClaudeService:
    def __init__(self, text="PASS\nThe user asked for it.", **body):
        self.requests = []
        self.body = {
            "model": "claude-opus-5-6",
            "role": "assistant",
            "stop_reason": "end_turn",
            "content": [{"type": "thinking", "thinking": "", "signature": "x"}, {"type": "text", "text": text}],
            "usage": {"input_tokens": 9, "cache_creation_input_tokens": 1000, "cache_read_input_tokens": 0}
            | {"output_tokens": 60},
            **body,
        }

    def __call__(self, request):
        self.requests.append(request)
        return httpx.Response(200, json=self.body)


def test_a_claude_model_is_asked_through_its_own_api():
    service = ClaudeService()
    result = evaluate(service, trusting(CLAUDE))
    request, sent = service.requests[0], loads(service.requests[0].content)
    assert result.auto_pass and result.reason == "The user asked for it."
    assert str(request.url) == "https://api.anthropic.com/v1/messages"
    assert request.headers["x-api-key"] == "review-only-key"
    assert "review-only-key" not in request.headers["authorization"]  # The test client's own header.
    assert request.headers["anthropic-version"] == "2023-06-01"
    assert sent["output_config"] == {"effort": "low"} and sent["max_tokens"] == 4096
    assert "security reviewer" in sent["system"] and [m["role"] for m in sent["messages"]] == ["user"]
    assert not {"temperature", "top_p", "logprobs", "thinking", "fallbacks", "tools"} & set(sent)
    assert not evaluate(ClaudeService(), CLAUDE).auto_pass  # Without the user's decision it asks.


@pytest.mark.parametrize(
    "body",
    [
        {"stop_reason": "refusal"},
        {"stop_reason": "max_tokens"},
        {"stop_reason": "schema_enforcement_failed"},
        {"stop_reason": "something_new"},
        {"stop_reason": None},
        {"content": []},
        {"content": None},
        {"content": ["PASS"]},
        {"content": [{"type": "tool_use", "name": "x"}, {"type": "text", "text": "PASS\nok"}]},
        {"content": [{"type": "text", "text": "PASS\nok"}, {"type": "text", "text": "BLOCK\nno"}]},
        {"content": [{"type": "text", "text": "PASS"}]},
        {"usage": {}},
        {"usage": None},
        {"usage": {"input_tokens": 5, "cache_read_input_tokens": -4, "output_tokens": 5}},
        {"usage": {"input_tokens": 5, "output_tokens": 5000}},
    ],
)
def test_anything_but_one_complete_claude_answer_asks_the_user(body):
    assert not evaluate(ClaudeService(**body), trusting(CLAUDE)).auto_pass


def test_claude_models_and_other_services_keep_to_their_own_address():
    with pytest.raises(ValueError, match="their own option"):
        create_reviewer(None, {**config(), "supervisor_url": anthropic.ADDRESS})
    with pytest.raises(ValueError, match="works only with"):
        create_reviewer(None, {**CLAUDE, "supervisor_url": "https://operator.example/v1"})


def test_older_claude_models_get_no_effort_setting():
    service = ClaudeService()
    evaluate(service, {**CLAUDE, "supervisor_model": "claude-haiku-4-5"})
    assert "output_config" not in loads(service.requests[0].content)


def session_text(actions):
    history = [{"kind": "user", "text": "Tidy the notes."}]
    history += [{"kind": "action", "batch": f"b{n}", "actions": [{"name": "Edit", "n": n}]} for n in range(actions)]
    return messages_for("s", Policy.load(None, None), history, {"actions": [{"name": "Bash"}]})[1]["content"]


def test_what_was_read_before_is_sent_as_the_same_blocks_again():
    earlier, later = anthropic.blocks(session_text(400)), anthropic.blocks(session_text(420))
    assert "".join(block["text"] for block in later) == session_text(420)  # Nothing is lost or added.
    marked = [index for index, block in enumerate(earlier) if "cache_control" in block]
    assert len(marked) == 1 and marked[0] == len(earlier) - 2
    texts = [block["text"] for block in earlier[: marked[0] + 1]]
    assert texts == [block["text"] for block in later[: len(texts)]]
    assert all("CURRENT_BATCH" not in text for text in texts)
    assert anthropic.blocks(session_text(1)) == [{"type": "text", "text": session_text(1)}]


def test_the_key_never_reaches_the_record():
    def inspect(reviewer, result, prompt):
        assert "review-only-key" not in json.dumps([reviewer.deployment, result.record()])

    evaluate(ClaudeService(), CLAUDE, inspect)
