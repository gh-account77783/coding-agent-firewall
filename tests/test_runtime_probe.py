"""No model needed: diagnostics must stop safely under resource pressure."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from tools.probe_supervisor_runtime import ProbeResourceLimit, bounded_post


def test_low_memory_does_not_start_a_request():
    async def run():
        client = SimpleNamespace(post=AsyncMock())
        with patch("tools.probe_supervisor_runtime.memory", return_value={"available_mib": 100}):
            with pytest.raises(ProbeResourceLimit):
                await bounded_post(client, "http://local", {}, 10)
        client.post.assert_not_awaited()

    asyncio.run(run())


def test_memory_pressure_cancels_only_our_inflight_request():
    async def run():
        canceled = []

        async def post(*args, **kwargs):
            try:
                await asyncio.Event().wait()
            finally:
                canceled.append(True)

        client = SimpleNamespace(post=post)
        readings = [{"available_mib": 1024}, {"available_mib": 100}]
        with patch("tools.probe_supervisor_runtime.memory", side_effect=readings):
            with pytest.raises(ProbeResourceLimit):
                await bounded_post(client, "http://local", {}, 10)
        assert canceled == [True]

    asyncio.run(run())


def test_deadline_cancels_diagnostic_request():
    async def run():
        canceled = []

        async def post(*args, **kwargs):
            try:
                await asyncio.Event().wait()
            finally:
                canceled.append(True)

        with patch("tools.probe_supervisor_runtime.memory", return_value=None):
            with pytest.raises(asyncio.TimeoutError):
                await bounded_post(SimpleNamespace(post=post), "http://local", {}, 0.01)
        assert canceled == [True]

    asyncio.run(run())


def test_successful_probe_records_available_memory():
    async def run():
        result = httpx.Response(200, json={"done": True}, request=httpx.Request("POST", "http://local"))
        client = SimpleNamespace(post=AsyncMock(return_value=result))
        with patch("tools.probe_supervisor_runtime.memory", return_value={"available_mib": 1024}):
            data, timing = await bounded_post(client, "http://local", {}, 10)
        assert data == {"done": True}
        assert timing["minimum_available_ram_mib"] == 1024

    asyncio.run(run())
