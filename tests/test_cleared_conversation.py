"""/clear in the agent: the firewall goes on with a new record, under the same launch."""

import asyncio
import json

import pytest

from coding_agent_firewall_proxy.contracts import FirewallError, Review
from coding_agent_firewall_proxy.harnesses.components import launching, mcp_approval, native_hooks
from coding_agent_firewall_proxy.harnesses.components.hook_sessions import list_sessions
from coding_agent_firewall_proxy.harnesses.components.locking import run_lock
from coding_agent_firewall_proxy.harnesses.components.native_hooks import HookAdapter, cleared_records, follow
from coding_agent_firewall_proxy.harnesses.components.session_rules import KIND
from coding_agent_firewall_proxy.state import Store
from test_claude_hooks import Form, Reviewer


@pytest.fixture
def launch(tmp_path):
    """A launch folder as the Claude Code launcher leaves it, with one conversation."""
    folder = tmp_path / "records" / "claude_first"
    folder.mkdir(parents=True)
    project = tmp_path / "project"
    project.mkdir()
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"version": 1, "allow": [], "ask": [], "deny": []}))
    config = {
        "version": 1,
        "harness": "claude",
        "launch": "launch-one",
        "directory": str(folder),
        "session": "claude_first",
        "workspace": str(project),
        "rules": str(rules),
        "supervisor_url": "http://127.0.0.1:11434",
        "supervisor_model": "gemma4:e4b",
        "approval_timeout": 2,
        "review_timeout": 2,
    }
    manifest = {"workspace": str(project), "native_session": None, "session": "claude_first", "integration": "hooks"}
    launching.save_manifest(folder, manifest)
    launching.write_private_json(folder / "hook-config.json", config)
    store = Store(folder / "sessions.sqlite3")
    store.select("claude_first", create=True)
    store.close()
    return config


def data(config, kind, native, **extra):
    turn = {} if kind == "SessionStart" else {"prompt_id": "prompt-" + native}
    return {"hook_event_name": kind, "session_id": native, "cwd": config["workspace"], **turn, **extra}


def tell(config, kind, native, **extra):
    return native_hooks.record_event(follow(config), kind, data(config, kind, native, **extra))


def tool(config, native, form, reviewer=None, call="toolu_1"):
    adapter = HookAdapter(follow(config), reviewer or Reviewer(Review("BLOCK", "no", 0.0)), form)
    call = data(config, "PreToolUse", native, tool_name="Bash", tool_input={"command": "npm test"}, tool_use_id=call)
    try:
        return asyncio.run(adapter.process(call))["hookSpecificOutput"]["permissionDecision"]
    finally:
        adapter.close()


def test_work_goes_on_after_clear_without_the_old_instructions(launch):
    assert "gemma4:e4b checks the actions" in tell(launch, "SessionStart", "one", source="startup")["systemMessage"]
    tell(launch, "UserPromptSubmit", "one", prompt="Do not touch the exports")
    assert "new conversation" in tell(launch, "SessionStart", "two", source="clear")["systemMessage"]
    tell(launch, "UserPromptSubmit", "two", prompt="Run the tests")
    reviewer = Reviewer()
    assert tool(launch, "two", None, reviewer) == "allow"
    assert "Run the tests" in reviewer.batches[0] and "exports" not in reviewer.batches[0]
    # Again: each cleared conversation has a record of its own, and each can be continued later.
    tell(launch, "SessionStart", "three", source="clear")
    tell(launch, "UserPromptSubmit", "three", prompt="Hello")
    root = native_hooks.Path(launch["directory"])
    assert len(cleared_records(root)) == 2
    rows = list_sessions(root.parent, harness="claude-hooks")
    assert {row["native_session"] for row in rows} == {"one", "two", "three"}


@pytest.mark.parametrize("source", ["startup", "resume", "compact", "fork", None])
def test_any_other_unknown_conversation_is_refused(launch, source):
    tell(launch, "SessionStart", "one", source="startup")
    with pytest.raises(FirewallError, match="claude resume"):
        tell(launch, "SessionStart", "two", source=source)
    assert cleared_records(launch["directory"]) == []


