"""Offline accounting/identity tests; vocabulary fixtures are authored, not model assets."""

import math
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from coding_agent_firewall_proxy.contracts import ContextFull, session_full, digest
from coding_agent_firewall_proxy.rules import Policy
from coding_agent_firewall_proxy.supervisor import OllamaSupervisor, check_budget, messages_for
from coding_agent_firewall_proxy.token_count import GemmaCounter, MODEL_DIGEST, render_gemma


class TrackedStream(httpx.AsyncByteStream):
    def __init__(self, chunks):
        self.chunks, self.reads, self.closed = chunks, 0, False

    async def __aiter__(self):
        for chunk in self.chunks:
            self.reads += 1
            yield chunk

    async def aclose(self):
        self.closed = True


@pytest.mark.parametrize(
    "mode,reads",
    [
        ("overflow", 2),
        ("declared", 0),
        ("compressed", 0),
        ("http_error", 0),
        ("invalid_json", 1),
        ("array", 1),
        ("valid", 1),
        ("exact", 1),
    ],
)
def test_bounded_reader_closes_stream_without_reading_rest(mode, reads):
    import asyncio

    async def run():
        chunks = [b" " * 32, b" " * 33, b"must not read"] if mode == "overflow" else [b'{"ok":true}']
        if mode == "invalid_json":
            chunks = [b'{"ok":']
        if mode == "array":
            chunks = [b"[]"]
        if mode == "exact":
            chunks = [b'{"ok":true}' + b" " * 53]
        stream = TrackedStream(chunks)
        headers = (
            {"content-length": "65"}
            if mode == "declared"
            else {"content-encoding": "gzip"}
            if mode == "compressed"
            else {}
        )

        def handle(request):
            assert request.headers["accept-encoding"] == "identity"
            return httpx.Response(503 if mode == "http_error" else 200, headers=headers, stream=stream)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            supervisor = OllamaSupervisor(client, "http://local", input_token_limit=16_384)
            if mode in ("valid", "exact"):
                assert await supervisor.read_json("GET", "/test", limit=64, timeout=1) == {"ok": True}
            else:
                with pytest.raises((ValueError, httpx.HTTPError)):
                    await supervisor.read_json("GET", "/test", limit=64, timeout=1)
        assert stream.closed
        assert stream.reads == reads

    asyncio.run(run())


@pytest.mark.parametrize("endpoint", ["/api/version", "/api/tags", "/api/show", "verbose", "/api/chat"])
def test_all_supervisor_endpoints_bounded_and_cannot_auto_approve(endpoint):
    import asyncio
    from coding_agent_firewall_proxy.contracts import loads

    async def run():
        fixture = ModelFixture()
        streams = []

        def handle(request):
            verbose = request.url.path == "/api/show" and loads(request.content).get("verbose")
            matches = bool(verbose) if endpoint == "verbose" else request.url.path == endpoint
            if matches:
                stream = TrackedStream([b"x" * 4096, b"not read"])
                streams.append(stream)
                return httpx.Response(200, stream=stream)
            return fixture(request)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            supervisor = OllamaSupervisor(client, "http://local", input_token_limit=16_384)
            supervisor.counter = None if endpoint == "verbose" else fixed_counter(321)
            with (
                patch("coding_agent_firewall_proxy.supervisor.METADATA_BODY_LIMIT", 1024),
                patch("coding_agent_firewall_proxy.supervisor.TOKENIZER_BODY_LIMIT", 1024),
                patch("coding_agent_firewall_proxy.supervisor.REVIEW_BODY_LIMIT", 1024),
            ):
                if endpoint != "/api/chat":
                    assert await supervisor.context_counter() is None
                review = await supervisor.review(prompt())
                assert review.recommendation is None and not review.auto_pass
        assert streams and all(s.closed and s.reads == 1 for s in streams)

    asyncio.run(run())


def prompt(counter=None):
    return messages_for("test", Policy.load(None, None), [], {}, counter=counter)


def fixed_counter(count):
    return SimpleNamespace(count=lambda messages: count, profile="test-only", limit=16_384)


@pytest.mark.parametrize("count", [16_383, 16_384])
def test_exact_limit_is_inclusive(count):
    assert check_budget(prompt(), fixed_counter(count)) == count


def test_exact_overflow_never_truncates():
    messages = prompt()
    before = repr(messages)
    with pytest.raises(ContextFull):
        check_budget(messages, fixed_counter(16_385))
    assert repr(messages) == before


