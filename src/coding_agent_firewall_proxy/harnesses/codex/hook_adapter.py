"""Native hooks. Explicit denials work; native hook failures can fail open.

No subscription HTTP, credentials, transcript scraping or tool execution lives here.
Human decisions arrive through native MCP elicitation, not model-visible chat Y/N.
"""

from __future__ import annotations

import asyncio
from contextlib import ExitStack, asynccontextmanager
from pathlib import Path
import time
import uuid

from ..components.messages import SUBAGENT_DENIAL
from ...contracts import Action, FirewallError, LockBusy, Review, digest, dumps
from ...reviewing import ReviewService, approval_feedback, rule_confirmation
from ...rules import Policy
from ...state import Store
from ...supervisor import current_instruction
from ...tool_effects import review_batch

EVENTS = (
    "SessionStart",
    "UserPromptSubmit",
    "PreToolUse",
    "PermissionRequest",
    "PostToolUse",
    "Interrupt",
    "PostModelRequest",
)

# Codex lets a tool run when a PreToolUse hook times out. Every firewall wait
# therefore ends with an explicit decision BEFORE the native timeout: the
# review callback stops at CALLBACK_LIMIT, well inside HOOK_TIMEOUT.
HOOK_TIMEOUT = 86_400
CALLBACK_LIMIT = HOOK_TIMEOUT - 60
APPROVAL_LIMIT = HOOK_TIMEOUT - 600


def approval_seconds(config):
    """An unlimited (None) approval wait still ends before the native hook budget."""
    value = config.get("approval_timeout")
    return APPROVAL_LIMIT if value is None else value


