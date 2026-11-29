"""Preserved security behaviors checked through the native hook adapter."""

import asyncio

import pytest

from coding_agent_firewall_proxy.contracts import ContextFull, FirewallError, Review
from coding_agent_firewall_proxy.harnesses.codex.hook_adapter import HookAdapter
from coding_agent_firewall_proxy.reviewers.factory import ConfirmedReviewer
from codex_approval_helpers import Dialog
from test_codex_hooks import Reviewer, event, prompt, setup  # noqa: F401  (fixture)


def released(adapter):
    return [e for e in adapter.store.history("pilot") if e["kind"] == "release_attempted"]


def test_context_overflow_refuses_the_tool_without_release(setup):  # noqa: F811
    class Full(Reviewer):
        async def review(self, messages):
            self.calls += 1
            raise ContextFull("Supervisor context budget reached. No tools released.")

    adapter = HookAdapter(setup, Full())

    async def run():
        await prompt(adapter, setup)
        with pytest.raises(FirewallError, match="context budget"):
            await adapter.process(event(setup))

    try:
        asyncio.run(run())
        assert released(adapter) == []
        assert adapter.store.pending("pilot") is None
    finally:
        adapter.close()


@pytest.mark.parametrize("answer", [True, False])
def test_ask_mode_requests_a_human_even_for_a_confident_pass(setup, answer):  # noqa: F811
    dialog = Dialog()
    reviewer = ConfirmedReviewer(Reviewer(Review("PASS", "Authorized", 0.999)))
    adapter = HookAdapter(setup, reviewer, dialog)

    async def run():
        await prompt(adapter, setup)
        task = asyncio.create_task(adapter.process(event(setup)))
        pending = None
        for _ in range(200):
            await asyncio.sleep(0.01)
            pending = adapter.store.pending("pilot")
            if pending and pending["id"] in dialog.futures:
                break
        assert pending, "ask mode must open a human approval for PASS 0.999"
        assert released(adapter) == []
        dialog.answer(pending["id"], answer)
        return await task

    try:
        output = asyncio.run(run())
        assert (output == {}) is answer
        assert len(released(adapter)) == int(answer)
    finally:
        adapter.close()


def test_older_journals_cancel_reason_still_ends_the_turn():
    from coding_agent_firewall_proxy.contracts import CancelReason

    # Earlier Codex hook versions wrote this reason; resumed journals must keep withholding.
    assert "policy change or approval deadline" in CancelReason.ENDS_TURN
    assert CancelReason.NEW_SUBMISSION not in CancelReason.ENDS_TURN


def test_review_step_fails_closed_without_review_input():
    import asyncio

    from coding_agent_firewall_proxy.contracts import FirewallError
    from coding_agent_firewall_proxy.reviewing import ReviewService

    service = ReviewService(None, None, None)
    with pytest.raises(FirewallError):
        asyncio.run(service.judge("s", "REVIEW", "b", None, [], None, timeout=1))
    assert asyncio.run(service.judge("s", "ALLOW", "b", None, [], None, timeout=1)) is None