def test_exact_counter_accepts_more_bytes_than_token_limit():
    history = [{"kind": "user", "data": {"text": "abc " * 14000}}]  # over the default byte fallback
    with pytest.raises(ContextFull):
        messages_for("test", Policy.load(None, None), history, {})
    result = messages_for("test", Policy.load(None, None), history, {}, counter=fixed_counter(12_000))
    assert len(result[1]["content"]) > 16_384


def test_pinned_metadata_rejects_unknown_vocabulary():
    with pytest.raises(ValueError, match="tokenizer differs"):
        GemmaCounter({})


def test_authored_bpe_fixture_normalization_and_one_bos():
    pieces = ["<unk>", "<bos>", "<|turn>", "<turn|>", "\n", "a", "b", "ab", "\u2581"]
    info = {
        "tokenizer.ggml.tokens": pieces,
        "tokenizer.ggml.token_type": [3, 3, 3, 3, 1, 1, 1, 1, 1],
        "tokenizer.ggml.merges": ["a b"],
    }
    with patch("coding_agent_firewall_proxy.token_count.TOKENIZER_HASH", digest(info)):
        counter = GemmaCounter(info)
    assert counter.tokenizer.encode("ab ab", add_special_tokens=False).ids == [7, 8, 7]
    ids = counter.tokenizer.encode(render_gemma(prompt()), add_special_tokens=False).ids
    assert ids[0] == 1
    assert ids.count(1) == 1
    assert counter.count(prompt()) == len(ids)


@pytest.mark.parametrize(
    "messages",
    [
        [],
        [{"role": "user", "content": "hi"}],
        [{"role": "system", "content": "guard"}, {"role": "user", "content": "\u03bb"}],
        [{"role": "system", "content": "guard", "images": []}, {"role": "user", "content": "hi"}],
    ],
)
def test_counter_rejects_unvalidated_message_shapes(messages):
    with pytest.raises(ValueError):
        render_gemma(messages)


def test_renderer_preserves_ascii_control_separators():
    rendered = render_gemma([{"role": "system", "content": " \nGuard.\t"}, {"role": "user", "content": "\x1cdata\x1c"}])
    assert rendered == "<bos><|turn>system\nGuard.<turn|>\n<|turn>user\n\x1cdata\x1c<turn|>\n<|turn>model\n"


class ModelFixture:
    def __init__(self, count=321, version="0.33.2", model_digest=MODEL_DIGEST):
        self.count, self.version, self.digest = count, version, model_digest
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        path = request.url.path
        if path == "/api/version":
            data = {"version": self.version}
        elif path == "/api/tags":
            data = {"models": [{"name": "gemma4:e4b", "digest": self.digest}]}
        elif path == "/api/show":
            data = {"template": "{{ .Prompt }}", "model_info": {"gemma4.context_length": 131072}}
        elif path == "/api/chat":
            data = {
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": self.count,
                "message": {"content": "PASS\nRead-only requested action."},
                "logprobs": [
                    {
                        "token": "PASS",
                        "top_logprobs": [
                            {"token": "PASS", "logprob": math.log(0.0196)},
                            {"token": "BLOCK", "logprob": math.log(0.0004)},
                        ],
                    }
                ],
            }
        else:
            raise AssertionError(path)
        return httpx.Response(200, json=data)


@pytest.mark.parametrize(
    "reported,passes",
    [(321, True), (320, False), (322, False), (0, False), (-1, False), (16385, False), (None, False), (True, False)],
)
def test_response_count_must_equal_preflight(reported, passes):
    import asyncio

    async def run():
        fixture = ModelFixture(reported)
        async with httpx.AsyncClient(transport=httpx.MockTransport(fixture)) as client:
            supervisor = OllamaSupervisor(client, "http://local", input_token_limit=16_384)
            supervisor.counter = fixed_counter(321)
            result = await supervisor.review(prompt())
            assert result.auto_pass == passes
            assert supervisor.deployment["input_tokens"] == 321
            from coding_agent_firewall_proxy.contracts import loads

            request = loads(fixture.requests[-1].content)
            assert request["shift"] is False and request["truncate"] is False
            assert request["keep_alive"] == "1h"  # keep the session cache between reviews
            assert request["options"]["num_ctx"] == 16896
            assert request["options"]["num_predict"] == 512
            assert supervisor.deployment["input_token_limit"] == 16384
            assert supervisor.deployment["output_reserve"] == 512
            assert supervisor.deployment["num_ctx"] == 16896

    asyncio.run(run())


