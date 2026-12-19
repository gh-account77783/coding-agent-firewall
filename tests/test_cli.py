from unittest.mock import patch

import pytest

from coding_agent_firewall_proxy.cli import main


@pytest.mark.parametrize("argv", [[], ["--help"], ["help"]])
def test_bare_command_prints_help_and_starts_nothing(argv, capsys):
    with pytest.raises(SystemExit) as result:
        main(argv)
    assert result.value.code == 0
    out = capsys.readouterr().out
    for command in ("setup", "claude", "codex", "opencode", "reviewer"):
        assert command in out


@pytest.mark.parametrize("argv", [["--version"], ["-V"], ["version"]])
def test_version_prints_the_installed_version_and_starts_nothing(argv, capsys):
    from coding_agent_firewall_proxy import __version__

    with pytest.raises(SystemExit) as result:
        main(argv)
    assert result.value.code == 0 and capsys.readouterr().out == f"coding-agent-firewall {__version__}\n"


def test_unknown_command_fails_with_usage(capsys):
    with pytest.raises(SystemExit) as result:
        main(["--port", "8080"])
    assert result.value.code == 2
    assert "unknown command" in capsys.readouterr().err


@pytest.mark.parametrize(
    "command,target",
    [
        ("claude", "coding_agent_firewall_proxy.harnesses.claude_code.launcher.main"),
        ("codex", "coding_agent_firewall_proxy.harnesses.codex.launcher.main"),
        ("opencode", "coding_agent_firewall_proxy.harnesses.opencode.launcher.main"),
    ],
)
def test_native_launchers_are_dispatched_before_any_dotenv_loading(command, target):
    with (
        patch(target, return_value=0) as launch,
        patch("coding_agent_firewall_proxy.config.load_project_env") as dotenv,
    ):
        with pytest.raises(SystemExit):
            main([command, "--x"])
    launch.assert_called_once_with(["--x"])
    dotenv.assert_not_called()


def test_the_command_alone_in_a_terminal_starts_what_the_user_picks(monkeypatch):
    from coding_agent_firewall_proxy import onboarding

    monkeypatch.setattr(onboarding, "interactive", lambda: True)
    monkeypatch.setattr(onboarding, "home", lambda: "claude")
    monkeypatch.setattr(onboarding, "ready_to_launch", lambda: True)
    with patch("coding_agent_firewall_proxy.harnesses.claude_code.launcher.main", return_value=0) as launch:
        with pytest.raises(SystemExit) as result:
            main([])
    assert result.value.code == 0
    launch.assert_called_once_with([])


def test_an_agent_does_not_start_when_the_first_setup_is_cancelled(monkeypatch):
    from coding_agent_firewall_proxy import onboarding

    monkeypatch.setattr(onboarding, "ready_to_launch", lambda: False)
    with patch("coding_agent_firewall_proxy.harnesses.codex.launcher.main") as launch:
        with pytest.raises(SystemExit) as result:
            main(["codex", "--", "--model", "x"])
    assert result.value.code == 1
    launch.assert_not_called()


@pytest.mark.parametrize(
    "arguments",
    [["hooks", "status"], ["resume", "id"], ["--check"], ["--help"], ["--firewall", "off"], ["--supervisor-model=m"]],
)
def test_commands_that_do_not_need_the_saved_settings_never_run_setup(monkeypatch, arguments):
    from coding_agent_firewall_proxy import onboarding

    monkeypatch.setattr(onboarding, "ready_to_launch", lambda: pytest.fail("Setup is not needed"))
    with patch("coding_agent_firewall_proxy.harnesses.claude_code.launcher.main", return_value=0) as launch:
        with pytest.raises(SystemExit):
            main(["claude", *arguments])
    launch.assert_called_once_with(arguments)
