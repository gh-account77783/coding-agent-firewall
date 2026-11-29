"""Focused native launch argument, OFF and resume checks."""

import pytest
from unittest.mock import patch
from types import SimpleNamespace
from coding_agent_firewall_proxy.contracts import FirewallError
from coding_agent_firewall_proxy.harnesses.codex import launcher


@pytest.mark.parametrize(
    "args",
    [
        ["--remote", "ws://example"],
        ["--search"],
        ["agents"],
        ["-c", 'model_provider="other"'],
        ['--config=model_providers.other.base_url="https://example"'],
    ],
)
def test_launcher_rejects_conflicting_route(args):
    with pytest.raises(FirewallError):
        launcher.validate_args(args)


def test_native_args_and_no_workspace_dotenv(monkeypatch):
    launcher.validate_args(["exec", "-m", "chosen-model", "-C", "space path", "review"])
    with (
        patch("coding_agent_firewall_proxy.config.load_project_env") as load,
        patch.object(launcher, "main", return_value=0) as run,
    ):
        from coding_agent_firewall_proxy.cli import main

        with pytest.raises(SystemExit) as result:
            main(["codex", "--firewall", "off", "--", "--version"])
        assert result.value.code == 0
        load.assert_not_called()
        run.assert_called_once_with(["--firewall", "off", "--", "--version"])


def test_off_passes_original_arguments_without_preflight(tmp_path, monkeypatch):
    from coding_agent_firewall_proxy.harnesses.codex import hook_launcher

    exe = tmp_path / "codex.exe"
    exe.touch()
    monkeypatch.setenv("FIREWALL_TEST_ORIGINAL", "kept")
    with (
        patch.object(launcher.subprocess, "call", return_value=7) as call,
        patch.object(launcher, "native_info") as info,
        patch.object(hook_launcher, "launch_hooks") as guarded,
    ):
        result = launcher.main(["--codex-path", str(exe), "--firewall", "off", "--", "-m", "my-model", "hello world"])
        assert result == 7
        assert call.call_args.args[0] == [str(exe), "-m", "my-model", "hello world"]
        assert call.call_args.kwargs["env"]["FIREWALL_TEST_ORIGINAL"] == "kept"
        info.assert_not_called()
        guarded.assert_not_called()


def test_resume_preserves_mapping_and_checks_workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    directory = tmp_path / "state" / "existing"
    directory.mkdir(parents=True)
    original = {"workspace": str(tmp_path.resolve()), "native_session": "native-original", "session": "existing"}
    launcher.save_manifest(directory, original)
    _, _, manifest = launcher.session_directory(tmp_path / "state", "existing", ["resume", "native-original"])
    assert manifest == original
    for args in (
        ["resume", "--last"],
        ["hello"],
        ["resume", "native-other"],
        ["-C", "other", "resume", "native-original"],
    ):
        with pytest.raises(FirewallError):
            launcher.session_directory(tmp_path / "state", "existing", args)


def test_official_npm_shim_uses_node_argument_array(tmp_path, monkeypatch):
    shim = tmp_path / "codex.ps1"
    shim.touch()
    script = tmp_path / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
    script.parent.mkdir(parents=True)
    script.touch()
    monkeypatch.setattr(launcher.shutil, "which", lambda _: "node-executable")
    assert launcher.command_for(str(shim)) == ["node-executable", str(script)]


def test_resume_keeps_operator_policy_when_flags_omitted(tmp_path):
    args = SimpleNamespace(rules=None, policy=None, supervisor_url=None, supervisor_model=None)
    saved = {
        "settings": {"FIREWALL_RULES": str(tmp_path / "deny.json"), "FIREWALL_POLICY": str(tmp_path / "strict.md")}
    }
    settings = launcher.settings_for(args, saved, {"FIREWALL_RULES": str(tmp_path / "permissive.json")})
    assert settings["FIREWALL_RULES"] == str(tmp_path / "deny.json")
    assert settings["FIREWALL_POLICY"] == str(tmp_path / "strict.md")
    args.rules = str(tmp_path / "changed.json")
    assert launcher.settings_for(args, saved, {})["FIREWALL_RULES"] == str(tmp_path / "changed.json")