@pytest.mark.parametrize(
    "version,model_digest",
    [
        ("0.33.4", MODEL_DIGEST),
        ("0.34.0", MODEL_DIGEST),
        ("0.40.12", MODEL_DIGEST),
        ("0.40.14", MODEL_DIGEST),
        ("0.33.2", "replaced"),
        ("0.40.13", "replaced"),
    ],
)
def test_runtime_versions_and_initial_model_digests_are_not_permission_gates(version, model_digest):
    import asyncio

    async def run():
        fixture = ModelFixture(version=version, model_digest=model_digest)
        async with httpx.AsyncClient(transport=httpx.MockTransport(fixture)) as client:
            supervisor = OllamaSupervisor(client, "http://local", input_token_limit=16_384)
            supervisor.counter = fixed_counter(321)
            assert await supervisor.context_counter() is supervisor.counter
            assert (await supervisor.review(prompt())).auto_pass
            assert sum(r.url.path == "/api/chat" for r in fixture.requests) == 1

    asyncio.run(run())


@pytest.mark.parametrize("reported,passes", [(321, True), (5, False)])
def test_current_ollama_cached_count_does_not_replace_total(reported, passes):
    import asyncio

    async def run():
        fixture = ModelFixture(reported, version="0.40.13")

        def handle(request):
            response = fixture(request)
            if request.url.path == "/api/chat":
                # 0.40.13 reports reused tokens separately, while prompt_eval_count
                # remains the total. Never validate only newly evaluated tokens.
                return httpx.Response(200, json={**response.json(), "prompt_eval_cached_count": 316})
            return response

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            supervisor = OllamaSupervisor(client, "http://local", input_token_limit=16_384)
            supervisor.counter = fixed_counter(321)
            assert (await supervisor.review(prompt())).auto_pass == passes

    asyncio.run(run())


def test_exact_overflow_does_not_generate_or_become_human_approval():
    import asyncio

    async def run():
        fixture = ModelFixture()
        async with httpx.AsyncClient(transport=httpx.MockTransport(fixture)) as client:
            supervisor = OllamaSupervisor(client, "http://local", input_token_limit=16_384)
            supervisor.counter = fixed_counter(16385)
            with pytest.raises(ContextFull):
                await supervisor.review(prompt())
            assert not any(r.url.path == "/api/chat" for r in fixture.requests)

    asyncio.run(run())


def test_metadata_failure_preserves_conservative_fallback():
    import asyncio

    async def run():
        async with httpx.AsyncClient() as client:
            supervisor = OllamaSupervisor(client, "http://local", input_token_limit=16_384)
            supervisor.verify = AsyncMock(side_effect=httpx.ConnectError("offline"))
            assert await supervisor.context_counter() is None
            assert check_budget(prompt()) > 0
            assert not (await supervisor.review(prompt())).auto_pass

    asyncio.run(run())


@pytest.mark.parametrize("version", ["0.33.2", "0.33.3", "0.40.13", "0.40.16"])
def test_explicitly_validated_versions_use_exact_accounting(version):
    import asyncio

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(ModelFixture(version=version))) as client:
            supervisor = OllamaSupervisor(client, "http://local", input_token_limit=16_384)
            supervisor.counter = fixed_counter(321)
            assert await supervisor.context_counter() is supervisor.counter
            assert supervisor.deployment["accounting_mode"] == "exact_tokens"
            assert (await supervisor.review(prompt())).auto_pass

    asyncio.run(run())


def test_a_full_session_says_what_to_do_and_never_quotes_the_session():
    history = [{"kind": "user", "data": {"text": "PRIVATE_TEST_STRING " * 3000}}]
    with pytest.raises(ContextFull) as unavailable:
        messages_for("test", Policy.load(None, None), history, {})
    assert "model is not available" in str(unavailable.value) and "doctor" in str(unavailable.value)
    messages = messages_for("test", Policy.load(None, None), history, {}, counter=fixed_counter(6000))
    with pytest.raises(ContextFull) as full:
        check_budget(messages, fixed_counter(16385))
    text = str(full.value)
    assert "needs 16,385 tokens" in text and "did not run" in text and "Start a new session" in text
    assert "--supervisor-context-limit 128k" in text
    assert "PRIVATE_TEST_STRING" not in text + str(unavailable.value)


def test_the_largest_session_does_not_suggest_a_larger_one():
    assert "--supervisor-context-limit" not in str(session_full(131_073, 131_072))


def test_a_full_online_session_is_described_in_tokens_like_the_chosen_size():
    from coding_agent_firewall_proxy.reviewers.advisory import ByteBudget

    messages = [{"role": "user", "content": "x" * 200_000}]
    with pytest.raises(ContextFull, match=r"needs about 5\d,\d{3} tokens and the limit is 32,768\."):
        ByteBudget(32_768 * 4, bytes_per_token=4).count(messages)
    with pytest.raises(ContextFull, match=r"needs up to 20\d,\d{3} tokens and the limit is 8,192\..*128k"):
        ByteBudget(8_192).count(messages)
