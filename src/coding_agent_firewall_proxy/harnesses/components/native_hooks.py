"""Shared native-hook adapter for harnesses that call the firewall per tool.

Codex and Claude Code both deliver lifecycle events through native hooks and
answer human decisions through a native MCP form. The differences between them
(event names, turn identity, how an allow is expressed, subagent support, form
shape) live in a small ``Profile``; the authorization logic is shared.

No subscription HTTP, credentials, transcript scraping or tool execution lives here.
"""

from __future__ import annotations

from contextlib import ExitStack, asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import cached_property
import math
import os
from pathlib import Path
import re
import sys
import time
import uuid
import weakref

from . import declined_deletions, session_rules, subagents
from .messages import (
    MIXED_AGENT_PROMPT,
    NEWER_MESSAGE,
    UNGUARDED_AGENT_DENIAL,
    also_deletes,
    asked_again,
    asked_by_rule,
    blocked_by_rule,
    declined,
)
from ...contracts import (
    REVIEW_TIMEOUT_SECONDS,
    Action,
    CancelReason,
    FirewallError,
    LockBusy,
    MAX_BODY,
    digest,
    dumps,
    fingerprint,
    loads,
    refusal_record,
)
from ...rules import Policy, matched_part, other_parts, read_small
from ...state import Store
from ...tool_effects import (
    AGENT_ASKING_TOOLS,
    AGENT_STOPPING_TOOLS,
    action_command,
    delegation_contract,
    delegation_names,
    review_batch,
    runs_elsewhere,
    with_added_tools,
)

# asyncio, the reviewer and its HTTP client take most of the time a process needs to start. Most events are only
# written down by a short-lived process, so these modules are imported where an action is checked.

# A timed-out Codex PreToolUse hook lets the tool run, so every firewall wait
# ends with an explicit decision BEFORE the native timeout: the review callback
# stops at CALLBACK_LIMIT, well inside HOOK_TIMEOUT. Claude Code launches use
# onFailure "block" as well, but share the same budget.
HOOK_TIMEOUT = 86_400
CALLBACK_LIMIT = HOOK_TIMEOUT - 60
APPROVAL_LIMIT = HOOK_TIMEOUT - 600
# Names this launch's operator config for callbacks whose command must not change between sessions.
HOOK_CONFIG_ENV = "CODING_AGENT_FIREWALL_HOOK_CONFIG"
REVIEW_TOOL = "review"
SERVER_NAME = "coding_agent_firewall"
REVIEW_TOOL_ID = f"mcp__{SERVER_NAME}__{REVIEW_TOOL}"


@dataclass(frozen=True)
class Profile:
    name: str
    provider: str
    client: str
    events: tuple
    status_hint: str
    # Codex treats a bare permissionDecision=allow as unsupported; Claude Code
    # needs it so a firewall release does not raise a second native prompt.
    explicit_allow: bool
    # Native field carrying the per-prompt turn identity, mapped to turn_id.
    turn_key: str
    # Tools that start or instruct a subagent. They are reviewed like any action
    # (with a delegation contract); each subagent tool call then reaches the same
    # PreToolUse hook with agent_id and is checked on its own.
    delegation: frozenset
    # Claude Code delivers subagent reports and notices to the main agent as prompts.
    agent_prompts: bool
    # Claude Code can do the work of a message under a new turn that no prompt event announced.
    late_turns: bool
    # Claude Code shows a message of the SessionStart hook inside the conversation.
    greets: bool
    # The form of Claude Code starts at Decline, unless it has the switch "every time in this session": then a second
    # Enter accepts. So after a no of the model the switch comes only once the user has said yes to the same action.
    asks_twice: bool


# Lifecycle events that carry no turn of their own.
TURNLESS = frozenset({"SessionStart", "SubagentStart", "SubagentStop"})

CODEX = Profile(
    name="codex",
    provider="codex-hooks",
    client="Codex",
    events=(
        "SessionStart",
        "UserPromptSubmit",
        "PreToolUse",
        "PermissionRequest",
        "PostToolUse",
        "Interrupt",
        "PostModelRequest",
        "SubagentStart",
        "SubagentStop",
    ),
    status_hint="codex hooks status --watch",
    explicit_allow=False,
    turn_key="turn_id",
    delegation=delegation_names("codex"),
    agent_prompts=False,
    late_turns=False,
    greets=False,
    asks_twice=False,
)
CLAUDE = Profile(
    name="claude",
    provider="claude-hooks",
    client="Claude Code",
    events=(
        "SessionStart",
        "UserPromptSubmit",
        "PreToolUse",
        "PermissionRequest",
        "PostToolUse",
        "SubagentStart",
        "SubagentStop",
    ),
    status_hint="claude hooks status --watch",
    explicit_allow=True,
    turn_key="prompt_id",
    delegation=delegation_names("claude"),
    agent_prompts=True,
    late_turns=True,
    greets=True,
    asks_twice=True,
)
PROFILES = {profile.name: profile for profile in (CODEX, CLAUDE)}


