"""doctor: a checklist with a fix for each problem, without running a model."""

import pytest

from coding_agent_firewall_proxy import doctor, settings
from coding_agent_firewall_proxy.contracts import FirewallError, Review
from setup_helpers import isolate, local_setup


class Reviewer:
    deployment = {"status_reason": "Fixture reason."}
    ready, reviews = True, 0

    async def context_counter(self):
        return object() if self.ready else None

    async def review(self, messages):
        self.reviews += 1
        return Review("PASS", "ok", 0.99)


@pytest.fixture
def reviewer(monkeypatch, tmp_path):
    isolate(monkeypatch, tmp_path)
    reviewer = Reviewer()
    monkeypatch.setattr(doctor, "create_reviewer", lambda *a, **kw: reviewer)

    def missing(path):
        raise FirewallError("not installed")

    for name in ("check_codex", "check_opencode"):
        monkeypatch.setattr(doctor, name, missing)
    monkeypatch.setattr(doctor, "check_claude", lambda path: doctor.line(True, "Claude Code 2.1.346"))
    return reviewer


def test_a_working_setup_is_ready_and_no_model_ran(reviewer, monkeypatch, capsys):
    local_setup(monkeypatch)
    assert doctor.main([]) == 0 and reviewer.reviews == 0
    out = capsys.readouterr().out
    assert "Claude Code 2.1.346" in out and "Codex was not found" in out
    assert "llama3.2:1b (this computer)" in out and "about every action the model checks" in out
    assert "Everything is ready." in out and "supervisor_" not in out


def test_live_runs_one_test_review(reviewer, monkeypatch, capsys):
    local_setup(monkeypatch)
    assert doctor.main(["--live"]) == 0 and reviewer.reviews == 1
    assert "Test review answered with a score" in capsys.readouterr().out


def test_each_problem_comes_with_a_fix(reviewer, monkeypatch, capsys):
    saved = local_setup(monkeypatch)
    reviewer.ready = False
    with open(saved["rules"], "w") as rules:
        rules.write("{}")
    monkeypatch.setattr(doctor, "check_claude", lambda path: doctor.line(False, "Claude Code is old", "claude update"))
    assert doctor.main([]) == 1
    out = capsys.readouterr().out
    assert out.count("Fix: ") == 3 and "ollama pull llama3.2:1b" in out and "Fixture reason." in out


def test_before_setup_it_says_so_and_with_unreadable_settings_too(reviewer, capsys):
    assert doctor.main([]) == 1
    out = capsys.readouterr().out
    assert "Setup has not been run yet" in out and "ready" not in out
    settings.atomic_write(settings.config_directory() / "settings.json", '{"unexpected": "private-value"}')
    assert doctor.main([]) == 1
    out = capsys.readouterr().out
    assert "then run setup" in out and "private-value" not in out


def test_a_model_without_scores_is_described_by_what_will_happen(reviewer, monkeypatch, capsys):
    saved = local_setup(monkeypatch)
    settings.save_settings({**saved, "supervisor_approval_mode": "auto"})

    async def unscored(messages):
        return Review("PASS", "ok", None)

    monkeypatch.setattr(reviewer, "review", unscored)
    assert doctor.main(["--live"]) == 0
    out = capsys.readouterr().out
    assert "without a score, so you are asked about every action" in out
    assert "Asks you about every action the model checks" in out and "0.92" not in out
    assert doctor.main([]) == 0
    assert "says no, gives no score, or its score is 0.92 or lower" in capsys.readouterr().out
