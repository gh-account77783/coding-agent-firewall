"""Native forms explain the actual review gate without inventing confidence."""

import pytest

from coding_agent_firewall_proxy.contracts import Review
from coding_agent_firewall_proxy.reviewing import approval_feedback


@pytest.mark.parametrize(
    "review,score,cause",
    [
        (Review("PASS", "Authorized", 0.95), "0.950000", "strictly greater"),
        (Review("BLOCK", "Prohibited", 0.02), "0.020000", "recommends BLOCK"),
        (Review("PASS", "Advisory", auto_approval_eligible=False), "unavailable", "probabilities"),
        (Review(None, "Offline"), "unavailable", "unavailable"),
        (
            Review(
                "PASS",
                "Authorized",
                0.99,
                auto_approval_eligible=False,
                approval_note="Operator settings require confirmation after review.",
            ),
            "0.990000",
            "Your settings require confirmation",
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
