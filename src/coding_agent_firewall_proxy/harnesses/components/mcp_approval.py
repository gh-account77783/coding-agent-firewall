"""Stdio MCP adapter for native hook review and in-terminal confirmation.

Uses the MIT-licensed MCP Python SDK (pinned in project dependencies). The MCP
server never executes tools; the native harness executes the original action.
"""

from __future__ import annotations

import argparse
import asyncio

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.request_state import RequestStateSecurity
from mcp_types import ElicitRequest, ElicitRequestFormParams, ElicitResult, InputRequiredResult
from mcp_types.version import MODERN_PROTOCOL_VERSIONS

from .approval_text import action_summary as action_summary, form_details, headline
from .native_hooks import (
    APPROVAL_LIMIT,
    REVIEW_TOOL,
    InputRequired,
    callback,
    decision,
    load_config,
    profile_for,
)
from ...contracts import FirewallError, MAX_BODY, dumps

# Codex 0.166 rejects additional top-level fields (notably the Pydantic helper's
# `title`) in the standard MCP form schema. Use the supported subset directly.
# Keep this schema non-empty and send no approval `_meta`: Codex auto-review only
# takes over empty-schema forms tagged request_type=approval_request, so this
# form always reaches the human even with approvals_reviewer="auto_review".
CONFIRMATION_SCHEMA = {
    "type": "object",
    "properties": {"decision": {"type": "string", "title": "Run this action once?", "enum": ["Deny", "Approve once"]}},
    "required": ["decision"],
}
SESSION_ANSWER = "Approve every time in this session"
SESSION_SCHEMA = {
    "type": "object",
    "properties": {
        "decision": {
            "type": "string",
            "title": "Run this action?",
            "enum": ["Deny", "Approve once", SESSION_ANSWER],
        }
    },
    "required": ["decision"],
}
# Claude Code: one step. Accept releases the action once; Decline or Esc does not.
ONE_STEP_SCHEMA = {"type": "object", "properties": {}}
# The same with a switch, which starts at No: Enter twice still runs the action once.
ONE_STEP_SESSION_SCHEMA = {
    "type": "object",
    "properties": {"session": {"type": "boolean", "title": "Every time in this session", "default": False}},
}
MAX_APPROVAL_TEXT = 64_000
CHOICES = {
    "codex": "Approve once = run it this one time. Deny or Esc = block it. Typing yes in the chat does nothing.",
    "claude": "Accept = run once. Decline or Esc = deny.",
}
SESSION_CHOICES = {
    "codex": "Approve once = run it this one time. Every time = also run exactly this again without asking, until you "
    "close Codex. Deny or Esc = block it. Typing yes in the chat does nothing.",
    "claude": "Accept = run once, or every time if you switch that on. Decline = deny.",
}
# Replaces the choices where the form cannot show everything; the whole line fits 80 columns.
FULL_ACTION_HINT = "Accept = run it. Full action: coding-agent-firewall pending"
# Claude Code cuts a form line at the terminal width; a longer first line counts as not completely shown.
CLAUDE_LINE = 70
# Codex shows only as many lines of a form as fit its window and does not scroll to the rest.
CODEX_HINT = "If the end is not visible here, read all of it first: coding-agent-firewall pending"


def choices(saved, harness):
    return (SESSION_CHOICES if saved.get("session_choice") is True else CHOICES)[harness]


def claude_message(saved, actions):
    """Exactly three lines: Claude Code shows only about three lines of a form
    message (the rest cannot be expanded) and cuts each at the terminal width.
    The full action stays in the journal and `pending`."""
    lines, complete = headline(saved, actions)
    complete = complete and len(lines[0]) <= CLAUDE_LINE
    return "\n".join([*lines, choices(saved, "claude") if complete else FULL_ACTION_HINT])


def codex_message(saved, actions):
    lines, complete = headline(saved, actions)
    return "\n".join(
        lines
        + ([] if complete else [CODEX_HINT])
        + [choices(saved, "codex"), "", form_details(saved, actions, complete)]
    )


INVALID_ANSWER = "Native approval returned an invalid answer; no action released."
FORM_KEY = "approval"  # the single input request of a two-step approval


def approval_message(saved, harness):
    """The form text and schema; the same for a direct form and a two-step approval."""
    # Original wire envelopes stay in the journal; display each canonical action
    # once, including its entire arguments, rather than duplicating file bodies.
    actions = [{key: value for key, value in action.items() if key != "original"} for action in saved["actions"]]
    message = (claude_message if harness == "claude" else codex_message)(saved, actions)
    if len(message) > MAX_APPROVAL_TEXT:
        raise FirewallError("Exact action exceeds the native approval display limit; no action approved.")
    if saved.get("session_choice") is True:
        return message, ONE_STEP_SESSION_SCHEMA if harness == "claude" else SESSION_SCHEMA
    return message, ONE_STEP_SCHEMA if harness == "claude" else CONFIRMATION_SCHEMA


def interpret(harness, result):
    """Only an exact affirmative answer approves; anything unexpected is an error, never approval. Whether the
    question offered "every time in this session" is checked against the saved question."""
    if result.action == "cancel":
        return "dismissed"
    if harness == "claude":
        if result.action == "decline":
            return "denied"
        if result.action == "accept" and (not result.content or result.content == {"session": False}):
            return "approved"
        if result.action == "accept" and set(result.content) == {"session"} and result.content["session"] is True:
            return "approved_session"
        raise FirewallError(INVALID_ANSWER)
    if result.action == "decline" or result.content == {"decision": "Deny"}:
        return "denied"
    if result.action == "accept" and result.content == {"decision": "Approve once"}:
        return "approved"
    if result.action == "accept" and result.content == {"decision": SESSION_ANSWER}:
        return "approved_session"
    raise FirewallError(INVALID_ANSWER)


