"""The "no model" choice: rules decide what they can, and the user decides everything else."""

from ..contracts import NO_MODEL_NOTE, Review


class RulesOnly:
    """Takes the place of a reviewer. It contacts nothing, so nothing about a session is read or counted for it."""

    rules_only = True
    deployment = {
        "provider": "none",
        "mode": "rules_only",
        "configured": True,
        "auto_approval_eligible": False,
        "status_reason": "No model is used: your rules decide, and you decide about everything else.",
    }

    async def context_counter(self):
        return None

    async def review(self, messages=None):
        return self.leave_to_user()

    @staticmethod
    def leave_to_user():
        return Review(
            None, "None of your rules covers this.", auto_approval_eligible=False, approval_note=NO_MODEL_NOTE
        )
