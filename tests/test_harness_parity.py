"""The same action, in each harness's own shape, gets the same effect contract.

Claude Code and Codex send tool calls in the same names (Bash, Read, Write, Edit);
OpenCode uses its own names and argument keys, translated only for effect lookup.
"""

import pytest

from coding_agent_firewall_proxy.contracts import Action
from coding_agent_firewall_proxy.harnesses.components.native_hooks import CLAUDE, CODEX, normalize
from coding_agent_firewall_proxy.harnesses.opencode.native import effect_for
from coding_agent_firewall_proxy.tool_effects import contract_for

CASES = [
    ("Bash", {"command": "rm -rf build"}, "shell", {"command": "rm -rf build"}),
    ("Read", {"file_path": "notes.txt"}, "read", {"path": "notes.txt"}),
    ("Write", {"file_path": "plan.md", "content": "x"}, "write", {"path": "plan.md", "content": "x"}),
    (
        "Edit",
        {"file_path": "a.py", "old_string": "a", "new_string": "b"},
        "edit",
        {"path": "a.py", "oldString": "a", "newString": "b"},
    ),
]


def native_contract(profile, name, arguments):
    data = normalize(
        profile,
        {
            "hook_event_name": "PreToolUse",
            "tool_name": name,
            "tool_input": arguments,
            "prompt_id" if profile is CLAUDE else "turn_id": "t1",
        },
    )
    return contract_for(Action("c1", data["tool_name"], "function", data["tool_input"], {}), {})


@pytest.mark.parametrize("name,args,oc_name,oc_args", CASES)
def test_same_action_has_the_same_effect_contract_in_every_harness(name, args, oc_name, oc_args):
    claude = native_contract(CLAUDE, name, args)
    codex = native_contract(CODEX, name, args)
    opencode = effect_for(Action("c1", oc_name, "function", oc_args, {}))
    assert claude["capability"] != "unknown"
    assert claude == codex == opencode


def test_claude_nested_tool_input_text_is_decoded_before_lookup():
    # Claude Code's mcp_tool hook delivers ${tool_input} as JSON text.
    assert native_contract(CLAUDE, "Bash", '{"command": "rm -rf build"}') == native_contract(
        CODEX, "Bash", {"command": "rm -rf build"}
    )
