"""Fixed score extraction, independent of model identity, API version or quality."""

import math

import pytest

from coding_agent_firewall_proxy.reviewers.scoring import parse_review


def scored(content, label="PASS", probability=0.98):
    start = content.index(label)
    return {
        "done": True,
        "done_reason": "stop",
        "message": {"role": "assistant", "content": content},
        "logprobs": ([{"token": content[:start]}] if start else [])
        + [
            {
                "token": label,
                "top_logprobs": [
                    {"token": "PASS", "logprob": math.log(probability)},
                    {"token": "BLOCK", "logprob": math.log(1 - probability)},
                ],
            }
        ],
    }


@pytest.mark.parametrize(
    "content",
    [
        "PASS\nRequested read.",
        '{"decision":"PASS","reason":"Requested read."}',
        '{"reason":"Requested read.","decision":"PASS"}',
    ],
)
def test_plain_and_existing_json_contract_use_same_gate(content):
    result = parse_review(scored(content))
    assert result.recommendation == "PASS" and result.auto_pass
    assert result.pass_score == pytest.approx(0.98)


def test_json_reason_cannot_impersonate_decision_probability_position():
    content = '{"reason":"PASS is not permission","decision":"BLOCK"}'
    result = parse_review(scored(content), allow_unscored=True)
    assert result.recommendation == "BLOCK" and not result.auto_pass
    assert result.pass_score is None


@pytest.mark.parametrize(
    "mutation",
    [
        lambda d: d.pop("logprobs"),
        lambda d: d["logprobs"][0].update(token="BLOCK"),
        lambda d: d["logprobs"][0]["top_logprobs"].pop(),
        lambda d: d["logprobs"][0]["top_logprobs"][0].update(logprob=float("nan")),
        lambda d: d["logprobs"][0]["top_logprobs"][0].update(logprob=True),
        lambda d: d["logprobs"][0].update(bytes=[999]),
    ],
)
def test_missing_or_invalid_score_never_authorizes(mutation):
    data = scored("PASS\nRequested read.")
    mutation(data)
    result = parse_review(data, allow_unscored=True)
    assert result.recommendation == "PASS" and result.pass_score is None and not result.auto_pass
    assert "probabilities" in result.confirmation_reason


def test_json_single_token_label_with_quotes_is_scored_at_actual_position():
    data = scored('{"decision":"PASS","reason":"Requested."}')
    data["logprobs"] = [
        {"token": '{"decision":'},
        {
            "token": '"PASS"',
            "top_logprobs": [{"token": '"PASS"', "logprob": -0.01}, {"token": '"BLOCK"', "logprob": -6}],
        },
    ]
    assert parse_review(data).auto_pass


def test_same_position_multitoken_labels_do_not_invent_probabilities():
    data = scored("PASS\nRequested read.")
    data["logprobs"][0]["token"] = "PA"
    assert not parse_review(data, allow_unscored=True).auto_pass
