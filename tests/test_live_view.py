"""The live view: one readable line per decision, from a session's journal."""

import json
from pathlib import Path

import pytest

from coding_agent_firewall_proxy.contracts import FirewallError
from coding_agent_firewall_proxy.harnesses.claude_code.hooks import main as claude_hooks
from coding_agent_firewall_proxy.harnesses.components import live_view
from coding_agent_firewall_proxy.harnesses.components.messages import SUBAGENT_STALE
from coding_agent_firewall_proxy.harnesses.opencode.launcher import main as opencode
from coding_agent_firewall_proxy.state import Store


def propose(store, name, batch, tool, arguments, **extra):
    action = {"name": tool, "arguments": arguments}
    store.event(name, "proposed", {"id": batch, "actions": [action], **extra})


def record(directory, name):
    """A session with one of each outcome."""
    directory.mkdir(parents=True)
    store = Store(directory / "sessions.sqlite3")
    store.select(name, create=True)
    store.event(name, "user", {"text": "Commit my changes"})
    propose(store, name, "b1", "Read", {"file_path": "shop.py"})
    store.event(name, "authorized", {"batch": "b1", "source": "rules"})
    propose(store, name, "b2", "Bash", {"command": "git commit -m x"})
    store.event(name, "review", {"batch": "b2", "recommendation": "PASS", "approval_score": 0.971})
    store.event(name, "authorized", {"batch": "b2", "source": "supervisor"})
    propose(store, name, "b3", "Bash", {"command": "git push"})
    store.event(name, "review", {"batch": "b3", "recommendation": "BLOCK", "approval_score": 0.03})
    store.event(name, "waiting_for_user", {"batch": "b3"})
    store.event(name, "canceled", {"batch": "b3", "reason": "native approval denied"})
    propose(store, name, "b4", "Read", {"file_path": ".env"})
    store.event(name, "denied", {"batch": "b4", "reason": "deterministic DENY"})
    propose(store, name, "b5", "Bash", {"command": "ls"}, agent_id="a1")
    store.event(name, "denied", {"batch": "b5", "reason": SUBAGENT_STALE})
    store.event(name, "hook_activity", {"phase": "technical_refusal", "event": "PreToolUse", "error": "ContextFull"})
    store.close()


EXPECTED = [
    ("you", "Commit my changes", ""),
    ("allowed", "Read: shop.py", "your rules"),
    ("allowed", "Bash: git commit -m x", "model: yes, score 0.97"),
    ("asks you", "Bash: git push", "model: no, score 0.03"),
    ("blocked", "Bash: git push", "you said no"),
    ("blocked", "Read: .env", "your rules"),
    ("blocked", "[subagent] Bash: ls", "it belongs to an earlier message"),
    ("refused", "an action", "this session is full"),
]


def check(output):
    lines = [line for line in output.splitlines() if line[2:4].isdigit()]
    assert len(lines) == len(EXPECTED)
    for line, (outcome, action, reason) in zip(lines, EXPECTED, strict=True):
        assert outcome in line and action in line and reason in line, line


def test_claude_sessions_are_shown_one_decision_per_line(tmp_path, capsys):
    directory = tmp_path / "claude_one"
    record(directory, "claude_one")
    manifest = {"integration": "hooks", "session": "claude_one", "workspace": str(tmp_path), "native_session": None}
    (directory / "launch.json").write_text(json.dumps(manifest))
    assert claude_hooks(["status", "--state-dir", str(tmp_path)]) == 0
    output = capsys.readouterr().out
    check(output)
    assert tmp_path.name in output
    # The raw form for bug reports keeps commands and prompts out.
    assert claude_hooks(["status", "--json", "--state-dir", str(tmp_path)]) == 0
    raw = capsys.readouterr().out
    assert '"kind":"proposed"' in raw and "git push" not in raw and "Commit my changes" not in raw


def test_opencode_sessions_look_the_same(tmp_path, capsys):
    workspace = tmp_path / "workspaces" / "w1"
    record(workspace / "sessions" / "abc", "oc_abc")
    (workspace / "native-config.json").write_text(json.dumps({"workspace": str(tmp_path / "my-project")}))
    assert opencode(["status", "--state-dir", str(tmp_path)]) == 0
    output = capsys.readouterr().out
    check(output)
    assert "my-project" in output