def decision(event, allow, reason):
    if event == "PreToolUse":
        if allow:
            # Native 0.166 reports bare permissionDecision=allow as unsupported.
            # Successful no-output/no-decision continuation is the documented
            # pass path; do not rewrite the approved input to force an allow.
            return {}
        return {
            "hookSpecificOutput": {
                "hookEventName": event,
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }
    if event == "PermissionRequest":
        return {
            "hookSpecificOutput": {
                "hookEventName": event,
                "decision": {"behavior": "allow" if allow else "deny", "message": reason},
            }
        }
    if event == "UserPromptSubmit":
        return {"decision": "block", "reason": reason}
    return {"systemMessage": reason}


def action_for(data):
    name, arguments = data.get("tool_name"), data.get("tool_input")
    call_id = data.get("tool_use_id")
    if not isinstance(arguments, dict):
        raise FirewallError("Native hook tool_input must be an object.")
    # Codex reports apply_patch as {command: patch}; the shared native contract
    # already owns the custom patch action. Preserve the exact patch bytes.
    if name == "apply_patch":
        action = Action(call_id, name, "custom", arguments.get("command"), {"tool_input": arguments})
    else:
        action = Action(call_id, name, "function", arguments, {"tool_input": arguments})
    action.validate()
    return action


def policy_for(config):
    # bind() verifies every event's cwd equals the workspace, so relative tool
    # paths resolve against it.
    return Policy.load(
        Path(config["rules"]) if config.get("rules") else None,
        Path(config["policy"]) if config.get("policy") else None,
        workspace=config["workspace"],
        cwd=config["workspace"],
    )


class HookAdapter:
    def __init__(self, config, supervisor, confirm=None):
        self.config, self.supervisor = config, supervisor
        self.confirm = confirm
        self.store = Store(Path(config["directory"]) / "sessions.sqlite3", timeout=2)
        self.session = config["session"]
        if self.store.selected != self.session:
            self.store.close()
            raise FirewallError("Hook journal selection does not match the operator launch.")
        self.reviewer = ReviewService(supervisor, self.store, self.policy)

    def close(self):
        self.store.close()

    def policy(self):
        return policy_for(self.config)

    def bind(self, data):
        if (
            data.get("hook_event_name") not in EVENTS
            or not isinstance(data.get("session_id"), str)
            or not data["session_id"]
            or len(data["session_id"]) > 256
            or not isinstance(data.get("cwd"), str)
            or Path(data["cwd"]).resolve() != Path(self.config["workspace"]).resolve()
        ):
            raise FirewallError("Native hook event/session/workspace identity is invalid.")
        self.store.bind_harness(self.session, "codex-hooks", data["session_id"])
        if data["hook_event_name"] != "SessionStart":
            if not isinstance(data.get("turn_id"), str) or not data["turn_id"]:
                raise FirewallError("Native hook turn identity is missing.")

    def activity(self, phase, **metadata):
        self.store.event(self.session, "hook_activity", {"phase": phase, **metadata})

    def last_submission(self):
        users = [e for e in self.store.history(self.session) if e["kind"] == "user"]
        return users[-1] if users else None

    def cancel_pending(self, reason):
        pending = self.store.pending(self.session)
        if pending:
            user = self.last_submission()
            self.store.event(
                self.session,
                "canceled",
                {
                    "batch": pending["id"],
                    "reason": reason,
                    "submission": pending.get("submission", user["seq"] if user else None),
                },
            )
            self.store.set_pending(self.session, None)
        return pending

    def expire_pending(self):
        pending = self.store.pending(self.session)
        if pending and time.time() >= pending["deadline"]:
            self.cancel_pending("approval deadline")

    @asynccontextmanager
    async def tool_slot(self):
        from .launcher import run_lock

        # Queued tools wait behind a pending approval; the callback limit still
        # ends the wait with an explicit denial before the native hook timeout.
        deadline = time.monotonic() + approval_seconds(self.config)
        queued = False
        with ExitStack() as stack:
            while True:
                try:
                    stack.enter_context(run_lock(Path(self.config["directory"]), name="review.lock"))
                    break
                except LockBusy:
                    if not queued:
                        self.activity("queued")
                        queued = True
                    if time.monotonic() >= deadline:
                        raise FirewallError("Bounded tool review queue expired; submit a new task.") from None
                    await asyncio.sleep(0.1)
            yield

    async def process(self, data):
        event = data.get("hook_event_name")
        if event == "PreToolUse":
            arrival = self.last_submission()
            async with self.tool_slot():
                expected = None
                try:
                    result = await self.pre_tool(data, arrival["seq"] if arrival else None)
                    if "id" not in result:
                        return result
                    expected = result
                    return await self.await_confirmation(result)
                except BaseException:
                    if expected is not None:
                        with self.store.transaction():
                            pending = self.store.pending(self.session)
                            if pending and pending["id"] == expected["id"]:
                                self.cancel_pending("callback interrupted")
                    raise
        with self.store.transaction():
            self.bind(data)
            self.expire_pending()
            if event == "SessionStart":
                return {}
            if event == "PostModelRequest":
                status = data.get("status")
                if status not in ("completed", "failed", "cancelled"):
                    raise FirewallError("Invalid native model-request status.")
                self.activity("coding_model_request", status=status, turn_id=data["turn_id"])
                return {}
            if event == "Interrupt":
                self.cancel_pending("native interrupt")
                return {}
            if event == "UserPromptSubmit":
                prompt = data.get("prompt")
                if not isinstance(prompt, str):
                    raise FirewallError("Native user submission is invalid.")
                if prompt.strip().upper() in ("Y", "N"):
                    return decision(
                        event,
                        False,
                        "Chat Y/N does not approve a firewall tool. Use the native Firewall approval form in this Codex terminal. No tool was released by this reply.",
                    )
                previous = self.last_submission()
                if (
                    previous
                    and previous["data"].get("turn_id") == data["turn_id"]
                    and previous["data"]["text"] == prompt
                ):
                    return {}
                # A native turn can receive steering/continuation submissions.
                # The turn ID is correlation, not a unique prompt identity.
                self.cancel_pending("new user submission")
                self.store.event(
                    self.session, "user", {"text": prompt, "turn_id": data["turn_id"], "provider": "codex-hooks"}
                )
                self.store.check_storage(self.session)
                return {}
            if event == "PostToolUse":
                action = action_for(data)
                released = any(
                    e["kind"] == "release_attempted"
                    and any(
                        a["call_id"] == action.call_id
                        and a["arguments"] == action.arguments
                        and a["name"] == action.name
                        for a in e["data"]["actions"]
                    )
                    for e in self.store.history(self.session)
                )
                output = data.get("tool_response")
                self.store.event(
                    self.session,
                    "result" if released else "unmatched_result",
                    {
                        "call_id": action.call_id,
                        "content_hash": digest(output),
                        "metadata": {
                            "reported_by": "native_PostToolUse",
                            "bytes": len(dumps(output).encode()),
                            "execution": "reported_completed",
                            "success": "unknown",
                        },
                    },
                )
                self.store.check_storage(self.session)
                return {}
            if event == "PermissionRequest":
                action = action_for({**data, "tool_use_id": "native-permission"})
                if self.policy().decide(action) == "DENY":
                    return decision(event, False, "Deterministic firewall DENY; edit operator rules to change it.")
                return {}  # Never auto-grant native sandbox/network escalation.
            raise FirewallError("Unsupported native hook event.")

    async def pre_tool(self, data, expected_submission):
        with self.store.transaction():
            self.bind(data)
            self.expire_pending()
            pending = self.store.pending(self.session)
            if pending and pending.get("guarded"):
                # Owning review.lock proves the previous guarded callback ended.
                self.cancel_pending("orphaned callback")
            elif pending:
                raise FirewallError(
                    "An older callback still owns a live approval. Cancel it or submit a new instruction."
                )
            action = action_for(data)
            if action.name == "mcp__coding_agent_firewall__review":
                return decision(
                    "PreToolUse", False, "The firewall reviewer is an internal hook, not a coding-model tool."
                )
            history = self.store.supervisor_compact_history(self.session)
            user = self.last_submission()
            if user and user["seq"] != expected_submission:
                return decision(
                    "PreToolUse", False, "User instruction changed while this tool was queued; old action withheld."
                )
            if not user or user["data"].get("turn_id") != data["turn_id"] or current_instruction(history) is None:
                raise FirewallError("No current native user instruction was recorded; no action approved.")
            journal = self.store.history(self.session)
            if any(
                e["kind"] == "release_attempted" and any(a["call_id"] == action.call_id for a in e["data"]["actions"])
                for e in journal
            ):
                raise FirewallError("Native tool call ID was already released; replay denied.")
            policy = self.policy()
            outcome = policy.decide(action)
            if outcome in ("REVIEW", "CONFIRM") and any(
                e["seq"] > user["seq"]
                and e["kind"] == "canceled"
                and e["data"].get("reason")
                in {
                    "approval deadline",
                    "policy changed",
                    "policy change or approval deadline",
                    "callback interrupted",
                    "native interrupt",
                    "orphaned callback",
                }
                for e in journal
            ):
                return decision(
                    "PreToolUse",
                    False,
                    "Approval wait ended for this instruction. Do not automatically retry; the user must submit a new task. Open codex hooks status --watch for operator details.",
                )
            batch = {
                "id": uuid.uuid4().hex,
                "actions": [action.record()],
                "rule_outcomes": [outcome],
                "policy": policy.version,
                "provider": "codex-hooks",
                "submission": user["seq"],
            }
            self.store.event(self.session, "proposed", batch)
            if outcome == "DENY":
                self.store.event(self.session, "denied", {"batch": batch["id"], "reason": "deterministic DENY"})
                return decision("PreToolUse", False, "Deterministic firewall DENY; chat cannot override this rule.")
            if action.name in {"spawn_agent", "Agent", "collaboration.spawn_agent"}:
                self.store.event(self.session, "denied", {"batch": batch["id"], "reason": "delegation unsupported"})
                return decision("PreToolUse", False, SUBAGENT_DENIAL)
        # No SQLite writer transaction spans model inference or operator waiting.
        review = None
        if outcome == "CONFIRM":
            review = rule_confirmation()
            self.reviewer.record_review(self.session, batch["id"], review, source="rules_confirm")
        elif outcome == "REVIEW":
            reviewed = review_batch(batch, "responses", {}, [action])
            reviewed["actions"][0]["working_directory"] = data["cwd"]
            if reviewed["actions"][0]["effect_contract"]["capability"] == "unknown":
                review = Review(None, "Human approval required: native tool effects are outside supported contracts.")
                self.reviewer.record_review(self.session, batch["id"], review, source="effect_gate")
            else:
                try:

                    async def run_review():
                        messages = await self.reviewer.context_messages(self.session, policy, history, reviewed)
                        return await self.reviewer.review_actions(self.session, policy, history, reviewed, messages)

                    review, _ = await asyncio.wait_for(run_review(), self.config.get("review_timeout", 120))
                except asyncio.TimeoutError:
                    review = Review(None, "Local review deadline exceeded; no automatic approval.")
                    self.reviewer.record_review(self.session, batch["id"], review, source="supervisor")
        with self.store.transaction():
            if self.last_submission()["seq"] != user["seq"]:
                self.store.event(
                    self.session, "canceled", {"batch": batch["id"], "reason": "new user submission during review"}
                )
                return decision("PreToolUse", False, "User instruction changed during review; old action withheld.")
            if self.policy().version != policy.version:
                raise FirewallError("Policy changed during review; no action approved.")
            if review is None or review.auto_pass:
                self.release(batch, "rules" if review is None else "supervisor")
                self.store.check_storage(self.session)
                return decision("PreToolUse", True, "Firewall approved this tool; native permissions still apply.")
            pending = {
                **batch,
                "binding": digest(
                    {k: data[k] for k in ("session_id", "turn_id", "tool_use_id", "tool_name", "tool_input", "cwd")}
                ),
                "reason": review.confirmation_reason,
                "recommendation": review.recommendation,
                "deadline": time.time() + approval_seconds(self.config),
                "guarded": True,
                "approval_transport": "mcp_elicitation",
                "workspace": data["cwd"],
                **approval_feedback(review),
            }
            self.store.set_pending(self.session, pending)
            self.store.event(self.session, "waiting_for_user", {"batch": batch["id"]})
            self.store.check_storage(self.session)
            return pending

    def release(self, batch, source):
        if self.policy().version != batch["policy"]:
            raise FirewallError("Policy changed before release; no action approved.")
        self.store.event(
            self.session, "authorized", {"batch": batch["id"], "source": source, "policy": batch["policy"]}
        )
        self.store.event(
            self.session,
            "release_attempted",
            {
                "batch": batch["id"],
                "actions": batch["actions"],
                "delivery": "native_hook_allow",
                "execution": "unknown",
            },
        )

    async def await_confirmation(self, expected):
        async def ask():
            if self.confirm is None:
                raise FirewallError("Native confirmation transport is unavailable.")
            return await self.confirm(expected)

        question = asyncio.create_task(ask())
        try:
            while True:
                # Never hold a writer transaction while native UI waits. Each
                # answer is bound to this callback, action, policy and submission.
                with self.store.transaction():
                    pending = self.store.pending(self.session)
                    fields = ("id", "binding", "actions", "policy", "submission")
                    if not pending or any(pending.get(k) != expected.get(k) for k in fields):
                        return decision(
                            "PreToolUse", False, "Pending action was canceled or replaced; no tool released."
                        )
                    if self.policy().version != pending["policy"]:
                        self.cancel_pending("policy changed")
                        return decision(
                            "PreToolUse",
                            False,
                            "Operator policy changed while awaiting approval; submit a new task. No tool released.",
                        )
                    if time.time() >= pending["deadline"]:
                        self.cancel_pending("approval deadline")
                        return decision(
                            "PreToolUse", False, "Firewall approval expired; submit a new task. No tool released."
                        )
                    if question.done():
                        try:
                            answer = question.result()
                            # Preserve existing callback callers using bools.
                            outcome = "approved" if answer is True else "denied" if answer is False else answer
                            if outcome not in ("approved", "denied", "dismissed"):
                                raise FirewallError("Invalid native approval outcome.")
                            approved = outcome == "approved"
                        except (Exception, asyncio.CancelledError) as exc:
                            approved = False
                            outcome = "unavailable"
                            self.activity("approval_unavailable", error=type(exc).__name__)
                        self.store.set_pending(self.session, None)
                        if outcome in ("approved", "denied"):
                            self.store.event(
                                self.session,
                                "human_answer",
                                {
                                    "batch": pending["id"],
                                    "answer": "Y" if approved else "N",
                                    "transport": "mcp_elicitation",
                                },
                            )
                        if approved:
                            self.release(pending, "human")
                        else:
                            self.store.event(
                                self.session,
                                "canceled",
                                {"batch": pending["id"], "reason": "native approval " + outcome},
                            )
                        self.store.check_storage(self.session)
                        feedback = {
                            "approved": "You approved this exact action once; native permissions still apply.",
                            "denied": "You denied this exact action. It was not executed.",
                            "dismissed": "You dismissed the approval form. The action was not executed.",
                            "unavailable": "Native approval failed or disconnected. No tool was released.",
                        }
                        return decision("PreToolUse", approved, feedback[outcome])
                await asyncio.sleep(0.05)
        finally:
            question.cancel()
            await asyncio.gather(question, return_exceptions=True)
