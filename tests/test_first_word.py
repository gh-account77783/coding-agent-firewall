"""One word releases an action; as soon as the user has to decide, the model is asked for its reason too."""

import asyncio
import math

import httpx
import pytest

from coding_agent_firewall_proxy.contracts import loads
from coding_agent_firewall_proxy.supervisor import OllamaSupervisor
from test_token_accounting import ModelFixture, fixed_counter, prompt


class Model(ModelFixture):
    """Answers the short and the full request separately: (label, probability of PASS), and the tokens it read."""

    def __init__(self, word, full=None, counts=(321, 321)):
        super().__init__()
        self.answers, self.counts = {1: word, 512: full or word}, dict(zip((1, 512), counts, strict=True))

    def __call__(self, request):
        response = super().__call__(request)
        if request.url.path != "/api/chat":
            return response
        tokens, body = loads(request.content)["options"]["num_predict"], response.json()
        label, chance = self.answers[tokens]
        body["prompt_eval_count"] = self.counts[tokens]
        body["message"]["content"] = label if tokens == 1 else label + "\nThe reason."
        body["done_reason"] = "length" if tokens == 1 else "stop"
        body["logprobs"][0]["token"] = label
        for entry, value in zip(body["logprobs"][0]["top_logprobs"], (chance, 1 - chance), strict=True):
            entry["logprob"] = math.log(value)
        return httpx.Response(200, json=body)


def review(model, gate=0.92):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as client:
            supervisor = OllamaSupervisor(client, "http://local", input_token_limit=16_384, first_word_gate=gate)
            supervisor.counter = fixed_counter(321)
            return await supervisor.review(prompt())

    result = asyncio.run(run())
    asked = [loads(request.content) for request in model.requests if request.url.path == "/api/chat"]
    return result, [body["options"]["num_predict"] for body in asked]


def test_a_sure_yes_needs_one_word():
    result, asked = review(Model(("PASS", 0.98)))
    assert result.auto_pass and result.pass_score == pytest.approx(0.98) and asked == [1]
    assert "reason" not in result.record()


@pytest.mark.parametrize("word", [("PASS", 0.92), ("PASS", 0.6), ("BLOCK", 0.02)])
def test_whenever_the_user_decides_there_is_a_reason(word):
    result, asked = review(Model(word))
    assert not result.auto_pass and result.reason == "The reason." and asked == [1, 512]


def test_two_different_answers_ask_the_user():
    result, asked = review(Model(("BLOCK", 0.4), ("PASS", 0.99)))
    assert not result.auto_pass and "two different answers" in result.confirmation_reason and asked == [1, 512]


@pytest.mark.parametrize("word", [("yes", 0.99), ("PAS", 0.99), ("PASS maybe", 0.99)])
def test_an_unclear_word_falls_back_to_the_full_answer(word):
    result, asked = review(Model(word, ("PASS", 0.99)))
    assert result.auto_pass and asked == [1, 512]  # As without the short request.


@pytest.mark.parametrize("counts", [(320, 320), (320, 321)])
def test_one_word_about_a_shortened_session_never_counts(counts):
    result, asked = review(Model(("PASS", 0.99), counts=counts))
    assert asked == [1, 512] and result.auto_pass is (counts[1] == 321)


def test_asking_every_time_wants_the_reason_at_once():
    assert review(Model(("PASS", 0.99)), gate=None)[1] == [512]
