"""What is done once stays done once: these tests count work instead of time, so they are reliable everywhere."""

import asyncio
import json
import math
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import httpx
import pytest

from coding_agent_firewall_proxy import rules as rules_module
from coding_agent_firewall_proxy import state as state_module
from coding_agent_firewall_proxy.contracts import FirewallError, digest, dumps, fingerprint, loads
from coding_agent_firewall_proxy.harnesses.components import native_hooks
from coding_agent_firewall_proxy.harnesses.components.native_hooks import callback
from coding_agent_firewall_proxy.reviewers.hosted import HostedSupervisor
from coding_agent_firewall_proxy.state import Store
from coding_agent_firewall_proxy.token_count import GemmaCounter
from test_codex_hooks import allowed, event, setup  # noqa: F401 - pytest fixture
from test_ollama_models import LocalModel


@pytest.fixture
def model(monkeypatch):
    """A local model behind the real reviewer; ``fixture.requests`` lists what it was asked."""
    fixture = LocalModel()
    real = httpx.AsyncClient
    fixture.clients = []

    def client(**kwargs):
        made = real(transport=httpx.MockTransport(fixture))
        fixture.clients.append(made)
        return made

    monkeypatch.setattr(httpx, "AsyncClient", client)
    return fixture


def asked(fixture):
    return [request.url.path for request in fixture.requests]


async def one_action(config, number, **extra):
    data = event(config, tool_use_id=f"call-{number}", tool_input={"command": f"echo {number}"}, **extra)
    return await callback(config, "PreToolUse", data, confirm=lambda saved: asyncio.sleep(0, "denied"))


def test_one_reviewer_serves_the_whole_session(setup, model):  # noqa: F811
    setup["supervisor_model"] = "llama3.2:1b"

    async def session():
        await callback(setup, "UserPromptSubmit", event(setup, "UserPromptSubmit", prompt="Echo some numbers"))
        assert model.clients == []  # Writing down an event needs no reviewer.
        for number in range(3):
            before = len(model.requests)
            await one_action(setup, number)
            paths = asked(model)[before:]
            # The model is still confirmed before every single review.
            assert paths[-1] == "/api/chat" and {"/api/version", "/api/tags", "/api/show"} <= set(paths[:-1])
            if number:
                assert len(paths) == 4
        assert len(model.clients) == 1

    asyncio.run(session())
    store = Store(Path(setup["directory"]) / "sessions.sqlite3")
    try:
        history = store.history(setup["session"])
        assert sum(e["kind"] == "review" for e in history) == 3
        assert sum(e["data"].get("path") == "/api/chat" for e in history) == 3
    finally:
        store.close()


def test_a_model_that_changes_during_a_session_never_releases_anything(setup, model):  # noqa: F811
    setup["supervisor_model"] = "llama3.2:1b"

    async def session():
        await callback(setup, "UserPromptSubmit", event(setup, "UserPromptSubmit", prompt="Echo some numbers"))
        await one_action(setup, 1)
        chats = asked(model).count("/api/chat")
        model.model["digest"] = "another-model"
        result = await one_action(setup, 2)
        assert not allowed(result)
        assert asked(model).count("/api/chat") == chats  # The session was not sent to it either.

    asyncio.run(session())


def test_every_event_is_read_and_parsed_once_per_action(setup, monkeypatch):  # noqa: F811
    parsed = []
    real = json.loads
    monkeypatch.setattr(state_module.json, "loads", lambda text, **kw: parsed.append(text) or real(text, **kw))
    rule_file = Path(setup["rules"])
    rule_file.write_text(dumps({"version": 1, "allow": [{"tool": "Bash", "kind": "function"}], "ask": [], "deny": []}))

    async def session():
        await callback(setup, "UserPromptSubmit", event(setup, "UserPromptSubmit", prompt="Echo some numbers"))
        for number in range(12):
            assert allowed(await one_action(setup, number, tool_name="Bash"))

    asyncio.run(session())
    store = Store(Path(setup["directory"]) / "sessions.sqlite3")
    rows = [row[0] for row in store.db.execute("SELECT data FROM events")]
    parsed.clear()
    store.history(setup["session"])
    first = len([text for text in parsed if text in set(rows)])
    store.history(setup["session"])
    store.released(setup["session"], "call-1")
    assert first == len(rows) and len(parsed) == first
    store.close()