def profile_for(config) -> Profile:
    name = config.get("harness", "codex")
    if name not in PROFILES:
        raise FirewallError("Unsupported native hook harness.")
    return PROFILES[name]


def approval_seconds(config):
    """An unlimited (None) approval wait still ends before the native hook budget."""
    value = config.get("approval_timeout")
    return APPROVAL_LIMIT if value is None else value


def decision(event, allow, reason, *, explicit_allow=False):
    if event == "PreToolUse":
        if allow:
            if not explicit_allow:
                # Codex 0.166 reports bare permissionDecision=allow as
                # unsupported. Successful no-output continuation is its
                # documented pass path; never rewrite the approved input.
                return {}
            return {
                "hookSpecificOutput": {
                    "hookEventName": event,
                    "permissionDecision": "allow",
                    "permissionDecisionReason": reason,
                }
            }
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


def normalize(profile, data):
    """Map native field shapes onto the shared ones; values are not altered."""
    if not isinstance(data, dict):
        return data
    if profile.turn_key != "turn_id" and "turn_id" not in data and profile.turn_key in data:
        data = {**data, "turn_id": data[profile.turn_key]}
    if profile.name == "claude" and isinstance(data.get("tool_input"), str):
        # Claude Code substitutes ${tool_input} nested inside the mcp_tool hook
        # input as its JSON text. Decoding restores the exact object; anything
        # that is not a JSON object is still rejected by action_for.
        try:
            data = {**data, "tool_input": loads(data["tool_input"])}
        except (ValueError, FirewallError):
            pass
    return data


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


def policy_for(config, cwd=None):
    # bind() verifies that every event's cwd is the workspace or inside it, so relative tool paths resolve against
    # that directory.
    return Policy.load(
        Path(config["rules"]) if config.get("rules") else None,
        Path(config["policy"]) if config.get("policy") else None,
        workspace=config["workspace"],
        cwd=cwd or config["workspace"],
        # After /clear also the folder the launch began with: it says which record is in use.
        protect=tuple(filter(None, (config["directory"], config.get("launched_by")))),
    )


def _inside(path, root):
    path, root = Path(path).resolve(), Path(root).resolve()
    return path == root or root in path.parents


def _below(path, root):
    """The folder an action runs in, as seen from the project folder; empty for the project folder itself."""
    relative = str(Path(path).resolve().relative_to(Path(root).resolve()))
    return "" if relative == "." else relative


@dataclass(frozen=True)
class InputRequired:
    """Round one of a two-step approval: the pending approval is saved and the client must show the form."""

    saved: dict


OUTCOMES = ("approved", "approved_session", "denied", "dismissed", "unavailable")
FEEDBACK = {
    "approved_session": "You allowed this exact action for the rest of this session; native permissions still apply.",
    "approved": "You approved this exact action once; native permissions still apply.",
    "dismissed": "The user dismissed the approval form. The action was not executed. Do not retry it unless the "
    "user asks.",
    "unavailable": "Native approval failed or disconnected. No tool was released.",
}
BINDING_FIELDS = ("session_id", "turn_id", "tool_use_id", "tool_name", "tool_input", "cwd")


def binding_for(data):
    return digest({k: data.get(k) for k in BINDING_FIELDS})


