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
