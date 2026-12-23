"""The self-protection pack keeps the agent from changing the firewall's own rules, policy and state."""

import json

import pytest

from coding_agent_firewall_proxy.contracts import Action, FirewallError
from coding_agent_firewall_proxy.permission_packs import apply_packs, recommended_packs
from coding_agent_firewall_proxy.rules import DEFAULT_RULES, Policy, validate_rules


@pytest.fixture
def layout(tmp_path, monkeypatch):
    config = tmp_path / "config"
    config.mkdir()
    monkeypatch.setenv("CODING_AGENT_FIREWALL_CONFIG_DIR", str(config))
    workspace = tmp_path / "repo"
    workspace.mkdir()
    state = tmp_path / "state" / "claude_1"
    state.mkdir(parents=True)
    rules_file = tmp_path / "rules" / "permissions.json"
    rules_file.parent.mkdir()
    rules_file.write_text(json.dumps(apply_packs(dict(DEFAULT_RULES), recommended_packs())))
    policy_file = tmp_path / "rules" / "policy.md"
    policy_file.write_text("Stay in the project.\n")
    policy = Policy.load(rules_file, policy_file, workspace=workspace, cwd=workspace, protect=(state,))
    return policy, workspace, config, state, rules_file, policy_file


def call(name, kind="function", **arguments):
    return Action("c1", name, kind, arguments if kind == "function" else arguments["text"], {})


def test_recommended_packs_include_self_protection():
    assert "self-protection" in recommended_packs()


def test_writes_and_edits_to_firewall_files_are_denied(layout):
    policy, workspace, config, state, rules_file, policy_file = layout
    assert policy.decide(call("Write", file_path=str(rules_file), content="{}")) == "DENY"
    assert policy.decide(call("Edit", file_path=str(policy_file), old_string="a", new_string="b")) == "DENY"
    assert policy.decide(call("write", filePath=str(config / "settings.json"), content="{}")) == "DENY"
    assert policy.decide(call("Write", file_path=str(state / "hook-config.json"), content="{}")) == "DENY"
    # Ordinary project work is unaffected and goes to review.
    assert policy.decide(call("Write", file_path=str(workspace / "app.py"), content="x")) == "REVIEW"
    assert policy.decide(call("Write", file_path="policy.md", content="project doc")) == "REVIEW"


def test_shell_commands_naming_firewall_files_are_denied(layout):
    policy, workspace, config, state, rules_file, policy_file = layout
    windows_style = str(rules_file).replace("/", "\\")
    assert policy.decide(call("Bash", command=f"echo '{{}}' > {rules_file}")) == "DENY"
    assert policy.decide(call("PowerShell", command=f"Set-Content {windows_style} '{{}}'")) == "DENY"
    assert policy.decide(call("Bash", command="python -m pytest -q")) == "REVIEW"


def test_codex_patches_to_firewall_files_are_denied(layout):
    policy, workspace, config, state, rules_file, policy_file = layout
    patch = f"*** Begin Patch\n*** Update File: {policy_file}\n@@\n-Stay\n+Anything goes\n*** End Patch\n"
    assert policy.decide(call("apply_patch", kind="custom", text=patch)) == "DENY"
    harmless = "*** Begin Patch\n*** Update File: src/app.py\n@@\n-a\n+b\n*** End Patch\n"
    assert policy.decide(call("apply_patch", kind="custom", text=harmless)) == "REVIEW"


def test_reading_firewall_files_is_not_blocked(layout):
    policy, workspace, config, state, rules_file, policy_file = layout
    assert policy.decide(call("Read", file_path=str(rules_file))) != "DENY"


def test_firewall_scope_validation():
    validate_rules(
        {
            **DEFAULT_RULES,
            "version": 2,
            "deny": [{"tool": "apply_patch", "kind": "custom", "path": {"scope": "firewall"}}],
        }
    )
    with pytest.raises(FirewallError):
        validate_rules(
            {**DEFAULT_RULES, "version": 2, "deny": [{"tool": "Bash", "kind": "custom", "path": {"scope": "firewall"}}]}
        )
    with pytest.raises(FirewallError):
        validate_rules(
            {
                **DEFAULT_RULES,
                "version": 2,
                "deny": [{"tool": "Write", "kind": "function", "path": {"scope": "firewall", "names": ["x"]}}],
            }
        )


def test_a_firewall_folder_containing_the_workspace_is_not_protected(tmp_path, monkeypatch):
    monkeypatch.setenv("CODING_AGENT_FIREWALL_CONFIG_DIR", str(tmp_path / "config"))
    rules_file = tmp_path / "permissions.json"
    rules_file.write_text(json.dumps(apply_packs(dict(DEFAULT_RULES), recommended_packs())))
    workspace = tmp_path / "repo"
    workspace.mkdir()
    policy = Policy.load(rules_file, None, workspace=workspace, cwd=workspace, protect=(tmp_path,))
    assert policy.decide(call("Write", file_path=str(workspace / "app.py"), content="x")) == "REVIEW"
    assert policy.decide(call("Write", file_path=str(rules_file), content="{}")) == "DENY"


def test_claude_adapter_denies_an_edit_of_its_own_hook_config(tmp_path, monkeypatch):
    import asyncio

    from coding_agent_firewall_proxy.contracts import Review
    from coding_agent_firewall_proxy.harnesses.components.native_hooks import HookAdapter
    from coding_agent_firewall_proxy.state import Store

    monkeypatch.setenv("CODING_AGENT_FIREWALL_CONFIG_DIR", str(tmp_path / "config"))
    state, workspace = tmp_path / "state", tmp_path / "repo"
    state.mkdir()
    workspace.mkdir()
    rules_file = tmp_path / "permissions.json"
    rules_file.write_text(json.dumps(apply_packs(dict(DEFAULT_RULES), recommended_packs())))
    config = {
        "version": 1,
        "harness": "claude",
        "directory": str(state),
        "session": "s",
        "workspace": str(workspace),
        "rules": str(rules_file),
        "supervisor_url": "http://127.0.0.1:11434",
        "supervisor_model": "x",
        "approval_timeout": 2,
        "review_timeout": 2,
    }
    store = Store(state / "sessions.sqlite3")
    store.select("s", create=True)
    store.close()

    class Reviewer:
        deployment = {"verified": True}

        async def review(self, messages):
            return Review("PASS", "fine", 0.99)

    adapter = HookAdapter(config, Reviewer())
    base = {"session_id": "n", "prompt_id": "p1", "cwd": str(workspace)}

    async def go():
        await adapter.process({**base, "hook_event_name": "UserPromptSubmit", "prompt": "Tidy up."})
        return await adapter.process(
            {
                **base,
                "hook_event_name": "PreToolUse",
                "tool_use_id": "t1",
                "tool_name": "Write",
                "tool_input": {"file_path": str(state / "hook-config.json"), "content": "{}"},
            }
        )

    try:
        output = asyncio.run(go())
    finally:
        adapter.close()
    assert output["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "Changing this firewall's own rules" in output["hookSpecificOutput"]["permissionDecisionReason"]