async def confirm_action(ctx, saved, harness="codex"):
    message, schema = approval_message(saved, harness)
    result = await ctx.session.elicit_form(message, schema, related_request_id=ctx.request_id)
    return interpret(harness, result)


def approval_form(saved, harness):
    message, schema = approval_message(saved, harness)
    return ElicitRequest(params=ElicitRequestFormParams(mode="form", message=message, requested_schema=schema))


def two_step_outcome(harness, responses):
    if (
        not isinstance(responses, dict)
        or set(responses) != {FORM_KEY}
        or not isinstance(responses[FORM_KEY], ElicitResult)
    ):
        raise FirewallError(INVALID_ANSWER)
    return interpret(harness, responses[FORM_KEY])


def hook_metadata(meta):
    """MCP 2 request `_meta` is a plain dict; anything else is refused."""
    if meta is None:
        return {}
    if not isinstance(meta, dict):
        raise FirewallError("The firewall MCP reviewer received malformed request metadata.")
    return dict(meta)


def check_origin(harness, metadata, event):
    """Only native hook-origin calls may affect the journal; returns the event to review.

    Codex supplies the executing thread as threadId metadata to hooks: the
    session for the main agent, the subagent's own thread inside a subagent.
    That thread is the subagent's identity (its agent_id): Codex skips an
    mcp_tool hook whose input template names a field the event lacks, so the
    template cannot carry agent_id (main-agent calls would go unreviewed).
    Ordinary model tool calls additionally carry callId/itemId; arguments cannot
    impersonate this metadata. Claude Code sends no such metadata: there the
    launcher hides this tool from the model (--disallowedTools) and the
    PreToolUse hook denies any model call to it, so only the hook can reach it.
    Both rely on the supported native harness, not arbitrary MCP clients.
    """
    if (
        not isinstance(event, dict)
        or event.get("hook_event_name") != "PreToolUse"
        or any(metadata.get(k) is not None for k in ("callId", "itemId"))
    ):
        raise FirewallError("The firewall MCP reviewer is reserved for native hook events.")
    if harness != "codex":
        return event
    thread, session = metadata.get("threadId"), event.get("session_id")
    if not isinstance(thread, str) or not thread or not isinstance(session, str) or not session:
        raise FirewallError("The firewall MCP reviewer is reserved for native hook events.")
    event = {key: value for key, value in event.items() if key not in ("agent_id", "agent_type")}
    return event if thread == session else {**event, "agent_id": thread}


async def review_event(config, event, ctx):
    """Check the hook origin, then review; see check_origin."""
    harness = profile_for(config).name
    try:
        event = check_origin(harness, hook_metadata(ctx.request_context.meta), event)
        if len(dumps(event).encode()) > MAX_BODY:
            raise FirewallError("Native hook input exceeded the body limit.")
        if ctx.protocol_version not in MODERN_PROTOCOL_VERSIONS:
            return await callback(
                config, "PreToolUse", event, confirm=lambda saved: confirm_action(ctx, saved, harness)
            )
        # 2026-07-28: no server-to-client request mid-call. Round one saves the
        # approval and returns the form; round two carries the human's answer.
        if ctx.input_responses is None and ctx.request_state is None:
            result = await callback(config, "PreToolUse", event, two_step=True)
            if isinstance(result, InputRequired):
                try:
                    form = approval_form(result.saved, harness)
                except Exception:
                    # Nobody can answer a question that is never shown, and later actions would wait for it.
                    await callback(config, "PreToolUse", event, answer=(result.saved["id"], "unavailable"))
                    raise
                return InputRequiredResult(
                    input_requests={FORM_KEY: form},
                    request_state=result.saved["id"],
                )
            return result
        try:
            outcome = two_step_outcome(harness, ctx.input_responses)
        except FirewallError:
            outcome = "invalid"
        return await callback(config, "PreToolUse", event, answer=(ctx.request_state, outcome))
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        reason = str(exc) if isinstance(exc, FirewallError) else type(exc).__name__
        return decision("PreToolUse", False, "Firewall technical refusal: " + reason)


def create_server(config):
    # The request state of a two-step approval is sealed (AES-GCM, process-local key);
    # the firewall's own approval deadline is checked again when the answer arrives.
    server = MCPServer(
        "Coding Agent Firewall",
        log_level="WARNING",
        request_state_security=RequestStateSecurity.ephemeral(ttl=APPROVAL_LIMIT),
    )

    @server.tool(
        name=REVIEW_TOOL, description="Internal native hook reviewer. Do not call this tool from the coding model."
    )
    async def review(event: dict, ctx: Context):
        result = await review_event(config, event, ctx)
        return result if isinstance(result, InputRequiredResult) else dumps(result)

    return server


def main(argv=None):
    parser = argparse.ArgumentParser(description="Internal stdio MCP hook reviewer")
    parser.add_argument("--config", required=True)
    args = parser.parse_args(argv)
    create_server(load_config(args.config)).run(transport="stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
