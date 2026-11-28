"""User-facing resume shortcuts retain exact native identity and operator state."""

import io
from unittest.mock import patch

import pytest

from coding_agent_firewall_proxy.contracts import FirewallError
from coding_agent_firewall_proxy.harnesses.codex import launcher, hook_launcher, sessions
from coding_agent_firewall_proxy.state import Store


def saved(root, name="firewall-one", native="native-one", *, integration="hooks", manifest_native=True):
    directory = root / name
    directory.mkdir(parents=True)
    workspace = root.parent / "original workspace"
    workspace.mkdir(exist_ok=True)
    manifest = {
        "session": name,
        "native_session": native if manifest_native else None,
        "workspace": str(workspace),
        "integration": integration,
        "settings": {"FIREWALL_POLICY": str(root.parent / "original-policy.md")},
    }
    launcher.save_manifest(directory, manifest)
    store = Store(directory / "sessions.sqlite3")
    try:
        store.select(name, create=True)
        with store.transaction():
            store.bind_harness(name, "codex-hooks" if integration == "hooks" else "codex-subscription", native)
    finally:
        store.close()
    return directory, manifest


def test_shortcut_restores_firewall_and_original_workspace_and_policy(tmp_path):
    root = tmp_path / "state"
    directory, manifest = saved(root)
    with (
        patch.object(launcher, "command_for", return_value=["codex.exe"]),
        patch.object(
            launcher,
            "native_info",
            return_value={"version": "codex-cli 0.166.0", "no_daemon": True, "hooks": True, "login": "chatgpt"},
        ),
        patch.object(hook_launcher, "launch_hooks", return_value=0) as run,
    ):
        assert launcher.main(["resume", "native-one", "--state-dir", str(root)]) == 0
    args, native_args = run.call_args.args[1:3]
    assert args.firewall_session == "firewall-one"
    assert native_args == ["-C", manifest["workspace"], "resume", "native-one"]
    _, _, restored = launcher.session_directory(root, args.firewall_session, native_args)
    assert (
        launcher.settings_for(args, restored, {"FIREWALL_POLICY": "different"})["FIREWALL_POLICY"]
        == manifest["settings"]["FIREWALL_POLICY"]
    )


def test_picker_shows_verified_sessions_and_selects_one(tmp_path, monkeypatch, capsys):
    root = tmp_path / "state"
    saved(root)
    saved(root, "retired", "native-old", integration="gateway")
    incomplete = root / "incomplete"
    incomplete.mkdir()
    launcher.save_manifest(
        incomplete,
        {"session": "incomplete", "integration": "hooks", "native_session": None, "workspace": str(tmp_path)},
    )
    rows = sessions.list_sessions(root)
    assert [r["session"] for r in rows] == ["firewall-one"]
    monkeypatch.setattr(sessions.sys, "stdin", io.StringIO())
    monkeypatch.setattr(sessions.sys.stdin, "isatty", lambda: True)
    choices = iter(["bad", "0", "1"])
    monkeypatch.setattr("builtins.input", lambda _: next(choices))
    assert sessions.select_session(rows)["native_session"] == "native-one"
    output = capsys.readouterr().err
    assert "firewall-one" in output and "original workspace" in output
    assert "retired" not in output and "incomplete" not in output


def test_picker_cancel_does_not_launch_native(tmp_path, monkeypatch):
    saved(tmp_path / "state")
    monkeypatch.setattr(sessions.sys, "stdin", io.StringIO())
    monkeypatch.setattr(sessions.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: "q")
    with patch.object(launcher, "command_for") as command:
        assert launcher.main(["resume", "--state-dir", str(tmp_path / "state")]) == 0
        command.assert_not_called()


def test_resume_recovers_native_binding_without_mutating_catalog(tmp_path):
    root = tmp_path / "state"
    directory, manifest = saved(root, manifest_native=False)
    before = (directory / "launch.json").read_bytes()
    rows = sessions.list_sessions(root)
    assert rows[0]["native_session"] == "native-one"
    assert (directory / "launch.json").read_bytes() == before
    _, _, recovered = launcher.session_directory(
        root, "firewall-one", ["-C", manifest["workspace"], "resume", "native-one"]
    )
    assert recovered["native_session"] == "native-one"
    assert (directory / "launch.json").read_bytes() == before


def test_ambiguous_native_identity_and_wrong_firewall_are_rejected(tmp_path):
    root = tmp_path / "state"
    saved(root)
    saved(root, "duplicate", "native-one")
    rows = sessions.list_sessions(root)
    with pytest.raises(FirewallError, match="unique"):
        sessions.select_session(rows, "native-one")
    with pytest.raises(FirewallError, match="unique"):
        sessions.select_session(rows, "native-one", "different")


def test_inconsistent_and_missing_journals_cannot_be_resumed(tmp_path):
    root = tmp_path / "state"
    directory, manifest = saved(root)
    launcher.save_manifest(directory, {**manifest, "native_session": "different"})
    assert sessions.list_sessions(root) == []
    other = root / "missing"
    other.mkdir()
    launcher.save_manifest(other, {**manifest, "session": "missing"})
    assert sessions.list_sessions(root) == []
    assert not (other / "sessions.sqlite3").exists()


def test_picker_requires_terminal_or_explicit_id(tmp_path, monkeypatch):
    saved(tmp_path / "state")
    monkeypatch.setattr(sessions.sys, "stdin", io.StringIO())
    with pytest.raises(FirewallError, match="interactive"):
        sessions.select_session(sessions.list_sessions(tmp_path / "state"))


def test_shortcut_off_uses_normal_native_resume_without_state_lookup(tmp_path):
    with (
        patch.object(launcher, "command_for", return_value=["codex.exe"]),
        patch.object(launcher.subprocess, "call", return_value=0) as run,
        patch.object(sessions, "list_sessions") as catalog,
    ):
        assert launcher.main(["--firewall", "off", "resume", "native-one"]) == 0
        catalog.assert_not_called()
        assert run.call_args.args[0] == ["codex.exe", "resume", "native-one"]
