""" "Every time in this session": one exact action, for this launch, never against a rule."""

import asyncio
import json
from pathlib import Path
import time

import pytest

from coding_agent_firewall_proxy.contracts import Review
from coding_agent_firewall_proxy.harnesses.components import launching, mcp_approval, records
from coding_agent_firewall_proxy.harnesses.components.approval_text import question
from coding_agent_firewall_proxy.harnesses.components.hook_sessions import list_sessions
from coding_agent_firewall_proxy.harnesses.components.live_view import Session as View
from coding_agent_firewall_proxy.harnesses.components.locking import run_lock
from coding_agent_firewall_proxy.harnesses.components.session_summary import closing_lines, summary
from coding_agent_firewall_proxy.harnesses.opencode.native import NativeAdapter
from coding_agent_firewall_proxy.state import Store
from setup_helpers import LOCAL, REST, RULES, isolate, run_setup
from test_subagent_hooks import BLOCK, Form, Reviewer, Session, allowed, harness  # noqa: F401 - pytest fixture

TESTS = {"command": "npm test"}
UNSURE = Review("PASS", "Fits the request.")


@pytest.fixture
def asking(harness):  # noqa: F811
    """A session whose model gives no score, so that only the user's own answers let anything run."""
    name, config = harness
    config["launch"] = "first"
    form = Form("approved_session", *["denied"] * 9)
    session = Session((name, config), Reviewer(UNSURE), form)
    session.form = form
    session.prompt("Run the tests until they pass.")
    yield session
    session.close()


def write_rules(session, **buckets):
    made = {"version": 2, "allow": [], "ask": [], "deny": [], **buckets}
    Path(session.config["rules"]).write_text(json.dumps(made))


def test_the_same_command_then_runs_without_a_question_or_a_model(asking):
    assert allowed(asking.tool(arguments=TESTS)) and len(asking.form.saved) == 1
    assert asking.form.saved[0]["session_choice"] is True
    for arguments in (TESTS, {**TESTS, "description": "Run them again", "timeout": 5}):
        assert allowed(asking.tool(arguments=arguments))
    asking.prompt("And once more.", turn="turn-two")
    assert allowed(asking.tool(arguments=TESTS))
    assert len(asking.form.saved) == 1 and len(asking.reviewer.batches) == 1
    sources = [e["data"]["source"] for e in asking.history() if e["kind"] == "authorized"]
    assert sources == ["human", "session", "session", "session"]


def test_anything_else_is_asked_again(asking):
    assert allowed(asking.tool(arguments=TESTS))
    others = [
        {"command": "npm test && git push"},
        {"command": "npm  test"},
        {**TESTS, "run_in_background": True},
        {**TESTS, "dangerouslyDisableSandbox": True},
    ]
    for arguments in others:
        assert not allowed(asking.tool(arguments=arguments)), arguments
    assert len(asking.form.saved) == 1 + len(others)


def test_it_ends_with_the_agent_and_when_the_rules_change(asking):
    assert allowed(asking.tool(arguments=TESTS))
    asking.adapter.config = {**asking.config, "launch": "second"}
    assert not allowed(asking.tool(arguments=TESTS))
    asking.adapter.config = asking.config
    assert allowed(asking.tool(arguments=TESTS))
    write_rules(asking, allow=[{"tool": "Read", "kind": "function"}])
    assert not allowed(asking.tool(arguments=TESTS))


def test_it_counts_only_in_the_same_folder(asking):
    assert allowed(asking.tool(arguments=TESTS))
    if asking.name == "claude":  # Codex always reports the project folder.
        (Path(asking.config["workspace"]) / "sub").mkdir()
        assert not allowed(asking.tool(arguments=TESTS, cwd=str(Path(asking.config["workspace"]) / "sub")))


@pytest.mark.parametrize("bucket", ["deny", "confirm"])
def test_a_rule_is_stronger(asking, bucket):
    """Even with a record that fits the rules exactly, as a damaged or forged one would."""
    write_rules(asking, **{bucket: [{"tool": "Bash", "kind": "function"}]})
    from coding_agent_firewall_proxy.contracts import Action
    from coding_agent_firewall_proxy.harnesses.components import session_rules

    adapter, folder = asking.adapter, asking.config["workspace"]
    pending = {"id": "x", "policy": adapter.policy().version}
    session_rules.remember(adapter.store, "pilot", pending, Action("c", "Bash", "function", TESTS, {}), folder, "first")
    asking.form.outcomes[0] = "denied"
    assert not allowed(asking.tool(arguments=TESTS))
    assert [saved["session_choice"] for saved in asking.form.saved] == ([False] if bucket == "confirm" else [])


