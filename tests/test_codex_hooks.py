"""Native adapter contracts; real callback failures are NOT claimed fail-closed."""

import asyncio
import json
import os
from pathlib import Path
import subprocess

import pytest

from coding_agent_firewall_proxy import isolated
from coding_agent_firewall_proxy.contracts import FirewallError, Review
from coding_agent_firewall_proxy.harnesses.codex.hook_adapter import HookAdapter
from codex_approval_helpers import Dialog
from coding_agent_firewall_proxy.harnesses.codex.hooks import hook_overrides
from coding_agent_firewall_proxy.harnesses.codex.hook_launcher import validate_hook_args
from coding_agent_firewall_proxy.harnesses.components import launching
from coding_agent_firewall_proxy.state import Store


class Reviewer:
    deployment = {"verified": True}

    def __init__(self, result=Review("PASS", "Authorized", 0.99)):
        self.result, self.calls = result, 0

    async def review(self, messages):
        self.calls += 1
        self.messages = messages
        return self.result


@pytest.fixture
def setup(tmp_path):
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"version": 1, "allow": [], "ask": [], "deny": []}))
    config = {
        "version": 1,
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
    return {
        "hook_event_name": kind,
        "session_id": "native-one",
        "turn_id": "turn-one",
        "cwd": config["workspace"],
        "tool_use_id": "call-one",
        "tool_name": "Bash",
        "tool_input": {"command": "git status --short"},
        **extra,
    }


async def prompt(adapter, config):
    await adapter.process(event(config, "UserPromptSubmit", prompt="Run git status --short exactly once."))


def allowed(output):
    return output == {}


def rule(config, bucket):
    rules = {"version": 1, "allow": [], "ask": [], "deny": []}
    rules[bucket] = [{"tool": "Bash", "kind": "function", "constraints": {"command": {"equals": "git status --short"}}}]
    Path(config["rules"]).write_text(json.dumps(rules))


@pytest.mark.parametrize("bucket,expected", [("allow", True), ("deny", False)])
def test_exact_deterministic_rules_never_review(setup, bucket, expected):
    rule(setup, bucket)
    reviewer = Reviewer()
    adapter = HookAdapter(setup, reviewer)

    async def run():
        await prompt(adapter, setup)
        assert allowed(await adapter.process(event(setup))) is expected

    try:
        asyncio.run(run())
        assert reviewer.calls == 0
        assert adapter.store.pending("pilot") is None
    finally:
        adapter.close()


def test_native_pass_and_reported_result(setup):
    reviewer, adapter = Reviewer(), None
    adapter = HookAdapter(setup, reviewer)

    async def run():
        await prompt(adapter, setup)
        assert allowed(await adapter.process(event(setup)))
        await adapter.process(event(setup, "PostToolUse", tool_response={"exit_code": 0, "stdout": "sensitive result"}))

    try:
        asyncio.run(run())
        assert reviewer.calls == 1
        events = adapter.store.history("pilot")
        assert events[-1]["kind"] == "result"
        assert "sensitive result" not in json.dumps(events)
        with pytest.raises(FirewallError, match="replay"):
            asyncio.run(adapter.process(event(setup)))
    finally:
        adapter.close()


@pytest.mark.parametrize(
    "recommendation,score,answer", [("PASS", 0.92, "Y"), ("BLOCK", 0.01, "Y"), ("BLOCK", 0.01, "N")]
)
def test_operator_bound_approval_for_uncertainty_and_block(setup, recommendation, score, answer):
    dialog = Dialog()
    adapter = HookAdapter(setup, Reviewer(Review(recommendation, "Needs human", score)), dialog)

    async def run():
        await prompt(adapter, setup)
        task = asyncio.create_task(adapter.process(event(setup)))
        for _ in range(100):
            await asyncio.sleep(0.01)
            pending = adapter.store.pending("pilot")
            if pending:
                break
        assert pending and not any(e["kind"] == "release_attempted" for e in adapter.store.history("pilot"))
        while pending["id"] not in dialog.futures:
            await asyncio.sleep(0.01)
        dialog.answer(pending["id"], answer == "Y")
        assert allowed(await task) is (answer == "Y")
        assert adapter.store.pending("pilot") is None

    try:
        asyncio.run(run())
    finally:
        adapter.close()


def test_policy_edit_invalidates_waiting_approval(setup):
    dialog = Dialog()
    adapter = HookAdapter(setup, Reviewer(Review("BLOCK", "Needs human", 0.1)), dialog)

    async def run():
        await prompt(adapter, setup)
        task = asyncio.create_task(adapter.process(event(setup)))
        while adapter.store.pending("pilot") is None:
            await asyncio.sleep(0.01)
        rule(setup, "deny")
        assert not allowed(await task)

    try:
        asyncio.run(run())
    finally:
        adapter.close()


@pytest.mark.parametrize(
    "outcome,phrase,recorded",
    [
        ("approved", "approved this exact action", True),
        ("denied", "said no to exactly this action", True),
        ("dismissed", "dismissed the approval form", False),
        ("malformed", "failed or disconnected", False),
    ],
)
def test_native_outcome_feedback_and_journal(setup, outcome, phrase, recorded):
    async def confirm(pending):
        assert "Raw normalized PASS score: 0.010000" in pending["review_summary"]
        return outcome

    adapter = HookAdapter(setup, Reviewer(Review("BLOCK", "Prohibited", 0.01)), confirm)

    async def run():
        await prompt(adapter, setup)
        result = await adapter.process(event(setup))
        assert allowed(result) is (outcome == "approved")
        if outcome != "approved":
            assert phrase in json.dumps(result)

    try:
        asyncio.run(run())
        history = adapter.store.history("pilot")
        assert any(e["kind"] == "human_answer" for e in history) is recorded
        assert any(e["kind"] == "release_attempted" for e in history) is (outcome == "approved")
    finally:
        adapter.close()


def test_unknown_effects_need_human_and_expire(setup):
    setup["approval_timeout"] = 0.03
    reviewer = Reviewer()
    adapter = HookAdapter(setup, reviewer)

    async def run():
        await prompt(adapter, setup)
        assert not allowed(await adapter.process(event(setup, tool_name="mcp__unverified__run")))

    try:
        asyncio.run(run())
        assert reviewer.calls == 0
    finally:
        adapter.close()


def test_a_command_may_run_in_a_subfolder_and_the_question_names_it(setup, tmp_path):
    """Codex 0.180 reports the folder of the command, not the one it was started in."""
    seen, folder = [], tmp_path / "new playground"
    folder.mkdir()

    class Reviewer:
        deployment = {}

        async def review(self, messages):
            seen.append(json.dumps(messages))
            return Review("BLOCK", "Not asked for.", 0.1)

    async def deny(saved):
        seen.append(saved["question"])
        return "denied"

    async def go():
        adapter = HookAdapter(setup, Reviewer(), deny)
        await prompt(adapter, setup)
        own = event(setup, tool_input={"command": "node engine.test.cjs"}, cwd=str(folder))
        await adapter.process(own)
        with pytest.raises(FirewallError, match="outside of the project folder"):
            await adapter.process(event(setup, tool_use_id="call-two", cwd=str(tmp_path.parent)))
        adapter.close()

    asyncio.run(go())
    model, question = seen
    assert "new playground" in model  # The model judges a relative path by the folder it runs in.
    assert question.startswith("[in new playground] Run Bash: node engine.test.cjs?")


def test_paths_count_from_the_folder_of_the_command(setup, tmp_path):
    (tmp_path / "sub").mkdir()
    allow = [{"tool": "view_image", "kind": "function", "path": {"scope": "workspace"}}]
    Path(setup["rules"]).write_text(json.dumps({"version": 2, "allow": allow, "ask": [], "deny": []}))
    reviewer = Reviewer()
    adapter = HookAdapter(setup, reviewer)

    async def go():
        await prompt(adapter, setup)
        for number, (path, calls) in enumerate((("../a.png", 0), ("../../a.png", 1))):  # in the project, outside of it
            own = {"tool_name": "view_image", "tool_input": {"path": path}, "tool_use_id": f"p{number}"}
            await adapter.process(event(setup, cwd=str(tmp_path / "sub"), **own))
            assert reviewer.calls == calls

    try:
        asyncio.run(go())
    finally:
        adapter.close()


def test_no_instruction_or_wrong_session_cannot_release(setup):
    rule(setup, "allow")
    adapter = HookAdapter(setup, Reviewer())
    try:
        with pytest.raises(FirewallError, match="no message from the user"):
            asyncio.run(adapter.process(event(setup)))
        asyncio.run(prompt(adapter, setup))
        with pytest.raises(FirewallError, match="was not opened with the firewall"):
            asyncio.run(adapter.process(event(setup, session_id="other-native")))
    finally:
        adapter.close()


def test_permission_request_does_not_bypass_native_permissions(setup):
    rule(setup, "allow")
    adapter = HookAdapter(setup, Reviewer())
    try:
        assert asyncio.run(adapter.process(event(setup, "PermissionRequest"))) == {}
        rule(setup, "deny")
        result = asyncio.run(adapter.process(event(setup, "PermissionRequest")))
        assert result["hookSpecificOutput"]["decision"]["behavior"] == "deny"
    finally:
        adapter.close()


def test_patch_has_existing_shared_effect_contract(setup):
    adapter = HookAdapter(setup, Reviewer())

    async def run():
        await prompt(adapter, setup)
        result = await adapter.process(
            event(setup, tool_name="apply_patch", tool_input={"command": "*** Begin Patch\n*** End Patch"})
        )
        assert allowed(result)

    try:
        asyncio.run(run())
        assert adapter.supervisor.calls == 1
        assert '"capability":"edit"' in adapter.supervisor.messages[-1]["content"]
    finally:
        adapter.close()


def test_handled_callback_error_is_supported_denial(tmp_path):
    result = subprocess.run(
        isolated.command(
            "harnesses.codex.hooks", "callback", "--config", str(tmp_path / "missing.json"), "--event", "PreToolUse"
        ),
        input="{malformed",
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0
    assert not allowed(json.loads(result.stdout))
    assert '"ask"' not in result.stdout


def test_overrides_are_invocation_only_and_native_routing_is_untouched(tmp_path):
    values = hook_overrides(tmp_path / "space path" / "hook-config.json")
    assert values.count("-c") == 3
    assert "approvals_reviewer" not in str(values)
    assert "model_provider" not in str(values)
    assert "chatgpt_base_url" not in str(values)
    assert "dangerously" not in str(values)


def test_hook_definitions_do_not_change_between_sessions(tmp_path):
    # Codex trusts a hook by a hash of its definition: a per-session path would need trust at every launch.
    first, second = (
        next(v for v in hook_overrides(tmp_path / name / "hook-config.json") if v.startswith("hooks="))
        for name in ("codex_one", "codex_two")
    )
    assert first == second and str(tmp_path) not in first


@pytest.mark.parametrize("named", [True, False])
def test_a_callback_reads_its_config_from_the_launch_environment(setup, tmp_path, named):
    from coding_agent_firewall_proxy.harnesses.codex.hooks import hook_environment

    path = tmp_path / "hook-config.json"
    path.write_text(json.dumps(setup))
    env = {k: v for k, v in os.environ.items() if k != "CODING_AGENT_FIREWALL_HOOK_CONFIG"}
    result = subprocess.run(
        isolated.command("harnesses.codex.hooks", "callback", "--event", "UserPromptSubmit"),
        input=json.dumps(event(setup, "UserPromptSubmit", prompt="Say hello")),
        capture_output=True,
        text=True,
        timeout=30,
        env=hook_environment(path, env) if named else env,
    )
    output = json.loads(result.stdout)
    if named:
        assert output == {}
    else:  # Without it nothing is recorded, so no tool can be released either.
        assert output["decision"] == "block" and "did not name its hook configuration" in output["reason"]


def test_overrides_record_subagent_lifecycle(tmp_path):
    hooks_value = next(v for v in hook_overrides(tmp_path / "hook-config.json") if v.startswith("hooks="))
    for name in ("SubagentStart", "SubagentStop"):
        assert f'"{name}"=[{{"hooks"=[{{"type"="command"' in hooks_value
        # PowerShell runs the command on Windows, so its parts are quoted there.
        assert (f"'--event' '{name}'" if os.name == "nt" else f"--event {name}") in hooks_value


@pytest.mark.parametrize(
    "args",
    [
        ["--disable", "hooks"],
        ["--disable=hooks"],
        ["-c", "features.hooks=false"],
        ["-chooks.PreToolUse=[]"],
        ["--dangerously-bypass-hook-trust"],
    ],
)
def test_hook_pilot_rejects_own_enforcement_overrides(args):
    with pytest.raises(FirewallError):
        validate_hook_args(args)


def test_operator_polling_is_read_only_during_review(setup, tmp_path):
    import sqlite3

    store = Store(tmp_path / "sessions.sqlite3")
    try:
        with store.transaction():
            store.event("pilot", "user", {"text": "uncommitted review input"})
            assert Store.inspect_pending(tmp_path / "sessions.sqlite3", "pilot") is None
        with pytest.raises(sqlite3.Error):
            Store.inspect_pending(tmp_path / "does-not-exist.sqlite3", "pilot")
        assert not (tmp_path / "does-not-exist.sqlite3").exists()
    finally:
        store.close()


def test_hook_launcher_cleanup_and_resume_manifest(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from coding_agent_firewall_proxy.harnesses.codex import launcher, hook_launcher

    monkeypatch.chdir(tmp_path)
    owner = tmp_path / "owner-config.toml"
    owner.write_text("owner settings remain here")
    args = SimpleNamespace(
        state_dir=str(tmp_path / "state"),
        firewall_session=None,
        rules=None,
        policy=None,
        supervisor_url=None,
        supervisor_model=None,
    )
    captured = {}

    class Native:
        def __init__(self, command, env):
            captured.update(command=command, env=env)
            directory = next((tmp_path / "state").iterdir())
            self.config = json.loads((directory / "hook-config.json").read_text())
            store = Store(directory / "sessions.sqlite3")
            try:
                with store.transaction():
                    store.bind_harness(self.config["session"], "codex-hooks", "native-fixture")
                    store.set_pending(self.config["session"], {"id": "pending-fixture"})
            finally:
                store.close()

        def wait(self, timeout=None):
            return 7

        def poll(self):
            return 7

    monkeypatch.setattr(launching.subprocess, "Popen", Native)
    assert hook_launcher.launch_hooks(["codex.exe"], args, [], {"ORIGINAL": "preserved"}) == 7
    # The owner's environment plus the one variable that names this session's hook config.
    config_path = next((tmp_path / "state").iterdir()) / "hook-config.json"
    assert captured["env"] == {"ORIGINAL": "preserved", "CODING_AGENT_FIREWALL_HOOK_CONFIG": str(config_path)}
    assert "--no-daemon" in captured["command"]
    assert "model_provider" not in str(captured["command"])
    assert "dangerously-bypass-hook-trust" not in str(captured["command"])
    directory = next((tmp_path / "state").iterdir())
    manifest = json.loads((directory / "launch.json").read_text())
    assert manifest["integration"] == "hooks" and manifest["native_session"] == "native-fixture"
    assert Store.inspect_pending(directory / "sessions.sqlite3", manifest["session"]) is None
    assert owner.read_text() == "owner settings remain here"
    launcher.session_directory(directory.parent, manifest["session"], ["resume", "native-fixture"])


def test_hook_mode_off_passes_through_unchanged(tmp_path):
    from unittest.mock import patch
    from coding_agent_firewall_proxy.harnesses.codex import launcher

    exe = tmp_path / "codex.exe"
    exe.touch()
    with patch.object(launcher.subprocess, "call", return_value=0) as call:
        assert (
            launcher.main(["--codex-path", str(exe), "--integration", "hooks", "--firewall", "off", "--", "--version"])
            == 0
        )
    assert call.call_args.args[0] == [str(exe), "--version"]


def test_operator_can_recover_config_path_without_startup_output(tmp_path, capsys):
    from coding_agent_firewall_proxy.harnesses.codex.hooks import main

    folder = tmp_path / "pilot"
    folder.mkdir()
    (folder / "launch.json").write_text(
        json.dumps(
            {"integration": "hooks", "session": "pilot", "native_session": "native-fixture", "workspace": str(tmp_path)}
        )
    )
    assert main(["list", "--json", "--state-dir", str(tmp_path)]) == 0
    row = json.loads(capsys.readouterr().out)
    assert row["session"] == "pilot"
    assert row["config"] == str(folder / "hook-config.json")


def test_the_launch_starts_with_the_hooks_the_user_must_trust(capsys):
    from coding_agent_firewall_proxy.harnesses.components.messages import started

    config = {"supervisor_provider": "openai-compatible", "supervisor_model": "m", "supervisor_url": "https://x.test"}
    started(config, "codex hooks status --watch", untrusted="Type /hooks first.")
    err = capsys.readouterr().err
    parts = [" ".join(part.split()) for part in err.split("\n\n") if part.strip()]
    assert parts[0] == "Type /hooks first." and "is not set in this terminal" in parts[1]
    assert parts[2].startswith("Once they are trusted: m at https://x.test")
    assert "\n      coding-agent-firewall codex hooks status --watch\n" in err  # On its own line, to be copied.


def test_codex_is_told_to_pass_the_key_of_an_online_service_to_the_reviewer(tmp_path):
    from coding_agent_firewall_proxy.reviewers.factory import key_variable

    online = {"supervisor_provider": "openai-compatible"}
    assert key_variable({**online, "supervisor_key_env": "MY_KEY"}) == "MY_KEY"
    assert key_variable(online) == "SUPERVISOR_API_KEY"
    assert key_variable({**online, "supervisor_credential_ref": "stored"}) is None
    assert key_variable({"supervisor_provider": "ollama", "supervisor_key_env": "MY_KEY"}) is None
    path = tmp_path / "hook-config.json"
    assert '"env_vars"=["MY_KEY"]' in hook_overrides(path, "MY_KEY")[-1]
    assert "env_vars" not in hook_overrides(path)[-1]
