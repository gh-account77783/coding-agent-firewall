"""Transport-independent preparation, scoring and audit of proposed actions."""

from .contracts import FirewallError, PASS_THRESHOLD, Review
from .supervisor import messages_for


RULE_CONFIRMATION_NOTE = "Operator rules require confirmation for this tool."


def rule_confirmation() -> Review:
    """A matching "confirm" (always ask me) rule: the human decides; no model review."""
    return Review(
        None,
        "Your rules require you to approve this tool (Always ask me). It was not sent to model review.",
        auto_approval_eligible=False,
        approval_note=RULE_CONFIRMATION_NOTE,
    )


def approval_feedback(review):
    """Truthful native-form presentation using the actual gate inputs."""
    score = review.approval_score
    if review.approval_note == RULE_CONFIRMATION_NOTE:
        cause = "Your rules require you to approve this tool (Always ask me)."
    elif review.approval_note and "Operator settings require confirmation" in review.approval_note:
        cause = "Your settings require confirmation after every model review."
    elif review.recommendation == "BLOCK":
        cause = "The reviewer recommends BLOCK. You can deny or approve this exact action once."
    elif review.auto_approval_eligible is not True:
        cause = "Usable comparable PASS/BLOCK probabilities are unavailable; human confirmation is required."
    elif review.recommendation is None or score is None:
        cause = "A usable automatic decision/score is unavailable. Review the explanation below."
    else:
        cause = f"Automatic PASS requires a score strictly greater than {PASS_THRESHOLD:.2f}."
    label = "Experimental calibrated PASS score" if review.calibration_id else "Raw normalized PASS score"
    score_text = (
        f"{label}: {score:.6f} (gate > {PASS_THRESHOLD:.2f})" if score is not None else "PASS score: unavailable"
    )
    recommendation = (
        "NOT REVIEWED (your rule)"
        if review.approval_note == RULE_CONFIRMATION_NOTE
        else (review.recommendation or "UNAVAILABLE")
    )
    summary = f"Supervisor recommendation: {recommendation}\n" + score_text + "\nConfirmation required: " + cause
    return {"review_summary": summary, "confirmation_cause": cause}


class ReviewService:
    def __init__(self, supervisor, store, policy_loader):
        self.supervisor, self.store, self.policy_loader = supervisor, store, policy_loader

    async def context_messages(self, session, policy, history, batch, *, stage="current batch"):
        prepare = getattr(self.supervisor, "context_counter", None)
        counter = await prepare() if prepare is not None else None
        return messages_for(session, policy, history, batch, counter=counter, stage=stage)

    def record_review(self, session, batch_id, review, *, source, call_id=None):
        self.store.event(
            session,
            "review",
            {
                "batch": batch_id,
                **review.record(),
                "source": source,
                **({"call_id": call_id} if call_id is not None else {}),
                "deployment": self.supervisor.deployment,
            },
        )

    async def review_actions(self, session, policy, history, batch, prepared_messages):
        # Per-action judgments, never a vote or an invented batch probability.
        review = None
        for action in batch["actions"]:
            if self.policy_loader().version != policy.version:
                raise FirewallError("Policy changed during review. No tools released; retry with a fresh instruction.")
            messages = (
                prepared_messages
                if len(batch["actions"]) == 1
                else await self.context_messages(
                    session, policy, history, {**batch, "actions": [action]}, stage="current action"
                )
            )
            review = await self.supervisor.review(messages)
            self.record_review(session, batch["id"], review, source="supervisor", call_id=action["call_id"])
            if not review.auto_pass:
                return review, action["call_id"]
        return review, None
