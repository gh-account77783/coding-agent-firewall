"""Serialized, atomic-batch enforcement. The proxy never executes a tool."""
from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import Response

from . import protocols
from .contracts import Action, FirewallError, MAX_BODY, Review, digest, dumps, validate_batch
from .rules import Policy
from .state import Store, state_path
from .supervisor import OllamaSupervisor, messages_for
from .tool_effects import review_batch
from .config import positive_float_from_env
from .harnesses.opencode import adapter as opencode
from .harnesses.claude_code import adapter as claude

logger = logging.getLogger("uvicorn.error.coding_agent_firewall_proxy")
IMITATION_NOTICE = ("Upstream response withheld: it imitated a firewall approval notice. "
                    "No tools were released by this response. This text is not an approval request. "
                    "Submit your actual task again; do not reply Y/N to this notice.")


class UpstreamRefusal(Exception):
    """Rollback an unfulfilled turn while preserving the upstream error response."""

    def __init__(self, response):
        self.response = response


class Firewall:
    def __init__(self, client, *, store=None, supervisor=None, rules_path=None, policy_path=None):
        self.client = client
        self.rules_path = rules_path
        self.policy_path = policy_path
        self.supervisor = supervisor
        self.lock = asyncio.Lock()
        self.claude_waiting = False
        self.subscription = None
        # Explicitly configured missing/invalid files fail startup; absent configuration
        # means the packaged empty rules, not permission to ignore a broken file.
        self.policy()
        self.store = store or Store(state_path())
        logger.info("Firewall journal: %s; selected session: %s",
                    self.store.db.execute("PRAGMA database_list").fetchone()[2], self.store.selected)

    @classmethod
    def from_environment(cls, client):
        def path(name):
            return Path(os.environ[name]) if os.getenv(name) else None
        return cls(client, rules_path=path("FIREWALL_RULES"), policy_path=path("FIREWALL_POLICY"),
                   supervisor=OllamaSupervisor(client, os.getenv("SUPERVISOR_URL", "http://127.0.0.1:11434"),
                                               os.getenv("SUPERVISOR_MODEL", "gemma4:e4b"),
                                               positive_float_from_env("SUPERVISOR_TIMEOUT_SECONDS", 120),
                                               calibration_path=path("SUPERVISOR_CALIBRATION")))

    def policy(self):
        return Policy.load(self.rules_path, self.policy_path)

    async def context_messages(self, session, policy, history, batch, *, stage="current batch"):
        prepare = getattr(self.supervisor, "context_counter", None)
        counter = await prepare() if prepare is not None else None
        return messages_for(session, policy, history, batch, counter=counter, stage=stage)

    @asynccontextmanager
    async def request_slot(self, request):
        # Claude can overlap auxiliary and main requests within ONE harness.
        # Admit at most one waiter, not concurrent inference or an unbounded queue.
        waiting = acquired = False
        if self.lock.locked():
            if not request.headers.get("x-claude-code-session-id") or self.claude_waiting:
                raise HTTPException(409, "Firewall is busy; concurrent harness requests are unsupported.")
            self.claude_waiting = waiting = True
        try:
            try:
                if waiting:
                    await asyncio.wait_for(self.lock.acquire(), 30)
                else:
                    # Uncontended acquire must not yield via wait_for: otherwise
                    # several arrivals can all observe unlocked and evade the cap.
                    await self.lock.acquire()
            except asyncio.TimeoutError as exc:
                raise HTTPException(409, "Firewall is busy; bounded Claude request wait expired.",
                                    headers={"Retry-After": "1"}) from exc
            acquired = True
            if waiting:
                self.claude_waiting = waiting = False
            yield
        finally:
            if waiting:
                self.claude_waiting = False
            if acquired:
                self.lock.release()

    async def handle(self, provider: str, request: Request) -> Response:
        from . import middleware as old
        try:
            async with self.request_slot(request):
                try:
                    data = await asyncio.wait_for(old._read_request_json(request), 30)
                except asyncio.TimeoutError as exc:
                    raise HTTPException(408, "Request body exceeded the 30-second read deadline.") from exc
                if provider != "responses":
                    old._validate_request(data, provider)
                else:
                    self.validate_responses_request(data)
                protocols.validate_tools(provider, data)
                if self.subscription is not None and self.subscription.is_guardian(data, request, self.store):
                    # Native approval review uses its own child thread. Preserve
                    # it without merging the review transcript into human history.
                    return await self.text_only(provider, data, request, label="Codex native approval review")
                if claude.is_auxiliary(provider, data, request.headers):
                    # Auxiliary inference shares Claude's session header but not
                    # its history. This lane never releases tools or changes state.
                    return await self.text_only(provider, data, request)
                with self.store.transaction():
                    response = await self.turn(provider, data, request)
                    self.store.check_storage(self.store.selected)
                pending = self.store.pending(self.store.selected)
                if pending:
                    # Emit only after commit: a rolled-back question is not pending.
                    # Keep private arguments/reasons out of the operator log.
                    logger.info("Pending approval in authoritative journal: session=%s batch=%s",
                                self.store.selected, pending["id"])
                return response
        except UpstreamRefusal as exc:
            return exc.response
        except FirewallError as exc:
            logger.warning("Firewall technical refusal: %s", exc)
            raise HTTPException(409, str(exc)) from exc
        except sqlite3.Error as exc:
            logger.error("Firewall journal unavailable (%s)", type(exc).__name__)
            raise HTTPException(503, "Authoritative journal unavailable; no tool calls released.") from exc
        except (old.UpstreamProtocolError, UnicodeError, KeyError, TypeError, RecursionError) as exc:
            # Report the raise site, not exception text derived from private or
            # attacker-controlled provider payloads.
            cause = exc.__cause__ or exc
            trace = cause.__traceback__
            while trace is not None and trace.tb_next is not None:
                trace = trace.tb_next
            location = (f"{Path(trace.tb_frame.f_code.co_filename).name}:{trace.tb_lineno}"
                        if trace is not None else "unknown")
            logger.warning("Firewall rejected an uninspectable protocol payload (%s; cause=%s; location=%s)",
                           type(exc).__name__, type(cause).__name__, location)
            return old._protocol_error_response("Anthropic" if provider == "anthropic" else "OpenAI")

    @staticmethod
    def text_only_claude_request(provider, data, request):
        """Compatibility delegate; native prompt recognition is Claude-owned."""
        return claude.is_auxiliary(provider, data, request.headers)

    async def text_only(self, provider, data, request, *, label="Claude auxiliary inference"):
        """Unjournaled auxiliary inference, not an alternative approval route."""
        if request.headers.get("x-firewall-session", self.store.selected) != self.store.selected:
            raise FirewallError("Request session is not the CLI-selected session. Select it explicitly first.")
        if data.get("mcp_servers"):
            raise FirewallError("Provider MCP connectors cannot enter the text-only auxiliary route.")
        messages = claude.conversation_tail(data.get("messages", []))
        if (messages and messages[-1].get("role") == "user"
                and protocols.text_content(messages[-1].get("content")).strip().upper() in ("Y", "N")):
            text = ("This text-only request cannot answer a pending firewall approval. "
                    "Reply in the original tool-enabled conversation. No tools were released."
                    if self.store.pending(self.store.selected) else
                    "No firewall approval is pending. Your Y/N was not forwarded to the coding model. "
                    "Submit the actual task instead.")
            return Response(protocols.render(provider, protocols.replacement(provider, data["model"], text=text),
                                             data.get("stream", False)),
                            media_type="text/event-stream" if data.get("stream", False) else "application/json")
        from . import middleware as old
        logger.info("%s: isolated from guarded session history", label)
        from .upstream_view import approval_view
        upstream_data = approval_view(provider, data, self.store.history(self.store.selected))
        try:
            raw, headers, status = await asyncio.wait_for(self.upstream(provider, upstream_data, request), old.UPSTREAM_TIMEOUT_SECONDS)
        except asyncio.TimeoutError as exc:
            raise HTTPException(504, "Upstream exceeded the total response deadline; no tool calls released.") from exc
        if status < 200 or status >= 300:
            return Response(raw, status_code=status, headers=headers)
        try:
            actions, document = protocols.extract(provider, raw, data.get("stream", False))
        except FirewallError as exc:
            raise old.UpstreamProtocolError("Invalid auxiliary response") from exc
        if actions:
            raise old.UpstreamProtocolError("Auxiliary response attempted to return tools")
        if protocols.imitates_approval(provider, document, raw):
            return Response(protocols.render(provider, protocols.replacement(provider, data["model"], text=IMITATION_NOTICE),
                                             data.get("stream", False)),
                            media_type="text/event-stream" if data.get("stream", False) else "application/json")
        return Response(raw, headers=headers)

    @staticmethod
    def validate_responses_request(data):
        if not isinstance(data.get("model"), str) or not data["model"].strip() or type(data.get("stream", False)) is not bool:
            raise FirewallError("Responses requires a model string and boolean stream.")
        items = data.get("input")
        if not isinstance(items, (str, list)) or (isinstance(items, list) and any(not isinstance(i, dict) for i in items)):
            raise FirewallError("Responses input must be text or an array of items.")
        if data.get("previous_response_id") is not None and not isinstance(data["previous_response_id"], str):
            raise FirewallError("previous_response_id must be a string.")
        if isinstance(items, list) and any(i.get("type") == "item_reference" for i in items):
            raise FirewallError("Server item references are unsupported; supply explicit input items.")

    async def turn(self, provider: str, data: dict, request: Request) -> Response:
        store, session, policy = self.store, self.store.selected, self.policy()
        if self.subscription is not None:
            self.subscription.bind(store, session, request)
        selected_header = request.headers.get("x-firewall-session")
        if selected_header is not None and selected_header != session:
            raise FirewallError("Request session is not the CLI-selected session. Select it explicitly first.")
        is_opencode = opencode.applies(provider, request.headers)
        if is_opencode:
            opencode.bind(store, session, request.headers)
        data = dict(data)
        if provider == "responses":
            items = data["input"]
            if isinstance(items, str):
                items = [{"role": "user", "content": items}]
            previous = data.pop("previous_response_id", None)
            data["input"] = (store.response_history(session, previous) if previous else []) + items
            data["store"] = False
        if provider == "anthropic" and request.headers.get("x-claude-code-session-id"):
            if store.reclassify_trailing_claude_suggestion(session):
                logger.info("Reclassified a trailing known Claude auxiliary event")
        history_before = store.history(session)
        if not history_before or next((e["data"].get("version") for e in reversed(history_before) if e["kind"] == "policy"), None) != policy.version:
            store.event(session, "policy", {"version": policy.version})
        legacy_result_fingerprints = {}
        projected = protocols.projection(provider, data, legacy_result_fingerprints=legacy_result_fingerprints)
        fresh = store.ingest(session, provider, projected, legacy_result_fingerprints=legacy_result_fingerprints)
        if provider == "anthropic" and request.headers.get("x-claude-code-session-id"):
            from .harnesses.claude_code.context import request_views
            store.filter_claude_context(session, projected, request_views(data))
        users = [item["text"] for item in fresh if item["kind"] == "user"]
        pending = store.pending(session)
        if not pending and users and users[-1].strip().upper() in ("Y", "N"):
            return self.reply(provider, data, session,
                              "No firewall approval is pending. Your Y/N was not forwarded to the coding model "
                              "and no tools were released. Submit the actual task instead.")
        if pending:
            if pending["provider"] != provider:
                raise FirewallError("Pending approval belongs to another harness protocol. Cancel it there or select another session.")
            if pending["binding"] != digest({"model": data["model"], "tools": data.get("tools", [])}):
                raise FirewallError("Model/tool definitions changed during approval. Send a new instruction with the original configuration or switch sessions.")
            answer = users[0].strip().upper() if len(users) == 1 else None
            if answer in ("Y", "N"):
                if not protocols.has_question(provider, data, pending["question"],
                                              claude=bool(request.headers.get("x-claude-code-session-id"))):
                    raise FirewallError("Y/N is not bound to the recorded firewall question. Include that assistant turn or start a new session.")
                store.event(session, "human_answer", {"batch": pending["id"], "answer": answer})
                store.set_pending(session, None)
                if answer == "N":
                    store.event(session, "canceled", {"batch": pending["id"], "reason": "human N"})
                    return self.reply(provider, data, session, "Canceled the saved tool batch. The firewall session remains active.")
                actions = [Action(**a) for a in pending["actions"]]
                if is_opencode:
                    opencode.validate_actions(data, actions)
                if provider == "responses":
                    canonical = [protocols.responses_action(a.original) for a in actions]
                    if canonical != actions:
                        store.event(session, "approval_invalidated", {"batch": pending["id"], "reason": "action identity changed"})
                        return await self.decide(provider, data, session, policy, canonical)
                if policy.version != pending["policy"]:
                    # An old Y cannot approve a changed policy. Re-route the same actions.
                    store.event(session, "approval_invalidated", {"batch": pending["id"], "reason": "policy changed"})
                    return await self.decide(provider, data, session, policy, actions)
                if any(policy.decide(a) == "DENY" for a in actions):
                    return self.reply(provider, data, session, "Denied by current deterministic rules. Chat approval cannot override DENY.")
                await self.context_messages(session, policy, store.supervisor_compact_history(session), {}, stage="human approval")
                self.release(session, pending["id"], actions, "human", policy)
                return self.reply(provider, data, session, actions=actions)
            if users:
                store.event(session, "canceled", {"batch": pending["id"], "reason": "new user instruction"})
                store.set_pending(session, None)
            else:
                if policy.version != pending["policy"]:
                    store.set_pending(session, None)
                    actions = [Action(**a) for a in pending["actions"]]
                    if provider == "responses":
                        actions = [protocols.responses_action(a.original) for a in actions]
                    return await self.decide(provider, data, session, policy, actions)
                return self.reply(provider, data, session, pending["question"])
        # Duplicate/replayed user input must not regenerate and release a consumed approval.
        request_hash = digest({"provider": provider, "data": data})
        last = store.db.execute("SELECT last_request FROM sessions WHERE id=?", (session,)).fetchone()[0]
        if request_hash == last or (not fresh and history_before):
            raise FirewallError("No fresh user submission or tool result; replay was not executed.")
        store.db.execute("UPDATE sessions SET last_request=? WHERE id=?", (request_hash, session))
        await self.context_messages(session, policy, store.supervisor_compact_history(session), {}, stage="before upstream")
        from .middleware import UPSTREAM_TIMEOUT_SECONDS
        from .upstream_view import approval_view
        upstream_data = approval_view(provider, data, store.history(session))
        try:
            raw, headers, status = await asyncio.wait_for(self.upstream(provider, upstream_data, request), UPSTREAM_TIMEOUT_SECONDS)
        except asyncio.TimeoutError as exc:
            raise HTTPException(504, "Upstream exceeded the total response deadline; no tool calls released.") from exc
        if status < 200 or status >= 300:
            # No successful provider output was accepted. Roll back ingestion,
            # replay marker and pending cancellation so an identical retry works.
            raise UpstreamRefusal(Response(raw, status_code=status, headers=headers))
        try:
            actions, document = protocols.extract(provider, raw, data.get("stream", False))
        except FirewallError as exc:
            from .middleware import UpstreamProtocolError
            raise UpstreamProtocolError("Invalid upstream response") from exc
        if protocols.imitates_approval(provider, document, raw):
            logger.warning("Withheld upstream imitation of a firewall approval notice")
            return self.reply(provider, data, session, IMITATION_NOTICE)
        if actions:
            if is_opencode:
                opencode.validate_actions(data, actions)
            return await self.decide(provider, data, session, self.policy(), actions, original=(raw, headers, document))
        if provider == "responses":
            return self.respond(provider, data, session, document)
        return Response(raw, headers=headers)

    async def decide(self, provider, data, session, policy, actions, original=None):
        validate_batch(actions)
        journal_history = self.store.supervisor_history(session)
        history = self.store.supervisor_compact_history(session)
        previous_ids = {a["call_id"] for e in journal_history if e["kind"] == "release_attempted" for a in e["data"]["actions"]}
        if any(a.call_id in previous_ids for a in actions):
            raise FirewallError("Provider reused an already released tool call ID.")
        batch_id = uuid.uuid4().hex
        outcomes = [policy.decide(a) for a in actions]
        batch = {"id": batch_id, "actions": [a.record() for a in actions], "rule_outcomes": outcomes,
                 "policy": policy.version, "provider": provider}
        self.store.event(session, "proposed", batch)
        review_input = review_batch(batch, provider, data, actions)
        messages = await self.context_messages(session, policy, history, review_input)
        if "DENY" in outcomes:
            self.store.event(session, "denied", {"batch": batch_id, "reason": "deterministic DENY"})
            return self.reply(provider, data, session, "The entire tool batch was withheld by a deterministic DENY rule. "
                              "Chat Y cannot override it; edit the operator rules to change this permission.\n" + self.action_text(actions))
        source = "rules"
        review = None
        review_call = None
        if "REVIEW" in outcomes:
            unknown_effects = any(a["effect_contract"]["capability"] == "unknown" for a in review_input["actions"])
            if unknown_effects:
                review = Review(None, "Human approval required: at least one REVIEW tool has unknown or ambiguous effects. A declaration or model score cannot establish its safety.")
                self.record_review(session, batch_id, review, source="effect_gate")
            else:
                try:
                    review, review_call = await asyncio.wait_for(
                        self.review_actions(session, policy, history, review_input, messages),
                        getattr(self.supervisor, "timeout", 120))
                except asyncio.TimeoutError:
                    review = Review(None, "Not reviewed: supervisor exceeded the total batch review deadline. The batch was not released.")
                    self.record_review(session, batch_id, review, source="supervisor")
            source = "supervisor"
        if self.policy().version != policy.version:
            raise FirewallError("Policy changed during review. No tools released; retry with a fresh instruction.")
        if review is None or review.auto_pass:
            self.release(session, batch_id, actions, source, policy)
            if original is not None:
                raw, headers, document = original
                if provider != "responses":
                    return Response(raw, headers=headers)
                return self.respond(provider, data, session, document)
            return self.reply(provider, data, session, actions=actions)
        # Escaped display prevents control characters in model reasons/tool args from
        # becoming terminal escapes. Raw arguments remain intact in saved actions.
        reason = dumps(review.reason)[1:-1]
        scope = ("Review of call " + dumps(review_call) + "; this question covers the entire batch.\n"
                 if review_call is not None else "")
        question = (f"Firewall approval {batch_id} (session {session}). No tools in this batch have been released.\n"
                    f"Supervisor recommendation: {review.recommendation or 'NOT REVIEWED'}. {reason}\n"
                    + scope + self.action_text(actions) + "\nReply with a new standalone Y to release this exact batch once, "
                    "or N to cancel. A different instruction cancels it.")
        self.store.set_pending(session, {**batch, "question": question,
                                        "binding": digest({"model": data["model"], "tools": data.get("tools", [])})})
        self.store.event(session, "waiting_for_user", {"batch": batch_id, "question": question})
        return self.reply(provider, data, session, question)

    def record_review(self, session, batch_id, review, *, source, call_id=None):
        self.store.event(session, "review", {"batch": batch_id, **review.record(), "source": source,
                                            **({"call_id": call_id} if call_id is not None else {}),
                                            "deployment": self.supervisor.deployment})

    async def review_actions(self, session, policy, history, batch, prepared_messages):
        """Judge each REVIEW call independently; never vote across a batch.

        Stop on the first escalation. Passing calls are not released here; the
        caller releases the original atomic batch only if every call auto-passes.
        Scores remain per-action label scores, never an invented batch probability.
        """
        review = None
        for action in batch["actions"]:
            if self.policy().version != policy.version:
                raise FirewallError("Policy changed during review. No tools released; retry with a fresh instruction.")
            messages = (prepared_messages if len(batch["actions"]) == 1 else
                        await self.context_messages(session, policy, history, {**batch, "actions": [action]},
                                                    stage="current action"))
            review = await self.supervisor.review(messages)
            self.record_review(session, batch["id"], review, source="supervisor", call_id=action["call_id"])
            if not review.auto_pass:
                return review, action["call_id"]
        return review, None

    @staticmethod
    def action_text(actions):
        return "\n".join(dumps({"id": a.call_id, "tool": a.name, "kind": a.kind, "arguments": a.arguments}) for a in actions)

    def release(self, session, batch_id, actions, source, policy):
        if self.policy().version != policy.version:
            raise FirewallError("Policy changed before release; no tools released.")
        self.store.event(session, "authorized", {"batch": batch_id, "source": source, "policy": policy.version})
        self.store.event(session, "release_attempted", {"batch": batch_id, "actions": [a.record() for a in actions],
                                                       "delivery": "unknown", "execution": "unknown"})

    def reply(self, provider, data, session, text="", actions=None):
        return self.respond(provider, data, session, protocols.replacement(provider, data["model"], text=text, actions=actions))

    def respond(self, provider, data, session, document):
        if provider == "responses":
            # Never forward a provider continuation ID that could reference withheld
            # calls. Only client-visible history is reconstructed by this proxy.
            document = {**document, "id": "resp_fw_" + uuid.uuid4().hex}
        body = protocols.render(provider, document, data.get("stream", False))
        if provider == "responses":
            self.store.save_response(session, document["id"], data["input"] + document["output"])
        return Response(body, media_type="text/event-stream" if data.get("stream", False) else "application/json")

    async def upstream(self, provider, data, request):
        from . import middleware as old
        if self.subscription is not None:
            if provider != "responses":
                raise FirewallError("Subscription gateway supports guarded Responses only.")
            return await self.subscription.responses(self.client, data, request, old.UPSTREAM_TIMEOUT_SECONDS)
        if old.MOCK_UPSTREAM:
            if provider == "responses":
                raise FirewallError("MOCK_UPSTREAM does not implement Responses; use an explicit test transport.")
            document = (old.get_mock_anthropic_response if provider == "anthropic" else old.get_mock_openai_response)(data["model"], data["messages"])
            return protocols.render(provider, document, data.get("stream", False)), {"content-type": "text/event-stream" if data.get("stream") else "application/json"}, 200
        path = {"anthropic": "/v1/messages", "openai": "/v1/chat/completions", "responses": "/v1/responses"}[provider]
        base = old.UPSTREAM_ANTHROPIC_URL if provider == "anthropic" else old.UPSTREAM_OPENAI_URL
        from .upstream_http import buffered_request
        return await buffered_request(self.client, "POST", old._join_provider_url(base, path), json=data,
                                      headers=old._request_headers(request, "anthropic" if provider == "anthropic" else "openai"),
                                      params=list(request.query_params.multi_items()), timeout=old.UPSTREAM_TIMEOUT_SECONDS, limit=MAX_BODY)
