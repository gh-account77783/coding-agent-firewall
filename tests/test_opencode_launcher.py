"""Invocation-only settings, native registration gate and OFF behavior."""

import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from coding_agent_firewall_proxy.contracts import FirewallError
from coding_agent_firewall_proxy.harnesses.opencode import launcher


def arguments(tmp_path):
    return SimpleNamespace(
        workspace=str(tmp_path),
        state_dir=str(tmp_path / "state"),
        rules=None,
        policy=None,
        supervisor_url=None,
        supervisor_model=None,
    )


def confirm(kwargs, version=launcher.VERSION):
    """What the plugin does in every OpenCode process: it says that its hooks are in place."""
    config = json.loads(Path(kwargs["env"]["CODING_AGENT_FIREWALL_OPENCODE_CONFIG"]).read_text())
    ready = {"nonce": config["nonce"], "version": version, "workspace": config["workspace"]}
    launcher.save(Path(config["ready_path"]), ready)
    return config["nonce"]


def native(**kwargs):
    """OpenCode as the launcher starts it: its plugin confirms, and it ends."""
    confirm(kwargs)
    return SimpleNamespace(wait=lambda: 0, poll=lambda: 0)


@pytest.mark.parametrize(
    "native,expected",
    [
        ([], []),
        (["--session", "native"], ["--session", "native"]),
        (["mini"], ["mini"]),
        (["run", "Read fixture"], ["run", "Read fixture"]),
    ],
)
def test_native_settings_and_registration_gate(tmp_path, monkeypatch, native, expected):
    launched = []
    owner_env = {
        "OPENCODE_CONFIG_CONTENT": json.dumps(
            {"model": "native/model", "providers": {"native": {"settings": {"unchanged": True}}}}
        )
    }
    original = owner_env.copy()

    def diagnostic(command, **kwargs):
        if "--version" in command:
            return SimpleNamespace(returncode=0, stdout="opencode v2.2.5\n")
        assert command == ["fixture-exe", "api", "agent.list", "--standalone"]
        config = json.loads(Path(kwargs["env"]["CODING_AGENT_FIREWALL_OPENCODE_CONFIG"]).read_text())
        assert config["native_choice_forms"] == (native[:1] not in (["mini"], ["run"]))
        launcher.save(
            Path(config["ready_path"]),
            {"nonce": config["nonce"], "version": launcher.VERSION, "workspace": config["workspace"]},
        )
        return SimpleNamespace(returncode=0)

    def popen(command, **kwargs):
        launched.append((command, kwargs))
        confirm(kwargs)
        return SimpleNamespace(wait=lambda: 0, poll=lambda: 0)

    monkeypatch.setattr(launcher.subprocess, "run", diagnostic)
    monkeypatch.setattr(launcher.subprocess, "Popen", popen)
    assert launcher.launch(["fixture-exe"], native, arguments(tmp_path), owner_env) == 0
    assert launched[0][0] == ["fixture-exe", "--standalone", *expected]
    env = launched[0][1]["env"]
    content = json.loads(env["OPENCODE_CONFIG_CONTENT"])
    assert content["model"] == "native/model"
    assert content["providers"]["native"]["settings"] == {"unchanged": True}
    assert len(content["plugins"]) == 1
    assert owner_env == original
    assert not (tmp_path / "opencode.json").exists()


def test_opencode_works_in_the_folder_that_is_protected(tmp_path, monkeypatch):
    """`opencode mini` and `opencode run` follow PWD, which a shell may have left at another folder or at a link."""
    started = []

    def check(command, **kwargs):
        if "--version" in command:
            return SimpleNamespace(returncode=0, stdout="opencode v2.2.5\n")
        started.append(kwargs)
        config = json.loads(Path(kwargs["env"]["CODING_AGENT_FIREWALL_OPENCODE_CONFIG"]).read_text())
        ready = {"nonce": config["nonce"], "version": launcher.VERSION, "workspace": config["workspace"]}
        launcher.save(Path(config["ready_path"]), ready)
        return SimpleNamespace(returncode=0)

    def popen(command, **kwargs):
        started.append(kwargs)
        confirm(kwargs)
        return SimpleNamespace(wait=lambda: 0, poll=lambda: 0)

    monkeypatch.setattr(launcher.subprocess, "run", check)
    monkeypatch.setattr(launcher.subprocess, "Popen", popen)
    project = tmp_path / "project"
    project.mkdir()
    args = arguments(tmp_path)
    args.workspace = str(project)
    assert launcher.launch(["fixture-exe"], ["mini"], args, {"PWD": str(tmp_path)}) == 0
    assert [(kwargs["cwd"], kwargs["env"]["PWD"]) for kwargs in started] == [
        (project.resolve(), str(project.resolve()))
    ] * 2


