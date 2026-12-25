"""A question fits the window, and a permission for later is offered only for what can be read."""

import json
import textwrap

import pytest

from coding_agent_firewall_proxy.contracts import Review
from coding_agent_firewall_proxy.harnesses.components import launching
from coding_agent_firewall_proxy.harnesses.components.approval_text import TAKEN, question, whole_action
from coding_agent_firewall_proxy.harnesses.components.native_hooks import HookAdapter
from test_claude_hooks import Form as Answer, Reviewer, event, permission, run, setup  # noqa: F401 - pytest fixture

SIZES = [(60, 20), (80, 24), (110, 36), (200, 60)]
COMMANDS = {
    "short": "npm test",
    "line": "python -m invoices add 'Human Resources' 120.50 --date 2024-05-01 --note 'second half of the year'",
    "words": "echo " + "word " * 90 + "END",
    "lines": "\n".join(f"echo line {number}" for number in range(40)),
}


def saved(command, reason="The user did not ask for this, and it writes to a file outside of the project."):
    return {
        "actions": [{"name": "Bash", "arguments": {"command": command}}],
        "recommendation": "BLOCK",
        "reason": reason,
        "session_choice": True,
    }


@pytest.mark.parametrize("window", SIZES)
@pytest.mark.parametrize("client", ["codex", "opencode"])
@pytest.mark.parametrize("command", COMMANDS.values(), ids=COMMANDS)
def test_question_and_answers_fit(client, window, command):
    text, offered = question(client, saved(command), window)
    taken, margin = TAKEN[client]
    rows = sum(len(textwrap.wrap(line, window[0] - margin)) or 1 for line in text.splitlines())
    assert rows + (3 if offered else 2) + taken <= window[1]
    if offered:  # Everything can be read: nothing of the command is missing.
        assert "not shown" not in text and "END" in text or command != COMMANDS["words"]
        assert "pending" not in text


LONG_REASON = " ".join(f"because{number}" for number in range(60))


@pytest.mark.parametrize("window", [(112, 18), *SIZES])
@pytest.mark.parametrize("command", COMMANDS.values(), ids=COMMANDS)
@pytest.mark.parametrize("reason", ["Not asked for.", LONG_REASON], ids=["short", "long"])
def test_what_an_opencode_question_leaves_out_can_be_read_page_by_page(window, command, reason):
    asked = saved(command, reason)
    text, offered = question("opencode", asked, window)
    pages = whole_action(asked, window)
    taken, margin = TAKEN["opencode"]
    width = window[0] - margin

    def rows(shown):
        return sum(len(textwrap.wrap(line, width)) or 1 for line in shown.splitlines())

    squeezed = "".join(text.split())
    if not pages:  # Nothing is missing, so there is nothing more to show.
        assert "".join(command.split()) in squeezed.replace("|", "") and reason.split()[-1] in text
        return
    assert rows(text) + (3 if offered else 2) + 1 + taken <= window[1]
    assert "pending" not in text  # No second terminal is needed.
    assert all(rows(page) + 3 + taken <= window[1] for page in pages)
    assert all(page.startswith(f"Part {number} of {len(pages)}") for number, page in enumerate(pages, 1))
    whole = "".join("".join(page.splitlines()[1:]) for page in pages)
    whole = "".join(whole.split()).replace("|", "")
    assert "".join(reason.split()) in whole and "".join(command.split()) in whole


def test_the_question_does_not_waste_its_rows_on_empty_lines():
    command = (
        "\n@'\nbody { color: red }\nh1 { color: blue }\n" + "p { margin: 0 }\n" * 20 + "'@ | Set-Content style.css\n\""
    )
    text, _ = question("opencode", saved(command), (112, 18))
    assert "body { color: red }" in text and "Set-Content style.css" in text


def test_every_time_needs_the_whole_action():
    def offered(client, name, window):
        return question(client, saved(COMMANDS[name]), window)[1]

    for client in ("claude", "codex", "opencode"):
        assert all(offered(client, "short", window) for window in SIZES)
        assert not any(offered(client, "lines", window) for window in SIZES[:3])
    assert not offered("opencode", "words", (60, 20)) and offered("opencode", "words", (110, 36))
    assert not offered("claude", "words", (80, 24))
    assert offered("claude", "line", (80, 24)) and not offered("claude", "line", (50, 24))


def test_claude_code_gets_three_lines_that_fit():
    for window in SIZES:
        for command in COMMANDS.values():
            lines = question("claude", saved(command), window)[0].splitlines()
            assert len(lines) == 3 and max(map(len, lines)) <= window[0] - 6
    first, second, third = question("claude", saved(COMMANDS["line"]))[0].splitlines()
    # The second line is marked, so that no command can put words there that look like the firewall's.
    assert second.startswith("| ") and first + second[2:] == f"Run Bash: {COMMANDS['line']}?"
    assert third.startswith("Model: no.")


def test_the_form_follows_the_window(setup, monkeypatch):  # noqa: F811
    from pathlib import Path

    command = COMMANDS["line"]
    for columns, expected in ((50, False), (80, True)):
        (Path(setup["directory"]) / launching.WINDOW).write_text(json.dumps({"columns": columns, "lines": 24}))
        form = Saving("approved_session")
        adapter = HookAdapter({**setup, "launch": "x"}, Reviewer(Review("PASS", "No score.")), form)
        call = event(setup, tool_input={"command": command}, tool_use_id=f"toolu_{columns}")
        [output] = run(adapter, setup, call)
        assert form.saved["session_choice"] is expected
        # An answer that was not offered releases nothing.
        assert permission(output) == ("allow" if expected else "deny")
    assert launching.window_of({"directory": str(Path(setup["directory"]) / "none")}) == (80, 24)


class Saving(Answer):
    async def __call__(self, saved):
        self.saved = saved
        return await super().__call__(saved)


def test_after_a_no_of_the_model_claude_code_starts_at_decline(setup):  # noqa: F811
    """Its form starts at Decline only without the switch; the switch comes when the user has said yes before."""
    config, reviewer = {**setup, "launch": "x"}, Reviewer(Review("BLOCK", "No.", 0.0))
    offered = []
    for call, answer in (("a", "approved"), ("b", "approved_session"), ("c", "denied")):
        form = Saving(answer)
        form.saved = None
        adapter = HookAdapter(config, reviewer, form)
        [output] = run(adapter, setup, event(setup, tool_input={"command": "npm test"}, tool_use_id="toolu_" + call))
        assert permission(output) == "allow"
        offered.append(form.saved and form.saved["session_choice"])
    assert offered == [False, True, None]


def test_the_launcher_notes_the_size_and_its_changes(tmp_path, monkeypatch):
    import time

    size = [(100, 30)]
    monkeypatch.setattr(launching, "window_size", lambda: size[0])
    with launching.watching_window(tmp_path):
        assert launching.window_of({"directory": str(tmp_path)}) == (100, 30)
        size[0] = (60, 20)
        ends = time.monotonic() + 5
        while launching.window_of({"directory": str(tmp_path)}) != (60, 20) and time.monotonic() < ends:
            time.sleep(0.05)
        assert launching.window_of({"directory": str(tmp_path), "launched_by": str(tmp_path)}) == (60, 20)
