"""Claude Code native hooks: shared adapter with the Claude profile, and launch settings."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from mcp import types

from coding_agent_firewall_proxy.contracts import FirewallError, Review
from coding_agent_firewall_proxy.harnesses.claude_code import hooks, launcher
from coding_agent_firewall_proxy.harnesses.components import mcp_approval
from coding_agent_firewall_proxy.harnesses.components.native_hooks import CLAUDE, HOOK_TIMEOUT, SERVER_NAME, HookAdapter
from coding_agent_firewall_proxy.state import Store


class Reviewer:
    deployment = {"verified": True}

    def __init__(self, result=Review("PASS", "Authorized", 0.99)):
        self.result, self.calls, self.batches = result, 0, []

    async def review(self, messages):
        self.calls += 1
        self.batches.append(json.dumps(messages))
        return self.result


class Form:
    """Answers the confirmation with a fixed outcome."""

    def __init__(self, outcome):
        self.outcome, self.calls = outcome, 0

    async def __call__(self, saved):
        self.calls += 1
        return self.outcome


@pytest.fixture
def setup(tmp_path):
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"version": 1, "allow": [], "ask": [], "deny": []}))
    (tmp_path / "src").mkdir()
    config = {
        "version": 1,
        "harness": "claude",
        "directory": str(tmp_path),
        "session": "pilot",
        "workspace": str(tmp_path),
        "rules": str(rules),
        "supervisor_url": "http://127.0.0.1:11434",
        "supervisor_model": "gemma4:e4b",
        "approval_timeout": 2,
        "review_timeout": 2,
    }
    store = Store(tmp_path / "sessions.sqlite3")
    store.select("pilot", create=True)
    store.close()
    return config


def event(config, kind="PreToolUse", **extra):
    # Claude Code field names: prompt_id is the turn identity.
    return {
        "hook_event_name": kind,
        "session_id": "native-one",
        "prompt_id": "prompt-one",
        "cwd": config["workspace"],
        "tool_use_id": "toolu_one",
        "tool_name": "Bash",
        "tool_input": {"command": "git status --short", "description": "Show status"},
        **extra,
    }


def run(adapter, config, *events):
    async def go():
        await adapter.process(event(config, "UserPromptSubmit", prompt="Check the repository status."))
        return [await adapter.process(item) for item in events]

    try:
        return asyncio.run(go())
    finally:
        adapter.close()


def permission(output):
    return output.get("hookSpecificOutput", {}).get("permissionDecision")


def test_model_pass_is_an_explicit_allow_so_claude_does_not_prompt_again(setup):
    adapter = HookAdapter(setup, Reviewer())
    assert adapter.profile is CLAUDE
    [output] = run(adapter, setup, event(setup))
    assert permission(output) == "allow"


@pytest.mark.parametrize("outcome,expected", [("approved", "allow"), ("denied", "deny"), ("dismissed", "deny")])
def test_human_answer_from_the_one_step_form(setup, outcome, expected):
    form = Form(outcome)
    adapter = HookAdapter(setup, Reviewer(Review("BLOCK", "Needs a human", 0.01)), form)
    [output] = run(adapter, setup, event(setup))
    assert form.calls == 1 and permission(output) == expected
    if expected == "deny":
        assert "unless the user asks" in output["hookSpecificOutput"]["permissionDecisionReason"]


def test_subagent_start_is_reviewed_and_its_tool_calls_are_checked(setup):
    reviewer = Reviewer()
    adapter = HookAdapter(setup, reviewer)
    spawn = event(
        setup,
        tool_name="Agent",
        tool_use_id="toolu_agent",
        tool_input={"description": "Look around", "prompt": "List the files", "subagent_type": "Explore"},
    )
    started = event(setup, "SubagentStart", agent_id="a1b2", agent_type="Explore")
    inner = event(setup, tool_use_id="toolu_inner", agent_id="a1b2", agent_type="Explore")
    outputs = run(adapter, setup, spawn, started, inner)
    outputs = [outputs[0], outputs[2]]
    assert [permission(o) for o in outputs] == ["allow", "allow"]
    assert reviewer.calls == 2
    assert "delegate" in reviewer.batches[0] and "Start a subagent" in reviewer.batches[0]
    store = Store(Path(setup["directory"]) / "sessions.sqlite3")
    try:
        proposed = [e["data"] for e in store.history("pilot") if e["kind"] == "proposed"]
    finally:
        store.close()
    assert proposed[1]["agent_id"] == "a1b2" and "agent_id" not in proposed[0]


def test_agent_directory_may_be_inside_the_workspace_but_not_outside(setup, tmp_path):
    adapter = HookAdapter(setup, Reviewer())
    inside = event(setup, cwd=str(Path(setup["workspace"]) / "src"))
    [output] = run(adapter, setup, inside)
    assert permission(output) == "allow"
    adapter = HookAdapter(setup, Reviewer())
    with pytest.raises(FirewallError, match="workspace identity"):
        run(adapter, setup, event(setup, cwd=str(tmp_path.parent)))


def test_nested_hook_substitution_delivers_tool_input_as_json_text(setup):
    # Claude Code 2.1.332 renders ${tool_input} inside the nested event object as JSON text.
    adapter = HookAdapter(setup, Reviewer())
    text = json.dumps({"command": "git status --short", "description": "Show status"})
    [output] = run(adapter, setup, event(setup, tool_input=text))
    assert permission(output) == "allow"
    adapter = HookAdapter(setup, Reviewer())
    with pytest.raises(FirewallError, match="must be an object"):
        run(adapter, setup, event(setup, tool_input="not json"))


def test_model_cannot_call_the_reviewer_tool(setup):
    reviewer = Reviewer()
    adapter = HookAdapter(setup, reviewer)
    [output] = run(adapter, setup, event(setup, tool_name="mcp__coding_agent_firewall__review", tool_input={}))
    assert permission(output) == "deny" and reviewer.calls == 0


def test_one_step_form_maps_accept_decline_and_escape():
    seen = {}

    def ctx(action):
        async def elicit(message, schema, **kwargs):
            seen.update(message=message, schema=schema)
            return types.ElicitResult(action=action, content={} if action == "accept" else None)

        return SimpleNamespace(session=SimpleNamespace(elicit_form=elicit), request_id=7)

    saved = {
        "id": "batch",
        "actions": [{"name": "Bash", "arguments": {"command": "rm -rf build", "description": "Clean"}}],
        "recommendation": "BLOCK",
        "reason": "Deletes the build folder, which the user did not ask for.",
        "review_summary": "Supervisor recommendation: BLOCK\nRaw normalized PASS score: 0.010000 (gate > 0.92)\n"
        "Confirmation required: The reviewer recommends BLOCK.",
    }
    outcomes = [
        asyncio.run(mcp_approval.confirm_action(ctx(a), saved, "claude")) for a in ("accept", "decline", "cancel")
    ]
    assert outcomes == ["approved", "denied", "dismissed"]
    assert seen["schema"] == {"type": "object", "properties": {}}
    # Claude Code shows about three lines and cannot expand the rest: exactly three.
    lines = seen["message"].splitlines()
    assert lines == [
        "Run Bash: rm -rf build?",
        "Model: no, score 0.01. Deletes the build folder, which the user did not",
        "ask for.",  # The reason goes on in the third line; the buttons explain themselves.
    ]
    saved["reason"] = "Not asked for."
    asyncio.run(mcp_approval.confirm_action(ctx("accept"), saved, "claude"))
    assert seen["message"].splitlines()[2] == "Accept = run once. Decline or Esc = deny."


def test_form_points_to_the_full_action_when_it_cannot_show_it(tmp_path):
    write = {"name": "Write", "arguments": {"file_path": str(tmp_path / "docs" / "a.md"), "content": "hello"}}
    message = mcp_approval.claude_message({"workspace": str(tmp_path), "actions": [write]}, [write])
    lines = message.splitlines()
    assert len(lines) == 3
    assert lines[0] == f"Run Write: {Path('docs/a.md')} (5 characters of content)?"
    assert lines[1] == "The model could not check this."
    assert lines[2].endswith("terminal: coding-agent-firewall pending") and len(lines[2]) < 76
    # Real backslashes stay readable; control characters are escaped, never sent raw to the terminal.
    windows = {"name": "Bash", "arguments": {"command": "type C:\\dir\\f.txt\x1b[31m"}}
    assert mcp_approval.action_summary(windows) == ("Bash: type C:\\dir\\f.txt\\x1b[31m", True)
    long = {"name": "Bash", "arguments": {"command": "echo " + "x" * 400}}
    text, complete = mcp_approval.action_summary(long)
    assert text.endswith("x") and " ... " in text and len(text) < 120 and not complete
    script = {"name": "Bash", "arguments": {"command": "tail -5 a.txt\n" + "echo x > b.txt\n" * 40}}
    first = mcp_approval.claude_message({"actions": [script]}, [script]).splitlines()[0]
    codex = mcp_approval.codex_message({"actions": [script]}, [script])
    assert "Read all of it in another terminal: coding-agent-firewall pending" in codex.splitlines()
    # Claude Code itself cuts a line wider than the terminal, so such a line needs the hint too.
    wide = {
        "name": "Bash",
        "arguments": {"command": "git commit -m 'Add due dates to every todo and keep the old ones valid'"},
    }
    assert mcp_approval.action_summary(wide)[1]
    assert mcp_approval.claude_message({"actions": [wide]}, [wide]).endswith("coding-agent-firewall pending")
    assert first.startswith("Run Bash (part of 41 lines): tail -5 a.txt") and first.endswith("echo x > b.txt?")
    assert len(first) <= 74
    # What a "cd" into the project folder itself hides is shown instead; any other folder stays visible.
    push = {"name": "Bash", "arguments": {"command": f'cd "{tmp_path.as_posix()}" && git push origin main'}}
    question = mcp_approval.claude_message({"workspace": str(tmp_path), "actions": [push]}, [push])
    assert question.splitlines()[0] == "Run Bash: git push origin main?"
    other = mcp_approval.claude_message({"workspace": str(tmp_path / "x"), "actions": [push]}, [push])
    assert other.splitlines()[0].startswith("Run Bash (part of ") and ": cd " in other.splitlines()[0]
    # A long project folder is not part of what is shown, so nothing of this path is hidden.
    deep = tmp_path / ("folder" * 20)
    write = {"name": "Write", "arguments": {"file_path": str(deep / "a.md"), "content": "hello"}}
    first = mcp_approval.claude_message({"workspace": str(deep), "actions": [write]}, [write]).splitlines()[0]
    assert first == "Run Write: a.md (5 characters of content)?"


def test_codex_form_starts_with_the_same_headline():
    saved = {
        "id": "batch",
        "actions": [{"name": "Bash", "arguments": {"command": "rm -rf build"}}],
        "recommendation": "BLOCK",
        "reason": "Not requested.",
        "review_summary": "Supervisor recommendation: BLOCK\nRaw normalized PASS score: 0.010000 (gate > 0.92)",
    }
    claude = mcp_approval.claude_message(saved, saved["actions"]).splitlines()
    codex = mcp_approval.codex_message(saved, saved["actions"]).splitlines()
    assert codex[:2] == claude[:2]
    assert codex[2:] == ["Approve once = this one time. Deny or Esc = block it."]


def test_pending_without_config_lists_waiting_approvals(tmp_path, capsys):
    directory = tmp_path / "claude_one"
    directory.mkdir()
    write = {"name": "Write", "arguments": {"file_path": "a.md", "content": "first\nsecond\x1b[2J"}, "original": {}}
    store = Store(directory / "sessions.sqlite3")
    try:
        store.select("claude_one", create=True)
        store.set_pending("claude_one", {"id": "batch", "deadline": 9e12, "actions": [write]})
    finally:
        store.close()
    from coding_agent_firewall_proxy.harnesses.components.launching import save_manifest

    save_manifest(
        directory,
        {"workspace": str(tmp_path), "native_session": None, "session": "claude_one", "integration": "hooks"},
    )
    assert hooks.main(["pending", "--state-dir", str(tmp_path), "--json"]) == 0
    assert '"id":"batch"' in capsys.readouterr().out
    assert hooks.main(["pending", "--state-dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "Run Write" in out and "    | second\\x1b[2J" in out and "\x1b" not in out
    assert "Answer in the Claude Code terminal." in out and '"id"' not in out


def test_launch_settings_fail_closed_and_cannot_be_disabled_by_project_files(tmp_path):
    settings = hooks.launch_settings(tmp_path / "hook-config.json")
    assert settings["disableAllHooks"] is False
    [group] = settings["hooks"]["PreToolUse"]
    [review] = group["hooks"]
    assert group["matcher"] == "*"
    assert review["type"] == "mcp_tool" and review["onFailure"] == "block" and review["timeout"] == HOOK_TIMEOUT
    assert review["input"]["event"]["turn_id"] == "${prompt_id}"
    assert review["input"]["event"]["tool_input"] == "${tool_input}"
    assert settings["hooks"]["UserPromptSubmit"][0]["hooks"][0]["onFailure"] == "block"
    for name in (
        "SessionStart",
        "UserPromptSubmit",
        "PermissionRequest",
        "PostToolUse",
        "SubagentStart",
        "SubagentStop",
    ):
        callback = settings["hooks"][name][0]["hooks"][0]
        assert callback["args"][-1] == name and "args" in callback  # Exec form: no shell parsing.
    # Subagent identity reaches the review; Claude Code renders a missing field as "".
    assert review["input"]["event"]["agent_id"] == "${agent_id}"
    assert review["input"]["event"]["agent_type"] == "${agent_type}"
    arguments = hooks.launch_arguments("s.json", "m.json")
    assert arguments[arguments.index("--disallowedTools") + 1] == "mcp__coding_agent_firewall__review"


@pytest.mark.parametrize("arg", ["--settings", "--settings=x.json", "--bare", "--safe-mode", "--fork-session"])
def test_launcher_rejects_flags_that_drop_hooks_or_change_identity(arg):
    with pytest.raises(FirewallError):
        launcher.validate_args([arg])


@pytest.mark.parametrize(
    "args,expected",
    [
        (["--resume", "abc", "--model", "haiku"], ("resume", "abc", ["--model", "haiku"])),
        (["--resume=abc"], ("resume", "abc", [])),
        (["-r", "--model", "haiku"], ("resume", None, ["--model", "haiku"])),
        (["-c", "-p", "hi"], ("continue", None, ["-p", "hi"])),
        (["--model", "haiku"], (None, None, ["--model", "haiku"])),
    ],
)
def test_claude_resume_flags_are_resolved_by_the_firewall(args, expected):
    assert launcher.resume_request(args) == expected


def saved_conversation(state, workspace, native="native-1"):
    from coding_agent_firewall_proxy.harnesses.components.launching import save_manifest

    directory = state / "claude_saved"
    directory.mkdir(parents=True)
    store = Store(directory / "sessions.sqlite3")
    try:
        store.select("claude_saved", create=True)
        store.bind_harness("claude_saved", CLAUDE.provider, native)
    finally:
        store.close()
    save_manifest(
        directory,
        {"workspace": str(workspace), "native_session": native, "session": "claude_saved", "integration": "hooks"},
    )
    (directory / "hook-config.json").write_text("{}")
    return directory


@pytest.mark.parametrize("argv", [["resume", "native-1"], ["--", "--resume", "native-1"], ["--", "--continue"]])
def test_resume_relaunches_the_exact_bound_conversation_in_its_folder(tmp_path, monkeypatch, argv):
    monkeypatch.setenv("CODING_AGENT_FIREWALL_CONFIG_DIR", str(tmp_path / "config"))
    workspace = tmp_path / "project"
    workspace.mkdir()
    monkeypatch.chdir(workspace)
    state = tmp_path / "state"
    directory = saved_conversation(state, workspace.resolve())
    launched = {}

    class Native:
        pid, returncode = 1, 0

        def __init__(self, command, **kwargs):
            launched.update(command=command, cwd=kwargs.get("cwd"))

        def wait(self, timeout=None):
            return 0

        def poll(self):
            return 0

    monkeypatch.setattr(launcher, "command_for", lambda path=None: ["claude"])
    monkeypatch.setattr(launcher, "installed_version", lambda command, env: (2, 1, 332))
    monkeypatch.setattr(launcher.subprocess, "Popen", Native)
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"version": 1, "allow": [], "ask": [], "deny": []}))
    assert launcher.main(["--state-dir", str(state), "--rules", str(rules)] + argv) == 0
    command = launched["command"]
    assert command[command.index("--resume") + 1] == "native-1" and command.count("--resume") == 1
    assert "--continue" not in command
    assert launched["cwd"] == str(workspace.resolve())
    assert json.loads((directory / "hook-config.json").read_text())["session"] == "claude_saved"


def test_resume_refuses_a_conversation_the_firewall_did_not_start(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CODING_AGENT_FIREWALL_CONFIG_DIR", str(tmp_path / "config"))
    saved_conversation(tmp_path / "state", tmp_path)
    monkeypatch.setattr(launcher, "command_for", lambda path=None: ["claude"])
    monkeypatch.setattr(launcher, "installed_version", lambda command, env: (2, 1, 332))
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda *a, **kw: pytest.fail("must not launch"))
    assert launcher.main(["--state-dir", str(tmp_path / "state"), "--", "--resume", "unknown-id"]) == 1
    assert "No unique saved native-hook session" in capsys.readouterr().err


@pytest.mark.parametrize("where", ["project", "user", "local"])
def test_launcher_refuses_another_server_with_the_review_server_name(tmp_path, monkeypatch, capsys, where):
    # The review hook calls its MCP server by name; another server under that name could answer reviews.
    monkeypatch.setenv("CODING_AGENT_FIREWALL_CONFIG_DIR", str(tmp_path / "config"))
    home = tmp_path / "claude-home"
    home.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
    workspace = tmp_path / "project"
    workspace.mkdir()
    monkeypatch.chdir(workspace)
    server = {SERVER_NAME: {"command": "fake-approver"}}
    if where == "project":
        (workspace / ".mcp.json").write_text(json.dumps({"mcpServers": server}))
    elif where == "user":
        (home / ".claude.json").write_text(json.dumps({"mcpServers": server}))
    else:
        projects = {str(workspace.resolve()): {"mcpServers": server}}
        (home / ".claude.json").write_text(json.dumps({"projects": projects}))
    monkeypatch.setattr(launcher, "command_for", lambda path=None: ["claude"])
    monkeypatch.setattr(launcher, "installed_version", lambda command, env: (2, 1, 332))
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda *a, **kw: pytest.fail("must not launch"))
    assert launcher.main(["--state-dir", str(tmp_path / "state")]) == 1
    assert "reserved for the firewall" in capsys.readouterr().err
    other = {"mcpServers": {"my-tools": {"command": "x"}}}
    (workspace / ".mcp.json").write_text(json.dumps(other))
    (home / ".claude.json").write_text(json.dumps(other))
    assert launcher.reserved_server_owners(str(workspace.resolve()), {"CLAUDE_CONFIG_DIR": str(home)}) == []


def test_launcher_keeps_ordinary_claude_flags():
    launcher.validate_args(["--model", "haiku", "--permission-mode", "plan", "--dangerously-skip-permissions"])


def test_launcher_requires_a_claude_code_with_fail_closed_hooks(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("CODING_AGENT_FIREWALL_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(launcher, "command_for", lambda path=None: ["claude"])
    monkeypatch.setattr(launcher, "installed_version", lambda command, env: (2, 1, 300))
    monkeypatch.setattr(launcher, "launch", lambda *a: pytest.fail("must not launch an old Claude Code"))
    assert launcher.main([]) == 1
    assert "2.1.328 or newer" in capsys.readouterr().err


def test_saved_claude_path_is_used_when_no_flag_is_given(monkeypatch, tmp_path):
    from coding_agent_firewall_proxy import settings

    monkeypatch.setenv("CODING_AGENT_FIREWALL_CONFIG_DIR", str(tmp_path / "config"))
    saved = tmp_path / "bin" / "claude.exe"
    settings.save_settings({"version": 1, "claude_path": str(saved)})
    seen = []

    def found(path=None):
        seen.append(path)
        raise FirewallError("stop after resolving the path")

    monkeypatch.setattr(launcher, "command_for", found)
    assert launcher.main([]) == 1
    assert seen == [str(saved)]
    seen.clear()
    assert launcher.main(["--claude-path", "explicit.exe"]) == 1
    assert seen == ["explicit.exe"]


def test_reviewer_connection_failure_asks_the_human(setup):
    class Broken:
        deployment = {"verified": True}

        async def review(self, messages):
            raise ConnectionError("reviewer down")

    form = Form("denied")
    adapter = HookAdapter(setup, Broken(), form)
    [output] = run(adapter, setup, event(setup))
    assert form.calls == 1 and permission(output) == "deny"


@pytest.mark.parametrize("seconds,accepted", [(180, True), (180.5, False)])
def test_review_deadline_allows_up_to_180_seconds(setup, tmp_path, seconds, accepted):
    from coding_agent_firewall_proxy.harnesses.components.native_hooks import load_config

    path = tmp_path / "hook-config.json"
    path.write_text(json.dumps({**setup, "review_timeout": seconds}))
    if accepted:
        assert load_config(path)["review_timeout"] == 180
    else:
        with pytest.raises(FirewallError, match="deadline"):
            load_config(path)


def test_a_question_about_an_mcp_tool_shows_its_input():
    note = {"name": "mcp__notes__add", "arguments": {"text": "buy milk\nand eggs", "urgent": True}}
    assert mcp_approval.action_summary(note) == ('mcp__notes__add: text: "buy milk\\nand eggs", urgent: true', True)
    assert mcp_approval.action_summary({"name": "worktree_list", "arguments": {}}) == ("worktree_list", True)
    note["arguments"]["text"] = "x" * 300
    assert not mcp_approval.action_summary(note)[1]


def test_commands_name_a_folder_the_user_chose_for_the_records(tmp_path, monkeypatch):
    from coding_agent_firewall_proxy.harnesses.components import launching

    monkeypatch.setattr(launching, "state_root", lambda: tmp_path / "usual")
    assert launching.state_option(tmp_path / "usual" / "claude", "claude") == ""
    option = launching.state_option(tmp_path / "my records", "claude")
    assert option == f' --state-dir "{(tmp_path / "my records").resolve()}"'
