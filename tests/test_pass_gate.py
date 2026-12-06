"""The operator-selected automatic-approval gate (default 0.92)."""

import asyncio
import math

import pytest

from coding_agent_firewall_proxy import onboarding, settings
from coding_agent_firewall_proxy.contracts import PASS_THRESHOLD, FirewallError, Review, pass_gate
from coding_agent_firewall_proxy.harnesses.codex.hook_adapter import HookAdapter
from coding_agent_firewall_proxy.harnesses.components.approval_text import verdict_line
from coding_agent_firewall_proxy.reviewers import factory
from coding_agent_firewall_proxy.reviewers.advisory import CompatibilityError
from coding_agent_firewall_proxy.reviewing import approval_feedback
from codex_approval_helpers import Dialog
from test_codex_hooks import Reviewer, allowed, event, prompt, setup  # noqa: F401  (fixture)


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("CODING_AGENT_FIREWALL_CONFIG_DIR", str(tmp_path / "config"))
    for variable in settings.FIELDS.values():
        monkeypatch.delenv(variable, raising=False)


@pytest.mark.parametrize("value,gate", [(None, 0.92), ("", 0.92), ("0.5", 0.5), ("0.95", 0.95), (" 0.80 ", 0.8)])
def test_gate_parses_operator_values(value, gate):
    assert pass_gate(value) == pytest.approx(gate)


@pytest.mark.parametrize("value", ["1", "1.0", "0.49", "0", "-0.1", "abc", "nan", "inf", "0.9.1", True])
def test_gate_rejects_values_outside_its_range(value):
    with pytest.raises(FirewallError, match="gate"):
        pass_gate(value)


def test_default_gate_is_unchanged():
    assert PASS_THRESHOLD == 0.92 and Review("PASS", "r", 0.95).threshold == 0.92


@pytest.mark.parametrize(
    "review,expected",
    [
        (Review("PASS", "r", 0.90, threshold=0.85), True),
        (Review("PASS", "r", 0.90), False),  # default 0.92
        (Review("PASS", "r", 0.85, threshold=0.85), False),  # strictly greater
        (Review("BLOCK", "r", 0.99, threshold=0.5), False),
        (Review("PASS", "r", 0.90, threshold=0.85, auto_approval_eligible=False), False),
        (Review("PASS", "r", None, threshold=0.5), False),
        (Review("PASS", "r", 0.90, threshold=1.5), False),  # an invalid gate never approves
        (Review("PASS", "r", 0.90, threshold=math.nan), False),
        (Review("PASS", "r", 0.90, threshold=0.2), False),
    ],
)
def test_auto_pass_uses_the_reviews_gate(review, expected):
    assert review.auto_pass is expected


def test_journal_record_carries_the_gate_in_force():
    assert Review("PASS", "r", 0.9, threshold=0.8).record()["threshold"] == 0.8


class Fixed:
    deployment = {"mode": "fixture", "auto_approval_eligible": True}

    def __init__(self, review):
        self.result = review

    async def review(self, messages):
        return self.result


def reviewer_for(monkeypatch, config, review=Review("PASS", "Requested", 0.90)):
    monkeypatch.setattr(factory, "_create_reviewer", lambda *a, **kw: Fixed(review))
    return factory.create_reviewer(None, config, env={})


def test_operator_gate_reaches_every_review(monkeypatch):
    reviewer = reviewer_for(monkeypatch, {"supervisor_pass_gate": "0.85"})
    result = asyncio.run(reviewer.review([]))
    assert result.threshold == 0.85 and result.auto_pass
    assert reviewer.deployment["pass_gate"] == 0.85
    default = asyncio.run(reviewer_for(monkeypatch, {}).review([]))
    assert default.threshold == 0.92 and not default.auto_pass


def test_ask_mode_still_asks_at_any_gate(monkeypatch):
    reviewer = reviewer_for(monkeypatch, {"supervisor_pass_gate": "0.5", "supervisor_approval_mode": "ask"})
    assert not asyncio.run(reviewer.review([])).auto_pass


