"""Native hooks own Codex; archived subscription interception is unreachable."""

import asyncio
import importlib.util
from unittest.mock import patch

import httpx
import pytest

from coding_agent_firewall_proxy import middleware
from coding_agent_firewall_proxy.contracts import Action, FirewallError
from coding_agent_firewall_proxy.harnesses.codex import launcher, hook_launcher
from coding_agent_firewall_proxy.tool_effects import contract_for


def test_default_codex_launch_uses_hooks_without_starting_gateway(tmp_path):
    exe = tmp_path / "codex.exe"
    exe.touch()
    with (
        patch.object(
            launcher,
            "native_info",
            return_value={"version": "codex-cli 0.166.0", "login": "chatgpt", "no_daemon": True, "hooks": True},
        ),
        patch.object(hook_launcher, "launch_hooks", return_value=3) as run,
    ):
        assert launcher.main(["--codex-path", str(exe), "--", "exec", "fixture prompt"]) == 3
        assert run.call_args.args[1].integration == "hooks"
        assert run.call_args.args[2] == ["exec", "fixture prompt"]


def test_retired_integration_cannot_be_selected(capsys):
    with pytest.raises(SystemExit) as result:
        launcher.main(["--integration", "gateway"])
    assert result.value.code == 2
    assert "gateway" in capsys.readouterr().err


def test_old_journal_is_preserved_when_default_hooks_refuses_resume(tmp_path):
    from types import SimpleNamespace

    directory = tmp_path / "state" / "old-session"
    directory.mkdir(parents=True)
    manifest = {
        "workspace": str(tmp_path.resolve()),
        "native_session": "native-old",
        "session": "old-session",
        "provider": "coding_agent_firewall",
    }
    launcher.save_manifest(directory, manifest)
    before = (directory / "launch.json").read_bytes()
    args = SimpleNamespace(state_dir=str(directory.parent), firewall_session="old-session")
    with pytest.raises(FirewallError, match="retired gateway"):
        hook_launcher.launch_hooks(["unused"], args, ["-C", str(tmp_path), "resume", "native-old"], {})
    assert (directory / "launch.json").read_bytes() == before
    assert not (directory / "hook-config.json").exists()


def test_retired_modules_are_not_importable_from_installed_package():
    for name in ("transport", "server", "effects"):
        assert importlib.util.find_spec("coding_agent_firewall_proxy.harnesses.codex." + name) is None
    assert contract_for(Action("call", "exec", "custom", "source", {}), {})["capability"] == "unknown"


def test_retired_routes_are_absent_from_provider_proxy():
    async def run():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=middleware.app), base_url="http://local"
        ) as client:
            assert (await client.post("/backend-api/codex/responses", json={})).status_code == 404
            assert (await client.get("/backend-api/codex/models")).status_code == 404
            assert (await client.get("/firewall/status")).status_code == 404

    asyncio.run(run())


def test_old_gateway_environment_does_not_start_an_unguarded_proxy(monkeypatch):
    monkeypatch.setenv("FIREWALL_CODEX_SUBSCRIPTION", "1")

    async def run():
        with patch.object(middleware.httpx, "AsyncClient") as client:
            with pytest.raises(RuntimeError, match="retired"):
                async with middleware.lifespan(middleware.app):
                    pytest.fail("Retired gateway must not start")
            client.assert_not_called()

    asyncio.run(run())