class HookAdapter:
    def __init__(self, config, supervisor=None, confirm=None, profile=None, *, two_step=False):
        self.config, self.supervisor = config, supervisor
        self.profile = profile or profile_for(config)
        self.confirm = confirm
        # MCP 2026-07-28 clients cannot receive a form mid-call: the approval is
        # saved in round one and answered by a second call (answer_pending).
        self.two_step = two_step
        self.store = Store(Path(config["directory"]) / "sessions.sqlite3", timeout=2)
        self.session = config["session"]
        if self.store.selected != self.session:
            self.store.close()
            raise FirewallError("Hook journal selection does not match the operator launch.")

    @cached_property
    def reviewer(self):
        from ...reviewing import ReviewService

        return ReviewService(self.supervisor, self.store, self.policy)

    def close(self):
        self.store.close()

    def policy(self, cwd=None):
        return policy_for(self.config, cwd)

    def decision(self, event, allow, reason):
        return decision(event, allow, reason, explicit_allow=self.profile.explicit_allow)

    def bind(self, data):
        cwd = data.get("cwd")
        workspace = self.config["workspace"]
        if (
            data.get("hook_event_name") not in self.profile.events
            or not isinstance(data.get("session_id"), str)
            or not data["session_id"]
            or len(data["session_id"]) > 256
            or not isinstance(cwd, str)
        ):
            raise FirewallError("Native hook event/session/workspace identity is invalid.")
        # Claude Code reports the agent's current folder, Codex (since 0.180 at the latest) the folder of the command.
        if not _inside(cwd, workspace):
            raise FirewallError(
                f"This would run in {cwd}, outside of the project folder {workspace}, where the firewall does not work. "
                "Run it from the project folder, or ask the user to start the firewall in a folder that contains both."
            )
        self.store.bind_harness(self.session, self.profile.provider, data["session_id"])
        if data["hook_event_name"] not in TURNLESS:
            if not isinstance(data.get("turn_id"), str) or not data["turn_id"]:
                raise FirewallError("Native hook turn identity is missing.")
        return subagents.identity(data.get("agent_id"))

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
            self.cancel_pending(CancelReason.APPROVAL_DEADLINE)

    @asynccontextmanager
    async def tool_slot(self):
        import asyncio

        from .locking import run_lock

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

    async def process(self, data, *, answer=None):
        data = normalize(self.profile, data)
        event = data.get("hook_event_name")
        if event == "PreToolUse" and answer is not None:
            # Round two holds no review.lock: a queued tool may own it while it waits for this answer.
            return self.answer_pending(data, *answer)
        if event == "PreToolUse":
            arrival = self.last_submission()
            async with self.tool_slot():
                await self.wait_for_open_approval(data)
                expected = None
                try:
                    result = await self.pre_tool(data, arrival["seq"] if arrival else None)
                    if "id" not in result:
                        return result
                    if self.two_step:
                        return InputRequired(result)
                    expected = result
                    return await self.await_confirmation(result)
                except BaseException:
                    if expected is not None:
                        with self.store.transaction():
                            pending = self.store.pending(self.session)
                            if pending and pending["id"] == expected["id"]:
                                self.cancel_pending(CancelReason.CALLBACK_INTERRUPTED)
                    raise
        return self.record(data)

    def record(self, data):
        """Every event except PreToolUse: only written to the journal, without a model and without waiting."""
        data = normalize(self.profile, data)
        event = data.get("hook_event_name")
        with self.store.transaction():
            agent = self.bind(data)
            self.expire_pending()
            if event == "SessionStart":
                from .messages import greeting

                # The launcher says it too, but the agent clears the screen when it opens.
                return {"systemMessage": greeting(self.config, data.get("source"))} if self.profile.greets else {}
            if event == "SubagentStart":
                # The start of a subagent cannot be blocked natively; one that was not
                # started by a delegation released for this instruction may not act.
                user = self.last_submission()
                refusal = subagents.record_start(
                    self.store,
                    self.session,
                    data.get("agent_id"),
                    data.get("agent_type"),
                    user["seq"] if user else None,
                    self.profile.delegation,
                )
                if refusal:
                    self.activity("subagent_refused", agent_id=agent)
                return {}
            if event == "SubagentStop":
                subagents.record_stop(self.store, self.session, agent)
                return {}
            if event == "PostModelRequest":
                status = data.get("status")
                if status not in ("completed", "failed", "cancelled"):
                    raise FirewallError("Invalid native model-request status.")
                self.activity("coding_model_request", status=status, turn_id=data["turn_id"])
                return {}
            if event == "Interrupt":
                self.cancel_pending(CancelReason.NATIVE_INTERRUPT)
                return {}
            if event == "UserPromptSubmit":
                prompt = data.get("prompt")
                if not isinstance(prompt, str):
                    raise FirewallError("Native user submission is invalid.")
                if agent is not None:
                    # A message to a subagent was written by its parent agent, not the human:
                    # it is never an instruction and never cancels a pending approval.
                    self.activity("subagent_prompt", agent_id=agent, turn_id=data["turn_id"])
                    return {}
                if self.profile.agent_prompts and subagents.is_agent_output(prompt):
                    if subagents.has_text_after_agent_output(prompt):
                        return self.decision(event, False, MIXED_AGENT_PROMPT)
                    # A subagent's report arrives as a prompt in a new turn. Its text is agent
                    # output: the main agent continues the human's instruction.
                    current = self.last_submission()
                    if current is not None:
                        subagents.record_continuation(self.store, self.session, data["turn_id"], current["seq"])
                    return {}
                if prompt.strip().upper() in ("Y", "N"):
                    return self.decision(
                        event,
                        False,
                        f"Chat Y/N does not approve a firewall tool. Use the native Firewall approval form in this "
                        f"{self.profile.client} terminal. No tool was released by this reply.",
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
                self.cancel_pending(CancelReason.NEW_SUBMISSION)
                self.store.event(
                    self.session,
                    "user",
                    {"text": prompt, "turn_id": data["turn_id"], "provider": self.profile.provider},
                )
                self.store.check_storage(self.session)
                return {}
            if event == "PostToolUse":
                action = action_for(data)
                released = any(
                    a["arguments"] == action.arguments and a["name"] == action.name
                    for a in self.store.released(self.session, action.call_id)
                )
                content_hash, size = fingerprint(data.get("tool_response"))
                self.store.event(
                    self.session,
                    "result" if released else "unmatched_result",
                    {
                        "call_id": action.call_id,
                        "content_hash": content_hash,
                        "metadata": {
                            "reported_by": "native_PostToolUse",
                            "bytes": size,
                            "execution": "reported_completed",
                            "success": "unknown",
                        },
                    },
                )
                self.store.check_storage(self.session)
                return {}
            if event == "PermissionRequest":
                action = action_for({**data, "tool_use_id": "native-permission"})
                outcome, rule = self.policy(data.get("cwd")).explain(action)
                if outcome == "DENY":
                    from ...permission_packs import rule_name

                    return self.decision(event, False, blocked_by_rule(rule_name(rule)))
                return {}  # Never auto-grant native sandbox/network escalation.
            raise FirewallError("Unsupported native hook event.")

    async def pre_tool(self, data, expected_submission):
        with self.store.transaction():
            agent = self.bind(data)
            self.expire_pending()
            pending = self.store.pending(self.session)
            if pending and pending.get("guarded"):
                # Owning review.lock proves the previous guarded callback ended.
                self.cancel_pending(CancelReason.ORPHANED_CALLBACK)
            elif pending:
                raise FirewallError(
                    "An older callback still owns a live approval. Cancel it or submit a new instruction."
                )
            action = action_for(data)
            if action.name == REVIEW_TOOL_ID:
                return self.decision(
                    "PreToolUse", False, "The firewall reviewer is an internal hook, not a coding-model tool."
                )
            user = self.last_submission()
            if user and agent is None and user["seq"] != expected_submission:
                return self.decision("PreToolUse", False, NEWER_MESSAGE)
            # A subagent runs its own turns; it belongs to the instruction it was started for (checked below).
            if (
                not user
                or (
                    agent is None
                    and user["data"].get("turn_id") != data["turn_id"]
                    and not subagents.continues(self.store, self.session, data["turn_id"], user["seq"])
                    and not (
                        self.profile.late_turns
                        and subagents.continue_early_message(self.store, self.session, data["turn_id"], user)
                    )
                )
                or not self.store.has_instruction(self.session)
            ):
                raise FirewallError(
                    "The firewall has no message from the user for this work, so the action did not run. "
                    "Ask the user to send the request again."
                )
            journal = self.store.history(self.session)
            if self.store.released(self.session, action.call_id):
                raise FirewallError("Native tool call ID was already released; replay denied.")
            policy = self.policy(data["cwd"])
            outcome, rule = policy.explain(action)
            source, launch = "rules", self.config.get("launch")
            offered = session_rules.offered(action, outcome, launch)
            if offered and session_rules.allows(self.store, self.session, action, data["cwd"], policy.version, launch):
                outcome, source = "ALLOW", "session"
            task = None
            if agent is not None:
                task = subagents.earlier_task(self.store, self.session, agent, user["seq"], self.profile.name)
            if task is not None and outcome == "ALLOW" and not subagents.only_looks(action):
                outcome = "REVIEW"  # A newer message may have ended this work, which only a check can see.
            again = []
            if outcome == "REVIEW":
                again = declined_deletions.come_back(self.store, self.session, action, data["cwd"], user["seq"])
                outcome = "CONFIRM" if again else outcome
            if outcome in ("REVIEW", "CONFIRM") and any(
                e["seq"] > user["seq"] and e["kind"] == "canceled" and e["data"].get("reason") in CancelReason.ENDS_TURN
                for e in journal
            ):
                return self.decision(
                    "PreToolUse",
                    False,
                    "Approval wait ended for this instruction. Do not automatically retry; the user must submit a "
                    f"new task. Open {self.profile.status_hint} for operator details.",
                )
            batch = {
                "id": uuid.uuid4().hex,
                "actions": [action.record()],
                "rule_outcomes": [outcome],
                "policy": policy.version,
                "provider": self.profile.provider,
                "submission": user["seq"],
            }
            if agent is not None:
                batch["agent_id"] = agent
                # Codex reports the type only at SubagentStart; Claude Code on every call.
                kind = data.get("agent_type") or subagents.agent_type(self.store, self.session, agent)
                if isinstance(kind, str) and kind:
                    batch["agent_type"] = kind[:256]
            started = subagents.known(self.store, self.session)
            more = bool(again) or (outcome == "CONFIRM" and other_parts(rule, action, data["cwd"]) != [])
            # A rule that asks about one part of a command says nothing about the rest, so the model reads that too.
            checked = outcome == "REVIEW" or (more and self.config.get("supervisor_provider") != "none")
            # What the model reads about the session, without this proposal. A rule decides without it.
            history = self.store.supervisor_compact_history(self.session) if checked else []
            self.store.event(self.session, "proposed", batch)
            if outcome == "DENY":
                from ...permission_packs import instead_of, rule_name

                record = {"batch": batch["id"], "reason": "deterministic DENY", "rule": rule_name(rule)}
                self.store.event(self.session, "denied", record)
                part = matched_part(rule, action)[:200]
                return self.decision("PreToolUse", False, blocked_by_rule(record["rule"], part, instead_of(rule)))
            withheld = None
            if runs_elsewhere(action, self.profile.name):
                withheld = UNGUARDED_AGENT_DENIAL  # No rule can allow work the firewall cannot see.
            elif agent is not None and not subagents.report_only(action):
                stops = action.name in AGENT_STOPPING_TOOLS
                withheld = subagents.check_call(
                    self.store, self.session, agent, user["seq"], self.profile.name, stops=stops
                )
            if withheld:
                self.store.event(self.session, "denied", {"batch": batch["id"], "reason": withheld})
                return self.decision("PreToolUse", False, withheld)
        # No SQLite writer transaction spans model inference or operator waiting.
        reviewed = None
        if checked:  # Only reviewed actions get an effect contract and model input.
            reviewed = review_batch({**batch, "rule_outcomes": ["REVIEW"]}, "responses", {}, [action])
            if action.name in self.profile.delegation:
                contract = delegation_contract(action, self.profile.name, started)
                if contract is not None:
                    reviewed["actions"][0]["effect_contract"] = contract
            proposed = reviewed["actions"][0]
            proposed["effect_contract"] = with_added_tools(
                proposed["effect_contract"], action, self.profile.name, self.config.get("supervisor_mcp_tools")
            )
            proposed["working_directory"] = data["cwd"]
            if task is not None:
                proposed["background_work"] = task
        review = await self.reviewer.judge(
            self.session,
            outcome,
            batch["id"],
            policy,
            history,
            reviewed,
            timeout=self.config.get("review_timeout", REVIEW_TIMEOUT_SECONDS),
        )
        with self.store.transaction():
            newer = self.last_submission()["seq"] != user["seq"]
            if newer:
                self.store.event(
                    self.session,
                    "canceled",
                    {"batch": batch["id"], "reason": CancelReason.NEW_SUBMISSION_DURING_REVIEW},
                )
        if newer:
            # The work of a subagent goes on, so its action is checked again, now with the newer message.
            return (
                self.decision("PreToolUse", False, NEWER_MESSAGE) if agent is None else await self.pre_tool(data, None)
            )
        with self.store.transaction():
            if self.last_submission()["seq"] != user["seq"]:
                raise FirewallError("A new message arrived; no action approved.")
            if self.policy().version != policy.version:
                raise FirewallError("Policy changed during review; no action approved.")
            if review is None or review.auto_pass:
                self.release(batch, source if review is None else "supervisor")
                self.store.check_storage(self.session)
                if action.name in AGENT_ASKING_TOOLS:
                    return {}  # No answer from the firewall, so the agent's own question to the user appears.
                return self.decision("PreToolUse", True, "Firewall approved this tool; native permissions still apply.")
            from ...reviewing import approval_feedback

            asked = {}
            if again:
                asked, offered = {**asked_again(again), "checked": checked}, False
            elif outcome == "CONFIRM":
                from ...permission_packs import rule_name

                asked = {"rule": asked_by_rule(rule_name(rule), matched_part(rule, action)[:200])}
                if more:
                    asked.update(does_more=True, checked=checked, also=also_deletes(action_command(action)[0]))
            if offered and self.profile.asks_twice and review.recommendation == "BLOCK":
                offered = session_rules.approved_before(self.store, self.session, action, data["cwd"])

            pending = {
                **batch,
                "binding": binding_for(data),
                "reason": review.confirmation_reason,
                "recommendation": review.recommendation,
                "deadline": time.time() + approval_seconds(self.config),
                "guarded": not self.two_step,
                "two_step": self.two_step,
                "approval_transport": "mcp_input_required" if self.two_step else "mcp_elicitation",
                "workspace": data["cwd"],
                "folder": _below(data["cwd"], self.config["workspace"]),
                "session_choice": offered,
                **asked,
                **approval_feedback(review),
            }
            from .approval_text import question
            from .launching import window_of

            pending["question"], pending["session_choice"] = question(
                self.profile.name, pending, window_of(self.config)
            )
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

    async def wait_for_open_approval(self, data):
        """Another tool waits while a two-step approval is open; the same call again means it was abandoned."""
        import asyncio

        while True:
            with self.store.transaction():
                self.expire_pending()
                pending = self.store.pending(self.session)
                if not pending or not pending.get("two_step"):
                    return
                if pending["actions"][0]["call_id"] == data.get("tool_use_id"):
                    self.cancel_pending(CancelReason.ORPHANED_CALLBACK)
                    return
            await asyncio.sleep(0.1)

    def finish(self, pending, outcome):
        """Record the human's answer to a live pending approval and release only on approval."""
        if outcome not in OUTCOMES:
            raise FirewallError("Invalid native approval outcome.")
        for_session = outcome == "approved_session"
        if for_session and pending.get("session_choice") is not True:
            outcome, for_session = "unavailable", False  # It was not among the choices.
        approved = for_session or outcome == "approved"
        self.store.set_pending(self.session, None)
        if approved or outcome == "denied":
            self.store.event(
                self.session,
                "human_answer",
                {
                    "batch": pending["id"],
                    "answer": "Y" if approved else "N",
                    "transport": pending.get("approval_transport", "mcp_elicitation"),
                    **({"scope": "session"} if for_session else {}),
                },
            )
        if for_session:
            action = Action(**pending["actions"][0])
            launch = self.config.get("launch")
            session_rules.remember(self.store, self.session, pending, action, pending["workspace"], launch)
        if approved:
            self.release(pending, "human")
        else:
            self.store.event(self.session, "canceled", {"batch": pending["id"], "reason": "native approval " + outcome})
        self.store.check_storage(self.session)
        return self.decision("PreToolUse", approved, FEEDBACK.get(outcome) or declined(pending))

    def answer_pending(self, data, state, outcome):
        """Round two: release only for the exact, live, unanswered two-step approval of this same call."""
        with self.store.transaction():
            self.bind(data)
            pending = self.store.pending(self.session)
            if (
                not pending
                or not pending.get("two_step")
                or not isinstance(state, str)
                or pending["id"] != state
                or pending.get("binding") != binding_for(data)
            ):
                return self.decision("PreToolUse", False, "Pending action was canceled or replaced; no tool released.")
            if self.policy().version != pending["policy"]:
                self.cancel_pending(CancelReason.POLICY_CHANGED)
                return self.decision(
                    "PreToolUse",
                    False,
                    "Operator policy changed while awaiting approval; submit a new task. No tool released.",
                )
            if time.time() >= pending["deadline"]:
                self.cancel_pending(CancelReason.APPROVAL_DEADLINE)
                return self.decision(
                    "PreToolUse", False, "Firewall approval expired; submit a new task. No tool released."
                )
            if outcome not in OUTCOMES:
                self.activity("approval_unavailable", error="InvalidAnswer")
                outcome = "unavailable"
            return self.finish(pending, outcome)

    async def await_confirmation(self, expected):
        import asyncio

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
                        return self.decision(
                            "PreToolUse", False, "Pending action was canceled or replaced; no tool released."
                        )
                    if self.policy().version != pending["policy"]:
                        self.cancel_pending(CancelReason.POLICY_CHANGED)
                        return self.decision(
                            "PreToolUse",
                            False,
                            "Operator policy changed while awaiting approval; submit a new task. No tool released.",
                        )
                    if time.time() >= pending["deadline"]:
                        self.cancel_pending(CancelReason.APPROVAL_DEADLINE)
                        return self.decision(
                            "PreToolUse", False, "Firewall approval expired; submit a new task. No tool released."
                        )
                    if question.done():
                        try:
                            answer = question.result()
                            # Preserve existing callback callers using bools.
                            outcome = "approved" if answer is True else "denied" if answer is False else answer
                            if outcome not in ("approved", "approved_session", "denied", "dismissed"):
                                raise FirewallError("Invalid native approval outcome.")
                        except (Exception, asyncio.CancelledError) as exc:
                            outcome = "unavailable"
                            self.activity("approval_unavailable", error=type(exc).__name__)
                        return self.finish(pending, outcome)
                await asyncio.sleep(0.05)
        finally:
            question.cancel()
            await asyncio.gather(question, return_exceptions=True)


def load_config(path):
    config = loads(read_small(Path(path), label="Hook configuration"))
    if (
        not isinstance(config, dict)
        or config.get("version") != 1
        or any(
            not isinstance(config.get(k), str) or not config[k]
            for k in (
                "directory",
                "session",
                "workspace",
                *(() if config.get("supervisor_provider") == "none" else ("supervisor_url", "supervisor_model")),
            )
        )
        or config.get("harness", "codex") not in PROFILES
    ):
        raise FirewallError("Invalid operator hook configuration.")
    for key, maximum in (("approval_timeout", APPROVAL_LIMIT), ("review_timeout", REVIEW_TIMEOUT_SECONDS)):
        value = config.get(key, maximum)
        if key == "approval_timeout" and value is None:
            continue  # Wait until answered, bounded only by the native hook budget.
        if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= maximum:
            raise FirewallError("Hook deadline is outside the bounded supported range.")
    return config


CLEARED = "cleared.json"  # In the folder of a launch: the records it began after /clear, oldest first.


def cleared_records(directory) -> list[str]:
    """Record names a launch added because the user cleared the conversation; the last one is in use."""
    try:
        names = loads(read_small(Path(directory) / CLEARED, label="Record list"))["records"]
    except (FirewallError, KeyError, TypeError, ValueError):
        return []  # A new conversation then meets the old record, which refuses it.
    return [name for name in names if isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name)]