def test_undone_events_are_forgotten(tmp_path):
    store = Store(tmp_path / "s.sqlite3")
    store.select("s", create=True)
    store.event("s", "user", {"text": "first"})
    with pytest.raises(RuntimeError):
        with store.transaction():
            store.event("s", "user", {"text": "undone"})
            assert len(store.history("s")) == 2
            raise RuntimeError
    store.event("s", "user", {"text": "second"})  # Gets the sequence number of the undone event.
    assert [e["data"]["text"] for e in store.history("s")] == ["first", "second"]
    # Events of another process are seen as well.
    other = Store(tmp_path / "s.sqlite3")
    other.event("s", "user", {"text": "third"})
    other.close()
    assert [e["data"]["text"] for e in store.history("s")] == ["first", "second", "third"]
    store.close()


def test_a_changed_rules_file_counts_at_once(tmp_path, monkeypatch):
    validated = []
    real = rules_module.validate_rules
    monkeypatch.setattr(rules_module, "validate_rules", lambda rules: validated.append(1) or real(rules))
    rules_module._parsed.cache_clear()
    path = tmp_path / "rules.json"
    path.write_text('{"version": 1, "allow": [], "ask": [], "deny": []}')
    first = rules_module.Policy.load(path, None)
    assert rules_module.Policy.load(path, None) == first and len(validated) == 1
    path.write_text('{"version": 1, "allow": [], "ask": [], "deny": [{"tool": "Bash", "kind": "function"}]}')
    assert rules_module.Policy.load(path, None).version != first.version and len(validated) == 2


def test_the_same_text_is_tokenized_once():
    encoded = []
    counter = GemmaCounter.__new__(GemmaCounter)  # Without the vocabulary of a real model.
    counter.encode = lambda text, **kw: encoded.append(text) or SimpleNamespace(ids=[0] * len(text))
    counter.counted = ("", 0)
    messages = [{"role": "system", "content": "a"}, {"role": "user", "content": "b"}]
    longer = [messages[0], {"role": "user", "content": "bc"}]
    assert counter.count(messages) == counter.count(messages) and len(encoded) == 1
    assert counter.count(longer) == counter.count(messages) + 1 and len(encoded) == 3


def test_the_key_of_an_online_service_is_read_once_per_check():
    read = []
    refused = httpx.MockTransport(lambda request: httpx.Response(429, json={}))
    reviewer = HostedSupervisor(
        httpx.AsyncClient(transport=refused),
        provider="openai-compatible",
        model="m",
        url="https://service.example/v1",
        key_reader=lambda: read.append(1) or "key",
    )

    async def check():
        await reviewer.context_counter()
        read.clear()
        assert await reviewer.context_counter() is reviewer.counter and read == []
        await reviewer.review([{"role": "system", "content": "s"}, {"role": "user", "content": "u"}])
        assert len(read) == 1

    asyncio.run(check())
    assert "key" not in [value for value in vars(reviewer).values() if isinstance(value, str)]


@pytest.mark.parametrize("module", ["claude_code.hooks", "codex.hooks", "opencode.bridge"])
def test_a_process_that_only_writes_an_event_down_starts_light(module):
    code = (
        f"import sys, coding_agent_firewall_proxy.harnesses.{module}\n"
        "print([m for m in ('asyncio', 'httpx', 'prompt_toolkit', 'mcp', 'tokenizers', 'keyring') if m in sys.modules])"
    )
    result = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60)
    assert result.stdout.strip() == "[]", result.stdout + result.stderr


@pytest.mark.parametrize("value", [{"a": [1, 2.5, "é", None, True]}, "x" * 1000, None, {"b": {"c": "\ud800"}}])
def test_one_serialization_gives_the_same_digest_and_size(value):
    assert fingerprint(value) == (digest(value), len(dumps(value).encode()))


@pytest.mark.parametrize("text", ["1e999", "-1e999", "[NaN]", '{"a": Infinity}', '{"a": 1, "a": 2}', "deeply nested"])
def test_strict_json_still_refuses(text):
    text = "[" * 600 + "]" * 600 if text == "deeply nested" else text
    with pytest.raises(FirewallError):
        loads(text)
    assert math.isclose(loads("[1.5e10]")[0], 1.5e10)