def test_it_is_not_offered_for_file_changes_and_subagents_and_then_not_accepted(asking):
    for name, arguments in (("Write", {"file_path": "a.txt", "content": "x"}), asking.spec["spawn"]):
        asking.form.outcomes[0] = "approved_session"
        assert not allowed(asking.tool(name, arguments)), name
        assert asking.form.saved[-1]["session_choice"] is False
        asking.prompt("Go on.", turn=f"after-{name}")
    assert not any(e["kind"] == "session_rule" for e in asking.history())


def test_the_reviewer_sees_a_word_it_knows(asking):
    asking.tool(arguments=TESTS)
    asking.tool(arguments=TESTS)
    asking.tool(arguments={"command": "npm publish"})
    seen = asking.reviewer.batches[-1]["SESSION"]
    assert [e["source"] for e in seen if e["kind"] == "authorized"] == ["human", "rules"]
    assert "session_rule" not in json.dumps(seen)


def shown(saved, client, window=(80, 24)):
    text, offered = question(client, saved, window)
    return mcp_approval.approval_message({**saved, "question": text, "session_choice": offered}, client)


def test_forms_offer_it_and_only_the_exact_answer_counts():
    from mcp_types import ElicitResult

    saved = {"actions": [{"name": "Bash", "arguments": TESTS}], "session_choice": True, "recommendation": "PASS"}
    text, schema = shown(saved, "claude")
    assert len(text.splitlines()) == 3 and all(len(line) <= 80 for line in text.splitlines())
    assert schema["properties"]["session"]["default"] is False and "required" not in schema
    codex, choices = shown(saved, "codex")
    assert choices["properties"]["decision"]["enum"] == ["Deny", "Approve once", mcp_approval.SESSION_ANSWER]
    assert "until you close Codex" in codex

    def answer(harness, content, action="accept"):  # noqa: F811
        return mcp_approval.interpret(harness, ElicitResult(action=action, content=content))

    assert answer("claude", {"session": False}) == answer("claude", {}) == answer("claude", None) == "approved"
    assert answer("claude", {"session": True}) == "approved_session"
    assert answer("claude", {"session": True}, "decline") == "denied"
    assert answer("codex", {"decision": mcp_approval.SESSION_ANSWER}) == "approved_session"
    for harness_name, content in (("claude", {"session": "yes"}), ("claude", {"session": True, "x": 1}), ("codex", {})):
        with pytest.raises(ValueError):
            answer(harness_name, content)


def test_opencode_too(tmp_path):
    config = {"directory": str(tmp_path / "s"), "workspace": str(tmp_path), "nonce": "first"}

    def send(config=config, **data):
        adapter = NativeAdapter(config, "native", Reviewer(BLOCK))
        try:
            return asyncio.run(adapter.process(data))
        finally:
            adapter.close()

    def call(number, tool="shell", **data):
        return {"operation": "review", "tool": tool, "id": f"c{number}", "input": data or TESTS}

    send(operation="prompt", messageID="m", text="Run the tests.")
    asked = send(**call(1))
    assert asked["effect"] == "ask" and asked["session_choice"] is True
    assert send(operation="answer", batch=asked["batch"], action=call(1), reply="session")["effect"] == "allow"
    assert send(**call(2)) == {"effect": "allow"}
    assert send(config={**config, "nonce": "second"}, **call(3))["effect"] == "ask"
    edit = call(4, "write", path="a.txt", content="x")
    asked = send(**edit)
    assert asked["session_choice"] is False
    assert send(operation="answer", batch=asked["batch"], action=edit, reply="session")["effect"] == "deny"


def test_the_end_says_what_was_allowed_and_how_to_keep_it(asking):
    began = time.time() - 5
    journal = Path(asking.config["directory"]) / "sessions.sqlite3"
    asking.tool(arguments=TESTS)
    asking.tool(arguments=TESTS)
    said = closing_lines([journal], began)
    assert "1 after you approved, 1 more that you had allowed for the session" in said[0]
    assert "npm test" in said[2] and "Keep a command I allowed" in said[2]
    rows = [row[1:] for row in View(".").rows([{**e, "created": 0} for e in asking.history()])]
    assert ("allowed", "Bash: npm test", "you allowed it for this session") in rows