def test_invalid_gate_or_gate_with_calibration_is_refused(monkeypatch):
    with pytest.raises(CompatibilityError, match="gate"):
        reviewer_for(monkeypatch, {"supervisor_pass_gate": "2"})
    with pytest.raises(CompatibilityError, match="calibration"):
        reviewer_for(monkeypatch, {"supervisor_pass_gate": "0.8", "supervisor_calibration": "profile.json"})


def test_saved_gate_is_validated_and_kept_on_provider_change():
    settings.save_settings({"version": 1, "supervisor_pass_gate": "0.8"})
    assert settings.load_settings()["supervisor_pass_gate"] == "0.8"
    with pytest.raises(FirewallError, match="gate"):
        settings.save_settings({"version": 1, "supervisor_pass_gate": "1.2"})
    assert "supervisor_pass_gate" in settings.KEPT_ON_PROVIDER_CHANGE


def choices(monkeypatch, picks):
    shown = {}

    def select(label, options, default=None, names=None):
        shown[label] = (options, names or {}, default)
        return picks[label]

    monkeypatch.setattr(onboarding, "choose", select)
    return shown


def test_setup_asks_for_the_gate_only_in_auto_mode(monkeypatch, capsys):
    shown = choices(monkeypatch, {"Reviewed actions": "auto", "Automatic approval gate": "0.95"})
    draft = {}
    onboarding.approval_step(draft)
    assert draft["supervisor_approval_mode"] == "auto" and draft["supervisor_pass_gate"] == "0.95"
    options, names, default = shown["Automatic approval gate"]
    assert default == "0.92" and "Recommended" in names["0.92"]
    assert "0.5" in options
    assert "gate" in capsys.readouterr().out.lower()

    shown = choices(monkeypatch, {"Reviewed actions": "ask"})
    draft = {"supervisor_pass_gate": "0.8"}
    onboarding.approval_step(draft)
    assert "Automatic approval gate" not in shown and draft["supervisor_pass_gate"] == "0.8"


def test_setup_accepts_a_typed_gate(monkeypatch):
    choices(monkeypatch, {"Reviewed actions": "auto", "Automatic approval gate": "Enter another value"})
    monkeypatch.setattr(onboarding, "required", lambda label, default="": "0.88")
    draft = {}
    onboarding.approval_step(draft)
    assert draft["supervisor_pass_gate"] == "0.88"


def test_approval_text_shows_the_gate_in_force():
    review = Review("PASS", "Needs a human", 0.83, threshold=0.85)
    summary = approval_feedback(review)
    assert "gate > 0.85" in summary["review_summary"] and "0.85" in summary["confirmation_cause"]
    line = verdict_line({"review_summary": summary["review_summary"], "recommendation": "PASS"})
    assert "above 0.85" in line


@pytest.mark.parametrize("gate,runs_alone", [("0.85", True), ("", False)])
def test_native_hook_releases_at_the_operator_gate(setup, monkeypatch, gate, runs_alone):  # noqa: F811
    monkeypatch.setattr(factory, "_create_reviewer", lambda *a, **kw: Reviewer(Review("PASS", "Requested", 0.90)))
    dialog = Dialog()
    adapter = HookAdapter(setup, factory.create_reviewer(None, {"supervisor_pass_gate": gate}, env={}), dialog)

    async def run():
        await prompt(adapter, setup)
        task = asyncio.create_task(adapter.process(event(setup)))
        while not task.done() and adapter.store.pending("pilot") is None:
            await asyncio.sleep(0.01)
        if runs_alone:
            assert allowed(await task) and not dialog.requests
        else:  # at the default 0.92 the same PASS asks the human
            pending = adapter.store.pending("pilot")
            while pending["id"] not in dialog.futures:
                await asyncio.sleep(0.01)
            dialog.answer(pending["id"], False)
            assert not allowed(await task)

    try:
        asyncio.run(run())
        reviews = [e for e in adapter.store.history("pilot") if e["kind"] == "review"]
        assert reviews[-1]["data"]["threshold"] == (0.85 if gate else 0.92)
    finally:
        adapter.close()