def follow(config):
    """The configuration of the record in use. The agent keeps calling with the one its launch began with."""
    names = cleared_records(config["directory"])
    if not names:
        return config
    folder = Path(config["directory"]).parent / names[-1]
    return {**config, "directory": str(folder), "session": names[-1], "launched_by": config["directory"]}


def after_clear(config, data):
    """/clear gives the conversation a new identity, and the agent forgets what was said. The firewall does the same:
    a new record under the same launch, with its rules and settings and what the user allowed until the agent closes.
    Only the agent's own notice of a cleared conversation starts one; any other unknown conversation is refused."""
    if data.get("hook_event_name") != "SessionStart" or data.get("source") != "clear":
        return config
    native = data.get("session_id")
    old = Store(Path(config["directory"]) / "sessions.sqlite3", timeout=2)
    try:
        with old.transaction():
            events = old.history(config["session"])
            bound = next((e["data"]["native_session"] for e in events if e["kind"] == "harness_binding"), None)
            if bound is None or bound == native:
                return config
            pending = old.pending(config["session"])
            if pending:
                reason = {"batch": pending["id"], "reason": CancelReason.SESSION_SWITCH}
                old.event(config["session"], "canceled", reason)
                old.set_pending(config["session"], None)
    finally:
        old.close()
    from .launching import save_manifest, write_private_json

    root = Path(config.get("launched_by") or config["directory"])
    name = f"{config['session'].split('_')[0]}_{uuid.uuid4().hex}"
    folder = root.parent / name
    folder.mkdir(mode=0o700)
    manifest = loads(read_small(root / "launch.json", label="Launch manifest"))
    save_manifest(folder, {**manifest, "session": name, "native_session": None, "launched_by": root.name})
    base = {key: value for key, value in config.items() if key != "launched_by"}
    write_private_json(folder / "hook-config.json", {**base, "directory": str(folder), "session": name})
    new = Store(folder / "sessions.sqlite3")
    try:
        new.select(name, create=True)
        with new.transaction():
            for event in events:
                if event["kind"] == session_rules.KIND and event["data"].get("launch") == config.get("launch"):
                    new.event(name, session_rules.KIND, event["data"])
    finally:
        new.close()
    write_private_json(root / CLEARED, {"records": [*cleared_records(root), name]})
    return follow({**base, "directory": str(root)})


