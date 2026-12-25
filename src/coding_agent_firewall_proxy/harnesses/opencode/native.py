"""OpenCode V2 lifecycle adapter. The native harness owns execution and its UI."""

from __future__ import annotations

from functools import cached_property
import re
import time
import uuid
from pathlib import Path

from ..components import declined_deletions, session_rules, subagents
from ..components.approval_text import MINI_LINES, question, whole_action
from ..components.messages import (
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
    digest,
    dumps,
    fingerprint,
    loads,
    refusal_record,
)
from ...rules import Policy, matched_part, other_parts, read_small
from ...settings import FIELDS, atomic_write
from ...state import Store
from ...tool_effects import (
    AGENT_STOPPING_TOOLS,
    CODE_MODE,
    action_command,
    contract_for,
    delegation_contract,
    delegation_names,
    is_script,
    only_calls_tools,
    with_added_tools,
)

# The subagent tool starts a subagent in a child session; the plugin reports that session's
# prompt and tool calls under the root conversation, so each is checked like any other.
DELEGATION = delegation_names("opencode")
# Agent work outside this conversation that the firewall cannot follow (2.2.5 names the schedule tools
# schedule_create and so on), and the older task tool, whose child sessions were never verified.
UNGUARDED = re.compile(r"opencode|task|schedule(_\w+)?")


SETTINGS = "settings.json"


def session_directory(config, native_id):
    if not isinstance(native_id, str) or not native_id or len(native_id) > 256:
        raise FirewallError("Missing native OpenCode session identity.")
    return Path(config["directory"]) / "sessions" / digest(native_id)[:32]


def session_settings(config):
    """The operator settings of one launch, without what only concerns the launch itself."""
    return {key: config[key] for key in FIELDS if key in config}


def save_session_settings(config, native_id):
    """Every conversation keeps the settings it was started with; the workspace's launch file holds the last ones."""
    atomic_write(session_directory(config, native_id) / SETTINGS, dumps(session_settings(config)))


def load_session_settings(config, native_id):
    """The settings this conversation was last started with, or None for one from before 0.2.3."""
    path = session_directory(config, native_id) / SETTINGS
    if not path.is_file():
        return None
    data = loads(read_small(path, label="saved session settings"))
    if not isinstance(data, dict) or set(data) - set(FIELDS):
        raise FirewallError("The saved settings of this conversation are damaged. Start a new conversation.")
    return data


def action_for(event):
    action = Action(event.get("id"), event.get("tool"), "function", event.get("input"), {})
    action.validate()
    return action


def effect_for(action):
    # Preserve the native name/arguments used by deterministic rules and the UI.
    # Only the effect-contract lookup translates verified V2 invocation shapes.
    name, args = action.name, action.arguments
    aliases = {
        "shell": ("Bash", {**args, "command": args.get("command")}),
        "read": ("Read", {**args, "file_path": args.get("path")}),
        "write": ("Write", {**args, "file_path": args.get("path")}),
        "edit": (
            "Edit",
            {
                **args,
                "file_path": args.get("path"),
                "old_string": args.get("oldString"),
                "new_string": args.get("newString"),
            },
        ),
        "patch": ("apply_patch", args),
    }
    if name in DELEGATION:
        return delegation_contract(action, "opencode") or contract_for(action, {})
    if is_script(action):
        return dict(CODE_MODE)
    lookup = aliases.get(name)
    return contract_for(Action(action.call_id, lookup[0], "function", lookup[1], {}) if lookup else action, {})


def agent_of(event):
    """The subagent (child session) an event comes from, or None for the root conversation."""
    agent = event.get("agent")
    if agent is None:
        return None
    if not isinstance(agent, dict):
        raise FirewallError("Native subagent identity is malformed.")
    identity = subagents.identity(agent.get("id"))
    if identity is None:
        raise FirewallError("Native subagent identity is missing.")
    kind = agent.get("type")
    return {"id": identity, "type": kind[:256] if isinstance(kind, str) and kind else None}