@pytest.mark.parametrize("ends", ["never", "by itself"])
def test_a_session_whose_plugin_does_not_confirm_is_closed_or_reported(tmp_path, monkeypatch, capsys, ends):
    """OpenCode goes on without a plugin that fails. The check before the start is another process and proves nothing."""
    from coding_agent_firewall_proxy.harnesses.components import launching

    names, stopped = [], threading.Event()

    def check(command, **kwargs):
        if "--version" in command:
            return SimpleNamespace(returncode=0, stdout="opencode v2.2.5\n")
        names.append(confirm(kwargs))
        return SimpleNamespace(returncode=0)

    def popen(command, **kwargs):
        config = json.loads(Path(kwargs["env"]["CODING_AGENT_FIREWALL_OPENCODE_CONFIG"]).read_text())
        assert not Path(config["ready_path"]).exists() and config["nonce"] not in names
        if ends == "by itself":
            return SimpleNamespace(wait=lambda: 0, poll=lambda: 0)
        return SimpleNamespace(wait=lambda: stopped.wait(10) and 1, poll=lambda: 1 if stopped.is_set() else None)

    monkeypatch.setattr(launcher.subprocess, "run", check)
    monkeypatch.setattr(launcher.subprocess, "Popen", popen)
    monkeypatch.setattr(launcher, "CONFIRM_SECONDS", 0.2)
    monkeypatch.setattr(launching, "stop_owned", lambda child: stopped.set())
    assert launcher.launch(["fixture-exe"], [], arguments(tmp_path), {}) == 1
    said = " ".join(capsys.readouterr().err.split())
    assert ("OpenCode was closed: the firewall's plugin did not start" in said) == (ends == "never")
    assert "nothing was checked" in said or "nothing would have been checked" in said


def test_missing_plugin_never_launches_coding_client(tmp_path, monkeypatch):
    monkeypatch.setattr(
        launcher.subprocess, "run", lambda cmd, **kw: SimpleNamespace(returncode=0, stdout="opencode v2.2.5\n")
    )
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda *a, **kw: pytest.fail("unguarded coding client started"))
    with pytest.raises(FirewallError, match="did not register"):
        launcher.launch(["fixture"], [], arguments(tmp_path), {})


def test_off_forwards_without_plugin_or_provider_override(tmp_path, monkeypatch):
    received = []
    monkeypatch.setattr(launcher, "command_for", lambda *a, **kw: ["fixture"])
    monkeypatch.setattr(launcher.subprocess, "call", lambda cmd, **kw: received.append((cmd, kw)) or 0)
    assert launcher.main(["--firewall", "off", "--workspace", str(tmp_path), "--", "--version"]) == 0
    assert received[0][0] == ["fixture", "--version"]
    assert "CODING_AGENT_FIREWALL_OPENCODE_CONFIG" not in received[0][1]["env"]


def test_custom_setup_directory_is_resolvable(tmp_path):
    exe = (
        tmp_path / "tools/node_modules/@opencode/cli/bin" / ("opencode.exe" if launcher.os.name == "nt" else "opencode")
    )
    exe.parent.mkdir(parents=True)
    exe.write_text("fixture")
    assert launcher.command_for(state_dir=tmp_path) == [str(exe.resolve())]


def test_register_existing_tool_and_resolve_without_long_path(tmp_path, monkeypatch):
    exe = tmp_path / "existing tool" / "opencode.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"fixture")
    state = tmp_path / "state"
    checked = []

    def version(command, **kwargs):
        checked.append(command)
        return SimpleNamespace(returncode=0, stdout="opencode v2.2.5\n")

    monkeypatch.setattr(launcher.subprocess, "run", version)
    monkeypatch.setattr(launcher.subprocess, "call", lambda *a, **kw: pytest.fail("unexpected npm install"))
    assert launcher.main(["setup", "--state-dir", str(state), "--opencode-path", str(exe)]) == 0
    assert checked == [[str(exe.resolve()), "--version"]]
    assert launcher.command_for(state_dir=state) == [str(exe.resolve())]
    # Explicit override remains available, but a stale registration cannot fall
    # through to an unrelated/global CLI when no override is supplied.
    exe.unlink()
    with pytest.raises(FirewallError, match="moved or is missing"):
        launcher.command_for(state_dir=state)


def test_wrong_version_never_replaces_registration(tmp_path, monkeypatch):
    exe = tmp_path / "opencode.exe"
    exe.write_bytes(b"fixture")
    record = tmp_path / "state" / "tool.json"
    launcher.save(record, {"version": 1, "cli_version": launcher.VERSION, "executable": "preserve"})
    before = record.read_bytes()
    monkeypatch.setattr(
        launcher.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=0, stdout="opencode v1.19.5\n")
    )
    with pytest.raises(SystemExit):
        launcher.main(["setup", "--state-dir", str(record.parent), "--opencode-path", str(exe)])
    assert record.read_bytes() == before


def test_setup_reuses_managed_pin_without_npm(tmp_path, monkeypatch):
    exe = (
        tmp_path / "tools/node_modules/@opencode/cli/bin" / ("opencode.exe" if launcher.os.name == "nt" else "opencode")
    )
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"fixture")
    monkeypatch.setattr(
        launcher.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=0, stdout="opencode v2.2.5\n")
    )
    monkeypatch.setattr(launcher.subprocess, "call", lambda *a, **kw: pytest.fail("unexpected reinstall"))
    assert launcher.main(["setup", "--state-dir", str(tmp_path)]) == 0
    assert launcher.command_for(state_dir=tmp_path) == [str(exe.resolve())]
