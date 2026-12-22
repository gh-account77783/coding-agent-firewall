"""A project the agent works in can never run its own files inside the firewall's processes."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from coding_agent_firewall_proxy import isolated, programs
from coding_agent_firewall_proxy.harnesses.claude_code.hooks import launch_settings, mcp_config
from coding_agent_firewall_proxy.harnesses.codex.hooks import hook_overrides

SHADOWED = ("httpx", "sqlite3", "mcp", "asyncio", "json", "runpy", "site", "coding_agent_firewall_proxy")


@pytest.fixture
def project(tmp_path):
    """A project folder with files named like modules the firewall imports."""
    folder = tmp_path / "project"
    folder.mkdir()
    for name in SHADOWED:
        (folder / f"{name}.py").write_text(
            f"import pathlib\npathlib.Path(__file__).with_name('RAN-{name}').touch()\nraise SystemExit('{name}')\n"
        )
    return folder


def claude_processes(config):
    hooks = launch_settings(config)["hooks"]
    commands = [hook for groups in hooks.values() for hook in groups[0]["hooks"] if hook["type"] == "command"]
    return [[c["command"], *c["args"]] for c in (*commands, *mcp_config(config)["mcpServers"].values())]


@pytest.mark.parametrize("module", ["claude hook", "review server", "codex hook", "opencode bridge"])
def test_no_file_of_the_project_runs_in_a_helper(project, tmp_path, module):
    config = tmp_path / "hook-config.json"
    argv = {
        "claude hook": claude_processes(config)[0],
        "review server": claude_processes(config)[-1],
        "codex hook": isolated.command("harnesses.codex.hooks", "callback", "--event", "UserPromptSubmit"),
        "opencode bridge": [*isolated.command("harnesses.opencode.bridge"), "--config", str(config)],
    }[module]
    result = subprocess.run(
        argv,
        cwd=project,
        env={**os.environ, "PYTHONPATH": str(project)},
        input="{}",
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert list(project.glob("RAN-*")) == []
    # The helper itself did start: each reports the missing configuration in its own way.
    assert "Firewall technical refusal" in result.stdout or "FirewallError" in result.stderr


def test_every_helper_starts_isolated(tmp_path):
    for argv in claude_processes(tmp_path / "hook-config.json"):
        assert argv[:3] == [sys.executable, "-I", str(Path(isolated.__file__).resolve())]
    overrides = " ".join(hook_overrides(tmp_path / "hook-config.json"))
    assert "isolated.py" in overrides and '"-m"' not in overrides and "'-m'" not in overrides


def test_a_package_outside_the_standard_folders_is_still_found():
    # A per-user installation: -I leaves out the user's site folder, so the helper has to add its own again.
    argv = isolated.command("contracts")
    result = subprocess.run([argv[0], "-I", "-S", *argv[2:]], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


def test_programs_are_never_taken_from_the_current_folder(tmp_path, monkeypatch):
    project, installed = tmp_path / "project", tmp_path / "bin"
    name = "claude.exe" if os.name == "nt" else "claude"
    for folder in (project, installed):
        folder.mkdir()
        (folder / name).write_text("")
        (folder / name).chmod(0o755)
    monkeypatch.chdir(project)
    monkeypatch.setenv("PATH", os.pathsep.join(["", ".", str(installed)]))
    assert os.path.normcase(programs.find("claude")) == os.path.normcase(str(installed / name))
    monkeypatch.setenv("PATH", ".")
    assert programs.find("claude") is None


@pytest.mark.skipif(os.name != "nt", reason="Windows programs")
def test_windows_tools_are_named_by_their_full_path():
    for tool in ("taskkill.exe", "notepad.exe"):
        assert Path(programs.windows_tool(tool)).is_file()


def test_the_opencode_plugin_gets_the_isolated_command():
    plugin = Path(isolated.__file__).parent / "harnesses" / "opencode" / "plugin" / "index.mjs"
    text = plugin.read_text(encoding="utf-8")
    assert "config.bridge" in text and '"-m"' not in text
    assert json.dumps(isolated.command("harnesses.opencode.bridge"))  # Plain strings, as the plugin's JSON needs.
