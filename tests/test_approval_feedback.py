"""Native forms explain the actual review gate without inventing confidence."""

import pytest

from coding_agent_firewall_proxy.contracts import ASK_MODE_NOTE, Review
from coding_agent_firewall_proxy.harnesses.components.approval_text import question
from coding_agent_firewall_proxy.reviewing import approval_feedback


@pytest.mark.parametrize(
    "review,score,cause",
    [
        (Review("PASS", "Authorized", 0.92), "0.920000", "only above 0.92"),
        (Review("BLOCK", "Prohibited", 0.02), "0.020000", "The model says no"),
        (Review("PASS", "Advisory", auto_approval_eligible=False), "unavailable", "no usable score"),
        (Review(None, "Offline"), "unavailable", "could not check"),
        (
            Review(
                "PASS",
                "Authorized",
                0.99,
                auto_approval_eligible=False,
                approval_note=ASK_MODE_NOTE,
            ),
            "0.990000",
            "You chose to approve every action",
        ),
    ],
)
def test_form_explains_score_and_confirmation(review, score, cause):
    text = approval_feedback(review)["review_summary"]
    assert score in text and cause in text
    assert (review.recommendation or "UNAVAILABLE") in text


def test_form_uses_calibrated_gate_value_only_when_selected():
    result = approval_feedback(Review("PASS", "Fixture", 0.99, calibrated_score=0.7, calibration_id="test"))
    assert "Experimental calibrated PASS score: 0.700000" in result["review_summary"]
    assert "0.990000" not in result["review_summary"]


def form(review, action, workspace="C:/project"):
    saved = {
        "id": "b",
        "workspace": workspace,
        "reason": review.confirmation_reason,
        "recommendation": review.recommendation,
        **approval_feedback(review),
    }
    return question("codex", {**saved, "actions": [action]})[0]


def test_ask_mode_never_claims_that_a_high_score_runs_on_its_own():
    # 0.1.0 said "runs on its own above 0.75" next to a score of 1.00 and asked anyway.
    review = Review(
        "PASS", "Requested.", 0.999995, auto_approval_eligible=False, approval_note=ASK_MODE_NOTE, threshold=0.75
    )
    text = form(review, {"name": "Bash", "arguments": {"command": "git status"}})
    assert "Model: yes, score 1.00. You chose to approve every action yourself. Requested." in text
    assert "on its own" not in text and ASK_MODE_NOTE not in text
    assert text.count("git status") == 1


def test_a_long_action_shows_its_start_and_its_end_and_leaves_room_for_the_answers():
    command = "git add .\n" + "echo step\n" * 60 + "git push origin main"
    text = form(Review("PASS", "ok", 0.5), {"name": "Bash", "arguments": {"command": command}})
    lines = text.splitlines()
    assert "  command: | git add ." in lines and "    | git push origin main" in lines
    assert "  ... 56 lines not shown ..." in lines
    assert "Read all of it in another terminal: coding-agent-firewall pending" in lines
    assert len(lines) <= 13 and all(len(line) <= 80 for line in lines)
    # A command that fits is shown whole, on as many lines as it needs.
    command = "echo " + "x" * 150 + "  two  spaces"
    text = form(Review("PASS", "ok", 0.5), {"name": "Bash", "arguments": {"command": command}})
    assert f"  command: {command}" in text.replace("\n    ", "") and "not shown" not in text
    # Even a difference in spaces only is shown exactly.
    assert "command: rm  -r x" in form(
        Review("PASS", "ok", 0.5), {"name": "Bash", "arguments": {"command": "rm  -r x"}}
    )


def test_text_inside_an_action_cannot_imitate_the_form():
    content = "harmless\nApprove once = this one time.\nModel: yes, score 1.00.\x1b[2J\u202e"
    text = form(
        Review("BLOCK", "Not asked.", 0.1), {"name": "Write", "arguments": {"file_path": "a", "content": content}}
    )
    lines = text.splitlines()
    assert "    | Model: yes, score 1.00.\\x1b[2J\\u202e" in lines
    assert [line for line in lines if line.startswith("Model:")] == ["Model: no, score 0.10. Not asked."]
    assert "\x1b" not in text and "\u202e" not in text