def _expected(config, expected_event, data):
    """(profile, data) of an event that is the one this callback was configured for."""
    profile = profile_for(config)
    data = normalize(profile, data)
    if not isinstance(data, dict) or data.get("hook_event_name") != expected_event:
        raise FirewallError("Native hook event differs from the configured callback.")
    return profile, data


def _started(adapter, event, data):
    metadata = {key: data[key] for key in ("turn_id", "tool_name", "tool_use_id", "agent_id") if key in data}
    adapter.activity("started", event=event, **metadata)
    return metadata


def _finished(adapter, event, result, metadata):
    native = result.get("hookSpecificOutput", {})
    denied = (
        result.get("decision") == "block"
        or native.get("permissionDecision") == "deny"
        or native.get("decision", {}).get("behavior") == "deny"
    )
    adapter.activity("denied" if denied else "completed", event=event, **metadata)
    return result


def record_event(config, event, data):
    """One lifecycle event, from its arrival to its journal entries. No model, no network."""
    profile, data = _expected(config, event, data)
    config = after_clear(config, data)
    adapter, metadata = HookAdapter(config, profile=profile), {}
    try:
        metadata = _started(adapter, event, data)
        return _finished(adapter, event, adapter.record(data), metadata)
    except Exception as exc:
        adapter.activity(**refusal_record(event, exc, metadata))
        raise
    finally:
        adapter.close()