def test_the_agent_can_change_neither_record_folder(launch):
    from coding_agent_firewall_proxy.contracts import Action
    from coding_agent_firewall_proxy.permission_packs import apply_packs
    from coding_agent_firewall_proxy.rules import DEFAULT_RULES

    native_hooks.Path(launch["rules"]).write_text(json.dumps(apply_packs(DEFAULT_RULES, ["self-protection"])))
    tell(launch, "SessionStart", "one", source="startup")
    tell(launch, "SessionStart", "two", source="clear")
    config = follow(launch)
    for folder in (launch["directory"], config["directory"]):
        target = str(native_hooks.Path(folder) / "cleared.json")
        action = Action("c", "Write", "function", {"file_path": target, "content": "{}"}, {})
        assert native_hooks.policy_for(config).decide(action) == "DENY"


def test_late_calls_of_the_old_conversation_are_refused(launch):
    tell(launch, "SessionStart", "one", source="startup")
    tell(launch, "SessionStart", "two", source="clear")
    with pytest.raises(FirewallError):
        tool(launch, "one", None)


def test_every_time_in_this_session_lasts_until_the_agent_closes(launch):
    tell(launch, "SessionStart", "one", source="startup")
    tell(launch, "UserPromptSubmit", "one", prompt="Fix it")
    assert tool(launch, "one", Form("approved_session")) == "allow"
    tell(launch, "SessionStart", "two", source="clear")
    tell(launch, "UserPromptSubmit", "two", prompt="Go on")
    assert tool(launch, "two", Form("denied"), call="toolu_2") == "allow"  # Without a question.
    store = Store(native_hooks.Path(follow(launch)["directory"]) / "sessions.sqlite3")
    try:
        assert sum(event["kind"] == KIND for event in store.history(store.selected)) == 1
    finally:
        store.close()


def test_the_question_server_follows_the_new_record(launch, monkeypatch):
    tell(launch, "SessionStart", "one", source="startup")
    seen = []

    async def review(config, event, ctx):
        seen.append(config["session"])
        return {}

    monkeypatch.setattr(mcp_approval, "review_event", review)
    server = mcp_approval.create_server(launch)
    call = lambda: asyncio.run(server.call_tool("review", {"event": {}}))  # noqa: E731
    try:
        call()
        tell(launch, "SessionStart", "two", source="clear")
        call()
    except TypeError:
        pytest.skip("This version of the MCP package calls tools another way.")
    assert seen[0] == "claude_first" and seen[1] == cleared_records(launch["directory"])[0]


def test_the_end_of_a_launch_counts_all_records_and_continues_the_last_used_one(launch):
    root = native_hooks.Path(launch["directory"])
    manifest = json.loads((root / "launch.json").read_text())
    tell(launch, "SessionStart", "one", source="startup")
    tell(launch, "UserPromptSubmit", "one", prompt="First")
    tell(launch, "SessionStart", "two", source="clear")
    tell(launch, "UserPromptSubmit", "two", prompt="Second")
    tell(launch, "SessionStart", "three", source="clear")  # Nothing was written in it, so it cannot be continued.
    observed, journals, folder, last = launching.finish_launch(root, "claude_first", manifest)
    assert observed and len(journals) == 3 and last["native_session"] == "two"
    assert folder.name == last["session"] == cleared_records(root)[0]


def test_a_cleared_record_is_open_as_long_as_its_launch_runs(launch):
    root = native_hooks.Path(launch["directory"])
    tell(launch, "SessionStart", "one", source="startup")
    tell(launch, "SessionStart", "two", source="clear")
    child = root.parent / cleared_records(root)[0]
    assert not launching.is_open(root) and not launching.is_open(child)
    with run_lock(root):
        assert launching.is_open(root) and launching.is_open(child)
        with pytest.raises(FirewallError, match="already open"):
            launching.begin_launch(child)
    launching.begin_launch(root)  # A later launch of the first conversation starts from there again.
    assert follow(launch) == launch
