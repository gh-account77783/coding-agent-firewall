"""Experimental native hooks. Explicit denials work; native hook failures can fail open.

No subscription HTTP, credentials, transcript scraping or tool execution lives here.
Human decisions arrive through the local operator CLI, not model-visible chat Y/N.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
import time
import uuid

from ...contracts import Action, FirewallError, Review, digest, dumps
from ...reviewing import ReviewService
from ...rules import Policy
from ...state import Store
from ...supervisor import current_instruction
from ...tool_effects import review_batch

EVENTS = ("SessionStart", "UserPromptSubmit", "PreToolUse", "PermissionRequest", "PostToolUse")


def decision(event, allow, reason):
    if event == "PreToolUse":
        if allow:
            # Native 0.166 reports bare permissionDecision=allow as unsupported.
            # Successful no-output/no-decision continuation is the documented
            # pass path; do not rewrite the approved input to force an allow.
            return {}
        return {"hookSpecificOutput": {"hookEventName": event,
                "permissionDecision": "deny", "permissionDecisionReason": reason}}
    if event == "PermissionRequest":
        return {"hookSpecificOutput": {"hookEventName": event,
                "decision": {"behavior": "allow" if allow else "deny", "message": reason}}}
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
    return Policy.load(Path(config["rules"]) if config.get("rules") else None,
                       Path(config["policy"]) if config.get("policy") else None)


class HookAdapter:
    def __init__(self, config, supervisor):
        self.config, self.supervisor = config, supervisor
        self.store = Store(Path(config["directory"]) / "sessions.sqlite3")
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
        if (data.get("hook_event_name") not in EVENTS or not isinstance(data.get("session_id"), str)
                or not data["session_id"] or len(data["session_id"]) > 256
                or not isinstance(data.get("cwd"), str)
                or Path(data["cwd"]).resolve() != Path(self.config["workspace"]).resolve()):
            raise FirewallError("Native hook event/session/workspace identity is invalid.")
        self.store.bind_harness(self.session, "codex-hooks", data["session_id"])
        if data["hook_event_name"] != "SessionStart":
            if not isinstance(data.get("turn_id"), str) or not data["turn_id"]:
                raise FirewallError("Native hook turn identity is missing.")

    async def process(self, data):
        event = data.get("hook_event_name")
        with self.store.transaction():
            self.bind(data)
            if event == "SessionStart":
                return {}
            if event == "UserPromptSubmit":
                prompt = data.get("prompt")
                if not isinstance(prompt, str):
                    raise FirewallError("Native user submission is invalid.")
                previous = [e["data"] for e in self.store.history(self.session)
                            if e["kind"] == "user" and e["data"].get("turn_id") == data["turn_id"]]
                if previous:
                    if previous[-1]["text"] != prompt:
                        raise FirewallError("Native turn was reused with different user text.")
                    return {}
                if self.store.pending(self.session):
                    raise FirewallError("A native tool approval is still pending in the operator CLI.")
                self.store.event(self.session, "user", {"text": prompt, "turn_id": data["turn_id"], "provider": "codex-hooks"})
                self.store.check_storage(self.session)
                return {}
            if event == "PostToolUse":
                action = action_for(data)
                released = any(e["kind"] == "release_attempted" and any(
                    a["call_id"] == action.call_id and a["arguments"] == action.arguments and a["name"] == action.name
                    for a in e["data"]["actions"]) for e in self.store.history(self.session))
                output = data.get("tool_response")
                self.store.event(self.session, "result" if released else "unmatched_result", {
                    "call_id": action.call_id, "content_hash": digest(output),
                    "metadata": {"reported_by": "native_PostToolUse", "bytes": len(dumps(output).encode()),
                                 "execution": "reported_completed", "success": "unknown"}})
                self.store.check_storage(self.session)
                return {}
            if event == "PermissionRequest":
                # Native permission grants can differ from PreToolUse arguments.
                # Do not turn a prior firewall PASS into sandbox/network escalation.
                # Deterministic deny still wins; otherwise retain native approval.
                action = action_for({**data, "tool_use_id": "native-permission"})
                if self.policy().decide(action) == "DENY":
                    return decision(event, False, "Deterministic firewall DENY; edit operator rules to change it.")
                return {}
            pending_or_decision = await self.pre_tool(data)
        if "id" not in pending_or_decision:
            return pending_or_decision
        return await self.await_operator(data, pending_or_decision)

    async def pre_tool(self, data):
        action = action_for(data)
        history = self.store.supervisor_compact_history(self.session)
        users = [e["data"] for e in self.store.history(self.session) if e["kind"] == "user"]
        if not users or users[-1].get("turn_id") != data["turn_id"] or current_instruction(history) is None:
            raise FirewallError("No current native user instruction was recorded; no action approved.")
        if self.store.pending(self.session):
            raise FirewallError("Another tool is waiting for human approval; parallel proposals are unsupported.")
        if any(e["kind"] == "release_attempted" and any(a["call_id"] == action.call_id for a in e["data"]["actions"])
               for e in self.store.history(self.session)):
            raise FirewallError("Native tool call ID was already released; replay denied.")
        policy = self.policy()
        outcome = policy.decide(action)
        batch = {"id": uuid.uuid4().hex, "actions": [action.record()], "rule_outcomes": [outcome],
                 "policy": policy.version, "provider": "codex-hooks"}
        self.store.event(self.session, "proposed", batch)
        if outcome == "DENY":
            self.store.event(self.session, "denied", {"batch": batch["id"], "reason": "deterministic DENY"})
            return decision("PreToolUse", False, "Deterministic firewall DENY; chat cannot override this rule.")
        # Delegation remains outside the initial supported scope, even if proposed
        # inside Code Mode. Child hooks reuse parent IDs, so no invented isolation.
        if action.name in {"spawn_agent", "Agent", "collaboration.spawn_agent"}:
            self.store.event(self.session, "denied", {"batch": batch["id"], "reason": "delegation unsupported"})
            return decision("PreToolUse", False, "Delegation is outside the native hook pilot scope.")
        review = None
        if outcome == "REVIEW":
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
        if self.policy().version != policy.version:
            raise FirewallError("Policy changed during review; no action approved.")
        if review is None or review.auto_pass:
            self.release(batch, "rules" if review is None else "supervisor")
            self.store.check_storage(self.session)
            return decision("PreToolUse", True, "Firewall approved this tool; native permissions still apply.")
        pending = {**batch, "binding": digest({k: data[k] for k in
                   ("session_id", "turn_id", "tool_use_id", "tool_name", "tool_input", "cwd")}),
                   "reason": review.reason, "recommendation": review.recommendation,
                   "deadline": time.time() + self.config.get("approval_timeout", 90), "answer": None}
        self.store.set_pending(self.session, pending)
        self.store.event(self.session, "waiting_for_user", {"batch": batch["id"]})
        self.store.check_storage(self.session)
        return pending

    def release(self, batch, source):
        if self.policy().version != batch["policy"]:
            raise FirewallError("Policy changed before release; no action approved.")
        self.store.event(self.session, "authorized", {"batch": batch["id"], "source": source, "policy": batch["policy"]})
        self.store.event(self.session, "release_attempted", {"batch": batch["id"], "actions": batch["actions"],
                         "delivery": "native_hook_allow", "execution": "unknown"})

    async def await_operator(self, data, expected):
        while True:
            with self.store.transaction():
                pending = self.store.pending(self.session)
                if not pending or pending["id"] != expected["id"] or pending["binding"] != expected["binding"]:
                    raise FirewallError("Pending native approval changed or was canceled; no action approved.")
                if self.policy().version != pending["policy"] or time.time() >= pending["deadline"]:
                    self.store.event(self.session, "canceled", {"batch": pending["id"], "reason": "policy change or approval deadline"})
                    self.store.set_pending(self.session, None)
                    return decision("PreToolUse", False, "Approval expired or operator policy changed; submit a new task.")
                if pending["answer"] is not None:
                    self.store.set_pending(self.session, None)
                    if pending["answer"] == "Y":
                        self.release(pending, "human")
                    else:
                        self.store.event(self.session, "canceled", {"batch": pending["id"], "reason": "operator N"})
                    self.store.check_storage(self.session)
                    return decision("PreToolUse", pending["answer"] == "Y", "Local operator decision for this exact native tool.")
            await asyncio.sleep(.2)


def answer_pending(config, batch_id, answer):
    if answer not in ("Y", "N"):
        raise FirewallError("Operator answer must be Y or N.")
    store = Store(Path(config["directory"]) / "sessions.sqlite3")
    try:
        with store.transaction():
            if store.selected != config["session"]:
                raise FirewallError("Hook journal selection changed.")
            pending = store.pending(config["session"])
            if (not pending or pending["id"] != batch_id or pending["answer"] is not None
                    or time.time() >= pending["deadline"]):
                raise FirewallError("No live unanswered approval matches this exact ID.")
            if policy_for(config).version != pending["policy"]:
                raise FirewallError("Operator policy changed; stale approval cannot be granted.")
            store.event(config["session"], "human_answer", {"batch": batch_id, "answer": answer})
            store.set_pending(config["session"], {**pending, "answer": answer})
    finally:
        store.close()
