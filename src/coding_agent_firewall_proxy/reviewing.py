"""Transport-independent preparation, scoring and audit of proposed actions."""

import asyncio
from dataclasses import replace

from .contracts import ASK_MODE_NOTE, NO_MODEL_NOTE, RULE_CONFIRMATION_NOTE, FirewallError, Review


# The user is asked in any case, so an opinion about the rest of a command is not worth a long wait.
OPINION_SECONDS = 30


def rule_confirmation(checked: Review | None = None) -> Review:
    """A matching "confirm" (always ask me) rule: the human decides. ``checked`` is what the model said about a command
    that does more than the part the rule is about; it is shown, and it never releases anything."""
    if checked is not None:
        return replace(
            checked, auto_approval_eligible=False, trusted_unscored=False, approval_note=RULE_CONFIRMATION_NOTE
        )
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
        cause = "Your rules say to always ask you about this."
    elif review.approval_note == NO_MODEL_NOTE:
        cause = "Your rules leave this to you."
    elif review.recommendation is None:
        cause = "The model could not check this."
    elif review.recommendation == "BLOCK":
        cause = "The model says no."
    elif review.approval_note and ASK_MODE_NOTE in review.approval_note:
        cause = "You chose to approve every action yourself."
    elif review.auto_approval_eligible is not True or score is None:
        cause = "The model gave no usable score."
    else:
        cause = f"It runs on its own only above {review.threshold:g}."
    label = "Experimental calibrated PASS score" if review.calibration_id else "Raw normalized PASS score"
    score_text = (
        f"{label}: {score:.6f} (gate > {review.threshold:.2f})" if score is not None else "PASS score: unavailable"
    )
    recommendation = (
        "NOT REVIEWED (your rule)"
        if review.approval_note == RULE_CONFIRMATION_NOTE and review.recommendation is None
        else "NOT REVIEWED (no model)"
        if review.approval_note == NO_MODEL_NOTE
        else (review.recommendation or "UNAVAILABLE")
    )
    summary = f"Supervisor recommendation: {recommendation}\n" + score_text + "\nConfirmation required: " + cause
    return {"review_summary": summary, "confirmation_cause": cause}


class ReviewService:
    def __init__(self, supervisor, store, policy_loader):
        self.supervisor, self.store, self.policy_loader = supervisor, store, policy_loader

    async def judge(self, session, outcome, batch_id, policy, history, reviewed, *, timeout):
        """The review step every harness shares, after rules and before any approval form.

        CONFIRM asks the human without a model, unless ``reviewed`` is given: then the command does more than the rule
        is about, and the human also reads what the model says about it. REVIEW sends tools outside the known effect
        contracts to the human, and otherwise runs the reviewer within the deadline; a
        timeout or a connection failure also asks the human. ALLOW returns None.
        """
        if outcome == "CONFIRM":
            checked = None
            if reviewed is not None:
                try:
                    opinion = self.opinion(session, policy, history, reviewed)
                    checked = await asyncio.wait_for(opinion, min(timeout, OPINION_SECONDS))
                except (asyncio.TimeoutError, OSError):
                    checked = Review(None, "The model did not answer in time.")
            review = rule_confirmation(checked)
            self.record_review(session, batch_id, review, source="rules_confirm")
            return review
        if outcome != "REVIEW":
            return None
        if getattr(self.supervisor, "rules_only", False):
            review = self.supervisor.leave_to_user()
            self.record_review(session, batch_id, review, source="rules_only")
            return review
        if reviewed is None:  # Never let a missing review input read as a rules release.
            raise FirewallError("Review input missing; no action released.")
        if reviewed["actions"][0]["effect_contract"]["capability"] == "unknown":
            review = Review(None, "The firewall does not know what this tool can do, so you decide.")
            self.record_review(session, batch_id, review, source="effect_gate")
            return review

        async def run():
            messages = await self.context_messages(session, policy, history, reviewed)
            return await self.review_actions(session, policy, history, reviewed, messages)

        try:
            review, _ = await asyncio.wait_for(run(), timeout)
        except (asyncio.TimeoutError, OSError) as exc:
            review = Review(None, f"Reviewer unavailable ({type(exc).__name__}); no automatic approval.")
            self.record_review(session, batch_id, review, source="supervisor")
        return review

    async def opinion(self, session, policy, history, reviewed):
        return await self.supervisor.review(await self.context_messages(session, policy, history, reviewed))

    async def context_messages(self, session, policy, history, batch):
        from .supervisor import messages_for  # It loads the HTTP client, which deciding by rules never needs.

        prepare = getattr(self.supervisor, "context_counter", None)
        counter = await prepare() if prepare is not None else None
        return messages_for(session, policy, history, batch, counter=counter)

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
                else await self.context_messages(session, policy, history, {**batch, "actions": [action]})
            )
            review = await self.supervisor.review(messages)
            self.record_review(session, batch["id"], review, source="supervisor", call_id=action["call_id"])
            if not review.auto_pass:
                return review, action["call_id"]
        return review, None