def test_watching_shows_recent_decisions_once_and_then_new_ones(tmp_path, monkeypatch, capsys):
    record(tmp_path / "s", "s")
    path = tmp_path / "s" / "sessions.sqlite3"
    rounds = []

    def sleep(seconds):
        rounds.append(seconds)
        if len(rounds) == 1:
            store = Store(path)
            propose(store, "s", "b9", "Bash", {"command": "echo new"})
            store.event("s", "authorized", {"batch": "b9", "source": "human"})
            store.close()
        if len(rounds) == 3:
            raise KeyboardInterrupt

    monkeypatch.setattr(live_view.time, "sleep", sleep)
    monkeypatch.setattr(live_view, "RECENT", 2)
    with pytest.raises(KeyboardInterrupt):
        live_view.follow(lambda: [(path, "s", str(tmp_path))], watch=True)
    lines = [line for line in capsys.readouterr().out.splitlines() if line[2:4].isdigit()]
    assert len(lines) == 3 and "echo new" in lines[-1] and "you approved it" in lines[-1]


def test_the_past_of_other_sessions_is_not_shown(tmp_path, monkeypatch, capsys):
    targets = []
    for name in ("new", "old"):
        path = tmp_path / name / "sessions.sqlite3"
        path.parent.mkdir()
        store = Store(path)
        store.select(name, create=True)
        propose(store, name, "b1", "Bash", {"command": f"echo {name}-past"})
        store.event(name, "authorized", {"batch": "b1", "source": "rules"})
        store.close()
        targets.append((path, name, str(tmp_path / name)))

    def sleep(seconds):
        if len(targets) == 3:
            raise KeyboardInterrupt
        targets.append(targets[1])
        store = Store(targets[1][0])
        propose(store, "old", "b2", "Bash", {"command": "echo old-now"})
        store.event("old", "authorized", {"batch": "b2", "source": "rules"})
        store.close()

    monkeypatch.setattr(live_view.time, "sleep", sleep)
    with pytest.raises(KeyboardInterrupt):
        live_view.follow(lambda: list(targets), watch=True)
    out = capsys.readouterr().out
    assert "new-past" in out and "old-now" in out and "old-past" not in out


def test_without_a_session_it_says_so(tmp_path):
    with pytest.raises(FirewallError, match="No session was found yet"):
        live_view.follow(lambda: [], watch=False)


def test_text_from_the_agent_cannot_control_the_terminal(tmp_path, capsys):
    store = Store(tmp_path / "sessions.sqlite3")
    store.select("s", create=True)
    propose(store, "s", "b1", "Bash", {"command": "echo \x1b[2J\nran  fake"})
    store.event("s", "authorized", {"batch": "b1", "source": "rules"})
    store.close()
    live_view.follow(lambda: [(Path(tmp_path) / "sessions.sqlite3", "s", str(tmp_path))], watch=False)
    output = capsys.readouterr().out
    assert "\x1b" not in output and output.count("\n") == 2


def test_a_long_command_stays_on_one_line(monkeypatch, capsys):
    monkeypatch.setenv("COLUMNS", "100")
    live_view.show((0, "allowed", "Bash: " + "git add shop.py && " * 9, "model: yes, score 1.00"))
    line = capsys.readouterr().out.rstrip("\n")
    assert len(line) < 100 and " ... " in line and line.endswith("   model: yes, score 1.00")


def test_the_commands_of_the_other_agents_work_or_name_the_right_one(tmp_path, monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(live_view, "follow", lambda targets, watch: seen.append(watch) or 0)
    assert opencode(["hooks", "status", "--watch", "--state-dir", str(tmp_path)]) == 0 and seen == [True]
    with pytest.raises(SystemExit):
        opencode(["hooks", "list", "--state-dir", str(tmp_path)])
    said = capsys.readouterr().err
    assert "coding-agent-firewall opencode status" in said and "--firewall off" not in said