# event loop -> {configuration: reviewer}. The review server of a session checks every action in one loop, so the
# reviewer, its tokenizer and its connection are made once per session. What it knows about the model is confirmed
# again before every review; the session, the rules and the policy are read again for every action.
_REVIEWERS = weakref.WeakKeyDictionary()
_CHECKING = ContextVar("the adapter whose action is being checked")


def session_reviewer(config):
    if config.get("supervisor_provider") == "none":
        from ...reviewers.rules_only import RulesOnly

        return RulesOnly()
    import asyncio

    import httpx

    from ...reviewers.factory import create_reviewer
    from ...reviewers.http import DIRECT, safe_route

    async def response_seen(response):
        adapter = _CHECKING.get(None)
        if adapter is not None:
            route = safe_route(response.request.url.path)
            adapter.activity(
                "supervisor_http", method=response.request.method, path=route, status_code=response.status_code
            )

    reviewers = _REVIEWERS.setdefault(asyncio.get_running_loop(), {})
    key = dumps({name: value for name, value in config.items() if name not in ("directory", "session", "launched_by")})
    if key not in reviewers:
        # An online service is often asked again only after the agent has thought for a while.
        client = httpx.AsyncClient(mounts=DIRECT, limits=httpx.Limits(keepalive_expiry=60))
        client.event_hooks["response"] = [response_seen]
        reviewers[key] = create_reviewer(client, config)
    return reviewers[key]


