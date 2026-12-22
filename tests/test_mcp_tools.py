"""Tools added by MCP servers: rules for a whole server, and the model as judge only when the user chose that."""

import asyncio
import json
from pathlib import Path

import pytest

from coding_agent_firewall_proxy.contracts import Action, Review
from coding_agent_firewall_proxy.harnesses.codex.hook_adapter import HookAdapter
from coding_agent_firewall_proxy.harnesses.components.native_hooks import CLAUDE, CODEX, REVIEW_TOOL_ID
from coding_agent_firewall_proxy.harnesses.opencode.native import NativeAdapter
from coding_agent_firewall_proxy.permission_packs import current_packs
from coding_agent_firewall_proxy.rules import Policy, validate_rules
from coding_agent_firewall_proxy.tool_effects import AGENT_COORDINATION_TOOLS, added_tool, names_tool, server_patterns
from setup_helpers import LOCAL, REST, RULES, isolate, run_setup
from test_codex_hooks import Reviewer, event, setup  # noqa: F401 - pytest fixture

TOOL = "mcp__github__create_issue"


def rules(**buckets):
    made = {"version": 2, "allow": [], "ask": [], "deny": [], **buckets}
    validate_rules(made)
    return made


def of_server(server):
    return [{"tool": tool, "kind": "function"} for tool in server_patterns(server)]


def decide(made, name):
    return Policy(made, "", "v").decide(Action("c", name, "function", {}, {}))


@pytest.mark.parametrize("name", [TOOL, "github_create_issue", "mcp__github__x"])
def test_one_rule_covers_every_tool_of_a_server(name):
    for bucket, outcome in (("allow", "ALLOW"), ("deny", "DENY"), ("confirm", "CONFIRM")):
        assert decide(rules(**{bucket: of_server("github")}), name) == outcome
    assert decide(rules(allow=of_server("git")), name) == "REVIEW"


def test_a_server_rule_never_reaches_the_agents_own_tools():
    for name in ("web_search", "apply_patch", "shell_command", "exec_command", "spawn_agent", "send_message"):
        assert decide(rules(allow=of_server(name.split("_")[0])), name) == "REVIEW", name
    for pattern in ("*", "_*", "m*", "mcp__*__x", "Ba*", "a_*"):
        assert not names_tool(pattern, "Bash") and not names_tool(pattern, TOOL), pattern
    assert server_patterns("my server!") == ("mcp__my_server___*", "my_server__*")


def test_only_tools_a_server_added_count_as_such():
    def added(name, harness, kind="function"):
        return added_tool(Action("c", name, kind, {} if kind == "function" else "", {}), harness)

    assert added(TOOL, "claude") and added(TOOL, "codex") and added("github_create_issue", "opencode")
    for name in ("Bash", "NewTool", "mcp__github", "mcp____x", "github_create_issue", "CronCreate"):
        assert not added(name, "claude"), name
    for name in ("shell", "execute", "opencode_read_mcp_resource", "web_search", "newtool"):
        assert not added(name, "opencode"), name
    assert not added(TOOL, "claude", "custom")


@pytest.mark.parametrize("profile", [CODEX, CLAUDE])
@pytest.mark.parametrize("choice, asked", [("", True), ("ask", True), ("model", False)])
def test_the_model_judges_mcp_tools_only_when_the_user_chose_it(setup, profile, choice, asked):  # noqa: F811
    config, reviewer, questions = {**setup, "harness": profile.name, "supervisor_mcp_tools": choice}, Reviewer(), []

    async def confirm(saved):
        questions.append(saved)
        return "denied"

    adapter = HookAdapter(config, reviewer, confirm)

    async def run():
        turn = {profile.turn_key: "turn-one"}
        await adapter.process(event(config, "UserPromptSubmit", prompt="Open an issue.", **turn))
        call = event(config, tool_name=TOOL, tool_input={"title": "Bug"}, **turn)
        result = await adapter.process(call)
        own = await adapter.process(event(config, tool_name=REVIEW_TOOL_ID, tool_use_id="own", tool_input={}, **turn))
        assert own["hookSpecificOutput"]["permissionDecision"] == "deny"
        strange = event(config, tool_name="BrandNewTool", tool_use_id="new", tool_input={}, **turn)
        await adapter.process(strange)
        return result

    try:
        result = asyncio.run(run())
    finally:
        adapter.close()
    released = result == {} or result["hookSpecificOutput"]["permissionDecision"] == "allow"
    assert released is not asked and reviewer.calls == (0 if asked else 1)
    assert len(questions) == (2 if asked else 1)  # A tool nobody knows always asks.
    if not asked:
        sent = json.loads(reviewer.messages[1]["content"])["CURRENT_BATCH"]["actions"][0]
        assert sent["effect_contract"]["capability"] == "service_call"


def test_looking_up_an_mcp_tool_runs_also_with_a_pack_saved_earlier():
    names = ("TodoWrite", "todowrite", "todoread", "update_plan", "SubagentHandback", *AGENT_COORDINATION_TOOLS)
    saved = rules(allow=[{"tool": name, "kind": "function", "pack": "agent-state"} for name in names])
    assert decide(saved, "ToolSearch") == "REVIEW" and decide(current_packs(saved), "ToolSearch") == "ALLOW"


def test_a_no_about_an_mcp_tool_asks(tmp_path):
    config = {"directory": str(tmp_path / "s"), "workspace": str(tmp_path), "supervisor_mcp_tools": "model"}
    adapter = NativeAdapter(config, "native", Reviewer(Review("BLOCK", "Not requested", 0.01)))

    async def run():
        await adapter.process({"operation": "prompt", "messageID": "m", "text": "Read the notes."})
        call = {"operation": "review", "tool": "github_delete_repo", "input": {"name": "x"}, "id": "c"}
        return await adapter.process(call)

    try:
        assert asyncio.run(run())["effect"] == "ask"
    finally:
        adapter.close()


def test_a_server_rule_can_be_added_in_setup(monkeypatch, tmp_path):
    isolate(monkeypatch, tmp_path)
    add = [("rules of your own", "add"), ("What should the rule do", "deny"), ("rule about", "server")]
    add += [("MCP server called", "github"), RULES[1]]
    saved, seen = run_setup(monkeypatch, [*LOCAL, RULES[0], *add, *REST])
    assert "every tool of the MCP server github" in seen.last("rules of your own")["text"]
    assert decide(json.loads(Path(saved["rules"]).read_text()), TOOL) == "DENY"