def test_an_action_that_could_not_be_checked_is_counted_once(asking):
    began = time.time() - 5
    from coding_agent_firewall_proxy.contracts import refusal_record

    asking.form.outcomes[0] = "denied"
    asking.tool(arguments=TESTS)
    store = asking.adapter.store
    store.event("pilot", "hook_activity", refusal_record("PreToolUse", ValueError("secret"), {"tool_use_id": "new"}))
    store.event("pilot", "proposed", {"id": "b9", "actions": [{"call_id": "c9", "name": "Bash", "arguments": {}}]})
    store.event("pilot", "hook_activity", refusal_record("PreToolUse", ValueError("secret"), {"tool_use_id": "c9"}))
    said = summary([Path(asking.config["directory"]) / "sessions.sqlite3"], began)
    assert said.startswith("It checked 3 actions:") and "2 did not run because the firewall could not check it" in said
    assert "secret" not in json.dumps(asking.history())


def test_configure_can_keep_such_a_command(monkeypatch, tmp_path):
    isolate(monkeypatch, tmp_path)
    monkeypatch.setattr(records, "journals", lambda harness: [(harness, "", "")])
    from coding_agent_firewall_proxy.harnesses.components import session_summary

    monkeypatch.setattr(session_summary, "session_commands", lambda path: ["npm test", "git push --force", "ls && x"])
    answers = [
        *LOCAL,
        RULES[0],
        ("rules of your own", "keep"),
        ("Which command should always run", 0),
        ("rules of your own", "done"),
        *REST,
    ]
    saved, seen = run_setup(monkeypatch, answers)
    assert "every project" in seen.last("Which command should")["text"]
    kept = json.loads(Path(saved["rules"]).read_text(encoding="utf-8"))["allow"]
    assert {rule["command"]["pattern"] for rule in kept if "pack" not in rule} == {r"(?-i:\Anpm\ test\Z)"}


def test_pending_shows_the_open_question_of_any_agent_without_options(monkeypatch, tmp_path, capsys):
    config = {"directory": str(tmp_path / "mine" / "workspaces" / "w"), "workspace": str(tmp_path), "nonce": "n"}
    adapter = NativeAdapter(config, "native", Reviewer(Review("BLOCK", "Not asked for", 0.1)))
    (Path(config["directory"]) / "native-config.json").write_text(json.dumps(config))

    async def ask():
        await adapter.process({"operation": "prompt", "messageID": "m", "text": "Hello"})
        await adapter.process({"operation": "review", "tool": "shell", "id": "c", "input": {"command": "rm x"}})

    asyncio.run(ask())
    adapter.close()
    assert records.pending_main([]) == 0 and "Nothing is waiting" in capsys.readouterr().out
    records.remember_root(tmp_path / "mine", "opencode")
    with run_lock(Path(config["directory"])):
        assert records.pending_main([]) == 0
    out = capsys.readouterr().out
    assert "Run shell: rm x?" in out and "Answer in the OpenCode terminal" in out
    # Once the window is closed nobody can answer. The action itself can still be read in full.
    assert records.pending_main([]) == 0
    out = capsys.readouterr().out
    assert "Nothing is waiting" in out and "nobody answered (model: no, score 0.10)" in out
    assert "The model wrote: Not asked for" in out and "  command: rm x" in out


def test_agents_that_share_a_folder_of_records_keep_their_own_sessions(monkeypatch, tmp_path):
    for name, agent in (("claude_a", "claude"), ("codex_b", None)):
        folder = tmp_path / name
        folder.mkdir()
        launching.save_manifest(
            folder,
            {"workspace": str(tmp_path), "native_session": None, "session": name, "integration": "hooks"},
        )
        (folder / "hook-config.json").write_text(json.dumps({"harness": agent} if agent else {}))
        store = Store(folder / "sessions.sqlite3")
        store.select(name, create=True)
        store.close()
    for agent, own in (("claude", "claude_a"), ("codex", "codex_b")):
        rows = list_sessions(tmp_path, resumable_only=False, harness=agent + "-hooks")
        assert [row["session"] for row in rows] == [own]
        monkeypatch.setattr(records, "state_root", lambda: tmp_path / "none")
        monkeypatch.setattr(records, "_chosen", lambda: {"claude": [str(tmp_path)], "codex": [str(tmp_path)]})
        assert [name for _, name, _ in records.journals(agent)] == [own]
