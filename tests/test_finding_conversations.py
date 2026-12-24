"""Finding a conversation again: by its first words and the last work, not by when a window was closed."""

import io
import os
from pathlib import Path
import threading

import pytest

from coding_agent_firewall_proxy import doctor, ui
from coding_agent_firewall_proxy.harnesses.claude_code import launcher
from coding_agent_firewall_proxy.harnesses.components import hook_sessions, records
from coding_agent_firewall_proxy.harnesses.components.launching import save_manifest
from coding_agent_firewall_proxy.state import Store
from test_doctor import local_setup, reviewer  # noqa: F401 - pytest fixture


def conversation(root, name, native, workspace, says=None, *, at=0.0):
    folder = root / name
    folder.mkdir(parents=True)
    save_manifest(
        folder, {"session": name, "integration": "hooks", "native_session": native, "workspace": str(workspace)}
    )
    store = Store(folder / "sessions.sqlite3")
    try:
        store.select(name, create=True)
        store.bind_harness(name, "claude-hooks", native)
        if says:
            store.event(name, "user", {"text": says, "turn_id": "t"})
            store.db.execute("UPDATE events SET created=? WHERE kind='user'", (at,))
            store.db.commit()
    finally:
        store.close()


@pytest.fixture
def root(tmp_path):
    here = tmp_path / "Invoice App"
    here.mkdir()
    root = tmp_path / "state"
    conversation(root, "claude_a", "native-a", here, "Fix issue 1\nfrom docs/issues.md", at=2_000_000_000)
    conversation(root, "claude_b", "native-b", here, "Add the CSV export", at=1_900_000_000)
    conversation(root, "claude_c", "native-c", here)
    return root


def test_the_list_shows_first_words_and_the_latest_work_first(root, monkeypatch, capsys):
    rows = hook_sessions.list_sessions(root, harness="claude-hooks")
    monkeypatch.setattr(hook_sessions.sys, "stdin", io.StringIO())
    monkeypatch.setattr(hook_sessions.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: "1")
    assert hook_sessions.select_session(rows)["native_session"] == "native-a"
    lines = capsys.readouterr().err.splitlines()
    assert "Invoice App" in lines[1] and '"Fix issue 1 from docs/issues.md"' in lines[1] and "native-a" in lines[2]
    assert '"Add the CSV export"' in lines[3]
    assert not any("native-c" in line for line in lines)  # Nothing was said in it, so it cannot be continued.


def test_continue_says_which_one_opens_and_that_a_newer_one_exists(root, tmp_path, monkeypatch, capsys):
    from argparse import Namespace

    here = tmp_path / "Invoice App"
    monkeypatch.chdir(here)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    folder = tmp_path / "claude" / "projects" / launcher.re.sub(r"[^A-Za-z0-9]", "-", str(here.resolve()))
    folder.mkdir(parents=True)
    args = Namespace(state_dir=str(root), command=None, native_session=None)

    def opened(name, when):
        (folder / name).write_text("private")
        os.utime(folder / name, (when, when))
        assert launcher.resolve_resume(args, "continue", None)["native_session"] == "native-a"
        return " ".join(capsys.readouterr().err.split())

    assert "Fix issue 1" in opened("notes.jsonl", 2_100_000_000)
    other = "0a1b2c3d-0000-4000-8000-0123456789ab.jsonl"
    assert "without the firewall" not in opened(other, 1_990_000_000)
    said = opened(other, 2_000_000_100)
    assert "without the firewall" in said and "private" not in said


def test_the_last_action_names_who_decided(root, monkeypatch):
    """Round 7: "The model wrote: Your rules require ..." although no model was used."""
    path = root / "claude_a" / "sessions.sqlite3"
    store = Store(path)
    action = {"call_id": "c", "name": "Bash", "kind": "function", "arguments": {"command": "git push"}}
    try:
        store.event("claude_a", "proposed", {"id": "b1", "actions": [action]})
        note = {"batch": "b1", "recommendation": None, "reason": "Your rules require you to approve this tool."}
        store.event("claude_a", "review", note)
        store.event("claude_a", "waiting_for_user", {"batch": "b1"})
        monkeypatch.setattr(
            records, "journals", lambda harness: [(path, "claude_a", "x")] if harness == "claude" else []
        )
        shown = "\n".join(records.last_action())
        assert "nobody answered" in shown and "The model wrote" not in shown
        store.event("claude_a", "proposed", {"id": "b2", "actions": [action]})
        store.event("claude_a", "review", {"batch": "b2", "recommendation": "BLOCK", "reason": "Not asked for."})
        assert "The model wrote: Not asked for." in "\n".join(records.last_action())
    finally:
        store.close()


def test_doctor_does_not_call_an_untested_online_model_ok(reviewer, monkeypatch, capsys):  # noqa: F811
    local_setup(monkeypatch)
    monkeypatch.setattr(doctor, "is_online", lambda config: True)
    monkeypatch.setattr(ui, "mark", lambda good: str(good))
    monkeypatch.setattr(doctor, "mark", lambda good: str(good))
    doctor.main([])
    [line] = [line for line in capsys.readouterr().out.splitlines() if "Model" in line]
    assert line.split()[0] == "None" and "is configured. Not contacted" in line
    doctor.main(["--live"])
    [line] = [line for line in capsys.readouterr().out.splitlines() if "Model" in line]
    assert "test review answered with a score" in line


def test_a_cut_text_above_a_list_says_how_much_is_missing():
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.data_structures import Size
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output.vt100 import Vt100_Output

    for lines, cut in ((12, True), (40, False)):
        drawn = io.StringIO()
        output = Vt100_Output(drawn, lambda lines=lines: Size(rows=lines, columns=60), term="xterm")
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=output):
            for seconds, key in ((0.4, "\x1b[6~"), (0.6, "\x1b[6~"), (0.8, "\x1b[6~"), (1.2, "\r")):
                threading.Timer(seconds, pipe.send_text, [key]).start()  # A person looks before the next key.
            screen = ui.Screen("Your choices", tuple(f"   Setting {number}" for number in range(12)), 1, 5)
            assert ui.menu(screen, [ui.Option("save", "Save"), ui.Option("quit", "Quit")], "save") == "save"
        assert ("PgUp/PgDn" in drawn.getvalue()) is cut
        assert ("more above" in drawn.getvalue()) is cut  # Page Down moved the text.


def test_paths_of_records_stay_out_of_the_first_line(root):
    [row] = [
        r for r in hook_sessions.with_work(hook_sessions.list_sessions(root, harness="claude-hooks")) if not r["first"]
    ]
    assert hook_sessions.described(row).endswith("no message yet") and str(
        Path(row["workspace"]).parent
    ) not in hook_sessions.described(row)