def test_many_brackets_are_not_deep_nesting():
    assert loads(b"[" + b"[],{}," * 2000 + b'"[[[["]')[-1] == "[[[["
    assert loads("[" * 400 + "]" * 400)
    with pytest.raises(FirewallError):
        loads('{"a":' * 600 + "1" + "}" * 600)


def test_parallel_actions_share_the_reviewer_one_after_the_other(setup, model):  # noqa: F811
    setup["supervisor_model"] = "llama3.2:1b"

    async def session():
        await callback(setup, "UserPromptSubmit", event(setup, "UserPromptSubmit", prompt="Echo some numbers"))
        return await asyncio.gather(*(one_action(setup, number) for number in range(3)))

    results = asyncio.run(session())
    assert len(results) == 3 and asked(model).count("/api/chat") == 3
    assert native_hooks._CHECKING.get(None) is None


def test_an_opencode_action_that_a_rule_decides_never_creates_a_reviewer(tmp_path, model):
    from coding_agent_firewall_proxy.harnesses.opencode import bridge

    rules = tmp_path / "rules.json"
    rules.write_text(dumps({"version": 1, "allow": [{"tool": "read", "kind": "function"}], "ask": [], "deny": []}))
    config = {"directory": str(tmp_path), "workspace": str(tmp_path), "rules": str(rules)}
    config |= {"supervisor_url": "http://127.0.0.1:11434", "supervisor_model": "llama3.2:1b", "approval_timeout": 5}

    def send(**data):
        return bridge.callback(config, {"workspace": str(tmp_path), "sessionID": "native", **data})

    assert send(operation="prompt", text="Look at the file", messageID="m") == {"effect": "allow"}
    assert send(operation="review", id="1", tool="read", input={"path": "a.py"}) == {"effect": "allow"}
    assert model.clients == []
    send(operation="review", id="2", tool="shell", input={"command": "echo 1"})
    assert asked(model).count("/api/chat") == 1
    with pytest.raises(FirewallError, match="workspace"):
        bridge.callback(config, {"workspace": "elsewhere", "operation": "review"})


def test_the_opencode_helper_answers_many_events_with_one_reviewer(tmp_path, model):
    from io import BytesIO

    from coding_agent_firewall_proxy.harnesses.opencode import bridge

    config = {
        "directory": str(tmp_path / "state"),
        "workspace": str(tmp_path),
        "supervisor_url": "http://127.0.0.1:11434",
        "supervisor_model": "llama3.2:1b",
    }

    def line(number, **data):
        event = {"workspace": str(tmp_path), "sessionID": "one", **data}
        return json.dumps({"request": number, "event": event}).encode() + b"\n"

    class Source:
        """Hands over the next line once the earlier ones are answered, as the plugin does."""

        def __init__(self, lines, sink):
            self.lines, self.sink, self.sent = lines, sink, 0

        def readline(self, limit):
            import time

            for _ in range(500):
                if self.sink.getvalue().count(b"\n") == self.sent:
                    break
                time.sleep(0.01)
            self.sent += 1
            return self.lines.pop(0) if self.lines else b""

    def shell(number, session, command):
        extra = {"sessionID": session, "id": f"c{number}", "tool": "shell", "input": {"command": command}}
        return line(number, operation="review", **extra)

    sink = BytesIO()
    lines = [
        line(1, operation="prompt", text="Echo.", messageID="m1"),
        shell(2, "one", "echo 1"),
        line(3, operation="review", workspace="elsewhere"),
        b"not json\n",
        line(5, operation="prompt", text="Echo.", messageID="m2", sessionID="two"),
        shell(6, "two", "echo 2"),
        shell(7, "three", "echo 3"),
    ]
    asyncio.run(bridge.Helper(config).serve(Source(lines, sink), sink))
    answers = [json.loads(text) for text in sink.getvalue().splitlines()]
    assert [answer["request"] for answer in answers] == [1, 2, 3, None, 5, 6, 7]
    effects = [answer["result"]["effect"] for answer in answers]
    # Another conversation's instruction never counts, and one bad event does not disturb the next.
    assert effects == ["allow", "ask", "deny", "deny", "allow", "ask", "deny"]
    assert len(model.clients) == 1 and model.clients[0].is_closed
    assert len(list((tmp_path / "state" / "sessions").iterdir())) == 3