class NativeAdapter:
    def __init__(self, config, native_id, supervisor=None):
        self.config, self.supervisor = config, supervisor
        self.directory = session_directory(config, native_id)
        self.session = "oc_" + digest(native_id)[:32]
        self.store = Store(self.directory / "sessions.sqlite3", timeout=2)
        if self.store.selected != self.session:
            save_session_settings(config, native_id)
            self.store.select(self.session, create=True)
        self.store.bind_harness(self.session, "opencode-native", native_id)

    @cached_property
    def reviewer(self):
        from ...reviewing import ReviewService  # Slow to load, and most events need no reviewer.

        return ReviewService(self.supervisor, self.store, self.policy)

    def close(self):
        self.store.close()

    def policy(self):
        return Policy.load(
            Path(self.config["rules"]) if self.config.get("rules") else None,
            Path(self.config["policy"]) if self.config.get("policy") else None,
            workspace=self.config["workspace"],
            cwd=self.config["workspace"],
            protect=(self.config["directory"],),
        )

    def latest(self):
        return next((e for e in reversed(self.store.history(self.session)) if e["kind"] == "user"), None)

    def cancel(self, reason):
        pending = self.store.pending(self.session)
        if pending:
            self.store.event(self.session, "canceled", {"batch": pending["id"], "reason": reason})
            self.store.set_pending(self.session, None)

    def valid_pending(self, event):
        pending = self.store.pending(self.session)
        user = self.latest()
        if (
            not pending
            or pending["id"] != event.get("batch")
            or pending["binding"] != digest(event.get("action"))
            or pending["submission"] != (user["seq"] if user else None)
        ):
            raise FirewallError("Firewall approval identity or current instruction changed; no action released.")
        if pending["policy"] != self.policy().version:
            raise FirewallError("Operator policy changed while awaiting approval; no action released.")
        if pending["deadline"] is not None and pending["deadline"] <= time.time():
            raise FirewallError("Firewall approval expired; no action released.")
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
                "delivery": "opencode_tool_before",
                "execution": "unknown",
            },
        )
        self.store.check_storage(self.session)

    async def process(self, event):
        return await self.review(event) if event.get("operation") == "review" else self.record(event)

    def record(self, event):
        """Every operation except a review: without a model and without waiting."""
        operation = event.get("operation")
        agent = agent_of(event)
        if operation == "subagent":
            # A child session's prompt was written by its parent agent: never an instruction.
            # The subagent may act only for the instruction its delegation was released under.
            if agent is None:
                raise FirewallError("Native subagent identity is missing.")
            with self.store.transaction():
                user = self.latest()
                refusal = subagents.record_start(
                    self.store, self.session, agent["id"], agent["type"], user["seq"] if user else None, DELEGATION
                )
            return {"effect": "deny", "reason": refusal} if refusal else {"effect": "allow"}
        if operation == "prompt" and agent is not None:
            raise FirewallError("A subagent prompt is not a user instruction.")
        if operation == "prompt":
            text, message = event.get("text"), event.get("messageID")
            if not isinstance(text, str) or not isinstance(message, str) or not message:
                raise FirewallError("Invalid native user submission.")
            if text.strip().upper() in {"Y", "N"}:
                return {
                    "effect": "deny",
                    "reason": "Chat Y/N does not approve a firewall action. Answer the native Firewall approval form instead.",
                }
            with self.store.transaction():
                prior = next(
                    (
                        e
                        for e in self.store.history(self.session)
                        if e["kind"] == "user" and e["data"].get("messageID") == message
                    ),
                    None,
                )
                if prior:
                    if prior["data"]["text"] != text:
                        raise FirewallError("Native user message identity was reused with different text.")
                    return {"effect": "allow"}
                self.cancel(CancelReason.NEW_SUBMISSION)
                self.store.event(
                    self.session, "user", {"text": text, "messageID": message, "provider": "opencode-native"}
                )
                self.store.check_storage(self.session)
            return {"effect": "allow"}
        if operation in {"check", "answer"}:
            try:
                with self.store.transaction():
                    pending = self.valid_pending(event)
                    if operation == "check":
                        return {"effect": "ask"}
                    for_session = event.get("reply") == "session" and pending.get("session_choice") is True
                    approved = for_session or event.get("reply") == "once"
                    self.store.set_pending(self.session, None)
                    self.store.event(
                        self.session,
                        "human_answer",
                        {
                            "batch": pending["id"],
                            "answer": "Y" if approved else "N",
                            "transport": "opencode_native_question",
                            **({"scope": "session"} if for_session else {}),
                        },
                    )
                    if for_session:
                        action, folder = Action(**pending["actions"][0]), self.config["workspace"]
                        launch = self.config.get("nonce")
                        session_rules.remember(self.store, self.session, pending, action, folder, launch)
                    if approved:
                        self.release(pending, "human")
                    else:
                        self.store.event(
                            self.session, "canceled", {"batch": pending["id"], "reason": "native approval declined"}
                        )
                    return {
                        "effect": "allow" if approved else "deny",
                        "reason": "You allowed this exact action for the rest of this session."
                        if for_session
                        else "You approved this exact action once; native permissions still apply."
                        if approved
                        else declined(pending),
                    }
            except FirewallError as error:
                # The failed validation transaction rolled back. Persist the
                # cancellation separately, so expired approvals cannot linger.
                with self.store.transaction():
                    pending = self.store.pending(self.session)
                    if pending and pending["id"] == event.get("batch"):
                        self.cancel(str(error))
                raise
        if operation == "cancel":
            reasons = {
                "dismissed": "The user dismissed the approval form. The action was not executed. Do not retry it "
                "unless the user asks.",
                "expired": "Firewall approval expired. No action was executed.",
                "unavailable": "Native approval failed or disconnected. No action was executed.",
                "invalid": "Native approval returned an invalid answer. No action was executed.",
            }
            reason = reasons.get(event.get("cause"), reasons["unavailable"])
            with self.store.transaction():
                pending = self.store.pending(self.session)
                if pending and pending["id"] == event.get("batch"):
                    self.cancel(reason)
            return {"effect": "deny", "reason": reason}
        if operation == "result":
            action = action_for(event)
            released = action.record() in self.store.released(self.session, action.call_id)
            content_hash, size = fingerprint(event.get("result"))
            self.store.event(
                self.session,
                "result" if released else "unmatched_result",
                {
                    "call_id": action.call_id,
                    "content_hash": content_hash,
                    "metadata": {
                        "reported_by": "opencode_execute_after",
                        "execution": event.get("status"),
                        "success": "unknown",
                        "bytes": size,
                    },
                },
            )
            self.store.check_storage(self.session)
            return {"effect": "allow"}
        raise FirewallError("Unsupported native OpenCode event.")

    def refused(self, event, error):
        """A proposed action that a failure stopped, for the end count and the live view."""
        call = {"tool_name": event.get("tool"), "tool_use_id": event.get("id")}
        call = {name: value[:256] for name, value in call.items() if isinstance(value, str)}
        self.store.event(self.session, "hook_activity", refusal_record("PreToolUse", error, call))

    async def review(self, event):
        """Check a proposed action: rules first, then, when they do not decide, the model or the user."""
        while True:
            result, proposal = self.propose(event)
            result = result if proposal is None else await self.judge(event, proposal)
            if result is not None:
                return result
            # The work of a subagent goes on after a new message, so its action is checked again, now with that message.

    def propose(self, event):
        """Record the action and let the rules decide it: (result, None), or (None, what judge() needs)."""
        agent = agent_of(event)
        action = action_for(event)
        with self.store.transaction():
            user = self.latest()
            if not user:
                raise FirewallError("No user instruction recorded. Submit a new task after enabling the firewall.")
            if self.store.pending(self.session):
                # A plugin lease serializes tools; leftover pending means a prior
                # process ended. Never transfer its human decision to this call.
                self.cancel("orphaned native callback")
            if self.store.released(self.session, action.call_id):
                raise FirewallError("Native call ID was already released; replay denied.")
            policy = self.policy()
            outcome, rule = policy.explain(action)
            source, launch = "rules", self.config.get("nonce")
            offered = session_rules.offered(action, outcome, launch)
            folder = self.config["workspace"]
            if offered and session_rules.allows(self.store, self.session, action, folder, policy.version, launch):
                outcome, source = "ALLOW", "session"
            elif outcome == "REVIEW" and only_calls_tools(action):
                outcome, source = "ALLOW", "script"  # Each tool it calls comes here as an action of its own.
            task = None
            if agent is not None:
                task = subagents.earlier_task(self.store, self.session, agent["id"], user["seq"], "opencode")
            if task is not None and outcome == "ALLOW" and source != "script" and not subagents.only_looks(action):
                outcome = "REVIEW"  # A newer message may have ended this work, which only a check can see.
            again = []
            if outcome == "REVIEW":
                again = declined_deletions.come_back(self.store, self.session, action, folder, user["seq"])
                outcome, offered = ("CONFIRM", False) if again else (outcome, offered)
            batch = {
                "id": uuid.uuid4().hex,
                "actions": [action.record()],
                "rule_outcomes": [outcome],
                "policy": policy.version,
                "provider": "opencode-native",
                "submission": user["seq"],
            }
            if agent is not None:
                batch.update({"agent_id": agent["id"], **({"agent_type": agent["type"]} if agent["type"] else {})})
            self.store.event(self.session, "proposed", batch)
            reason, told, named = None, None, {}
            if outcome in ("DENY", "CONFIRM") and not again:
                from ...permission_packs import instead_of, rule_name

                named, part = {"rule": rule_name(rule)}, matched_part(rule, action)[:200]
            if outcome == "DENY":
                reason, told = "Deterministic DENY", blocked_by_rule(named["rule"], part, instead_of(rule))
            elif UNGUARDED.fullmatch(action.name):
                reason = UNGUARDED_AGENT_DENIAL
            elif agent is not None and not subagents.report_only(action):
                stops = action.name in AGENT_STOPPING_TOOLS
                reason = subagents.check_call(
                    self.store, self.session, agent["id"], user["seq"], "opencode", stops=stops
                )
            if reason:
                record = {"batch": batch["id"], "reason": reason, **(named if told else {})}
                self.store.event(self.session, "denied", record)
                return {"effect": "deny", "reason": told or reason}, None
        if outcome == "ALLOW":
            return self.conclude(event, action, batch, None, source=source), None
        asked, checked = {}, outcome == "REVIEW"
        if again:
            checked = self.config.get("supervisor_provider") != "none"
            asked = {**asked_again(again), "checked": checked}
        elif outcome == "CONFIRM":
            asked = {"rule": asked_by_rule(named["rule"], part)}
            if other_parts(rule, action, self.config["workspace"]) != []:
                # A rule that asks about one part of a command says nothing about the rest, so the model reads that too.
                checked = self.config.get("supervisor_provider") != "none"
                asked.update(does_more=True, checked=checked, also=also_deletes(action_command(action)[0]))
        reviewed = {
            # Who proposed the action is for the journal and the form; the reviewer's input is unchanged.
            **{key: value for key, value in batch.items() if key not in ("agent_id", "agent_type")},
            "rule_outcomes": ["REVIEW"],
            "actions": [
                {
                    "call_id": action.call_id,
                    "name": action.name,
                    "kind": action.kind,
                    "arguments": action.arguments,
                    "effect_contract": with_added_tools(
                        effect_for(action), action, "opencode", self.config.get("supervisor_mcp_tools")
                    ),
                    "working_directory": self.config["workspace"],
                    **({} if task is None else {"background_work": task}),
                }
            ],
            "fixed_allow_call_ids": [],
        }
        # What the model reads about the session; a rule decides without it.
        history = self.store.supervisor_compact_history(self.session) if checked else []
        # The current proposal already has its explicit CURRENT_BATCH slot.
        history = [e for e in history if not (e.get("kind") == "action" and e.get("batch") == batch["id"])]
        reviewed = None if outcome == "CONFIRM" and not checked else reviewed
        return None, (action, batch, outcome, policy, history, reviewed, offered, asked)

    async def judge(self, event, proposal):
        action, batch, outcome, policy, history, reviewed, offered, asked = proposal
        review = await self.reviewer.judge(
            self.session,
            outcome,
            batch["id"],
            policy,
            history,
            reviewed,
            timeout=self.config.get("review_timeout", REVIEW_TIMEOUT_SECONDS),
        )
        return self.conclude(event, action, batch, review, offered=offered, asked=asked)

    def conclude(self, event, action, batch, review, *, source="rules", offered=False, asked=None):
        """Release the action or save the question for the user. ``review`` is None when no model had to decide;
        ``source`` then says what did. None: a newer message came, and a subagent's action must be checked again."""
        with self.store.transaction():
            if self.latest()["seq"] != batch["submission"]:
                reason = CancelReason.NEW_SUBMISSION_DURING_REVIEW
                self.store.event(self.session, "canceled", {"batch": batch["id"], "reason": reason})
                return None if batch.get("agent_id") else {"effect": "deny", "reason": NEWER_MESSAGE}
            if self.policy().version != batch["policy"]:
                raise FirewallError("The rules or the policy changed during the check; no action released.")
            if review is None or review.auto_pass:
                self.release(batch, source if review is None else "supervisor")
                return {"effect": "allow"}
            # OpenCode withholds the tool if its hook throws, so an unlimited
            # wait (approval_timeout None) cannot release a tool by timing out.
            from ...reviewing import approval_feedback

            timeout = self.config.get("approval_timeout")
            pending = {
                **batch,
                "binding": digest(event),
                "deadline": None if timeout is None else time.time() + timeout,
                "reason": review.confirmation_reason,
                "recommendation": review.recommendation,
                "session_choice": offered,
                **(asked or {}),
                **approval_feedback(review),
            }
            from ..components.launching import window_of

            window = window_of(self.config)
            if self.config.get("native_choice_forms") is False:
                window = (window[0], min(window[1], MINI_LINES))
            pending["question"], pending["session_choice"] = question(
                "opencode", {**pending, "workspace": self.config["workspace"]}, window
            )
            # Save the exact event: later approval must prove byte-equivalent JSON
            # identity, policy and latest submission. Never trust an upstream echo.
            self.store.set_pending(self.session, pending)
            self.store.event(self.session, "waiting_for_user", {"batch": batch["id"]})
            self.store.check_storage(self.session)
            return {
                "effect": "ask",
                "batch": batch["id"],
                "reason": review.confirmation_reason,
                "recommendation": review.recommendation,
                "deadline": pending["deadline"],
                "session_choice": pending["session_choice"],
                "parts": whole_action({**pending, "workspace": self.config["workspace"]}, window),
                "review_summary": pending["review_summary"],
                "question": pending["question"],
            }