async def callback(config, expected_event, data, *, confirm=None, two_step=False, answer=None):
    if expected_event != "PreToolUse":
        return record_event(config, expected_event, data)
    import asyncio

    profile, data = _expected(config, expected_event, data)
    reviewer = session_reviewer(config) if answer is None else None  # An answer needs no model.
    adapter = HookAdapter(config, reviewer, confirm, profile, two_step=two_step)
    checking, metadata = _CHECKING.set(adapter), {}
    try:
        metadata = _started(adapter, expected_event, data)
        # Only this review (an MCP tool hook) can wait for the user.
        result = await asyncio.wait_for(adapter.process(data, answer=answer), CALLBACK_LIMIT)
        if isinstance(result, InputRequired):
            adapter.activity("input_required", event=expected_event, **metadata)
            return result
        return _finished(adapter, expected_event, result, metadata)
    except Exception as exc:
        adapter.activity(**refusal_record(expected_event, exc, metadata))
        raise
    finally:
        _CHECKING.reset(checking)
        adapter.close()


def run_callback(args):
    """Command-hook entry point: one event JSON on stdin, one decision on stdout."""
    try:
        path = args.config or os.environ.get(HOOK_CONFIG_ENV)
        if not path:
            raise FirewallError("The launch did not name its hook configuration.")
        config = follow(load_config(path))
        raw = sys.stdin.buffer.read(MAX_BODY + 1)
        if len(raw) > MAX_BODY:
            raise FirewallError("Native hook input exceeded the body limit.")
        data = loads(raw)
        if args.event == "PreToolUse":
            import asyncio

            result = asyncio.run(callback(config, args.event, data))
        else:
            result = record_event(config, args.event, data)
    except Exception as exc:
        # A *handled* error is converted to a supported denial. An interpreter
        # crash/kill, missing executable, or native timeout is up to the
        # harness: Codex can fail open; Claude Code launches use onFailure block.
        reason = str(exc) if isinstance(exc, FirewallError) else type(exc).__name__
        result = decision(args.event, False, "Firewall technical refusal: " + reason)
    print(dumps(result), flush=True)
    return 0
