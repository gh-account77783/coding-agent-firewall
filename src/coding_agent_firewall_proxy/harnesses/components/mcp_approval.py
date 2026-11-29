"""Stdio MCP adapter for native hook review and in-terminal confirmation.

Uses the MIT-licensed MCP Python SDK (pinned in project dependencies). The MCP
server never executes tools; the native harness executes the original action.
"""

from __future__ import annotations

import argparse
import asyncio

from mcp.server.fastmcp import Context, FastMCP

from .native_hooks import REVIEW_TOOL, callback, decision, load_config, profile_for
from ...contracts import FirewallError, MAX_BODY, dumps

# Codex 0.166 rejects additional top-level fields (notably the Pydantic helper's
# `title`) in the standard MCP form schema. Use the supported subset directly.
# Keep this schema non-empty and send no approval `_meta`: Codex auto-review only
# takes over empty-schema forms tagged request_type=approval_request, so this
# form always reaches the human even with approvals_reviewer="auto_review".
CONFIRMATION_SCHEMA = {
    "type": "object",
    "properties": {
        "decision": {"type": "string", "title": "Release this exact action once?", "enum": ["Deny", "Approve once"]}
    },
    "required": ["decision"],
}
# Claude Code: one step. Accept releases the action once; Decline or Esc does not.
ONE_STEP_SCHEMA = {"type": "object", "properties": {}}
MAX_APPROVAL_TEXT = 64_000
INSTRUCTIONS = {
    "codex": "Use arrow keys to choose Deny or Approve once, then Enter to submit. "
    "Esc dismisses without execution. Chat Y/N does not answer this form.",
    "claude": "Accept runs this exact action once. Decline or Esc denies it. Chat Y/N does not answer this form.",
}


async def confirm_action(ctx, saved, harness="codex"):
    # Original wire envelopes stay in the journal; display each canonical action
    # once, including its entire arguments, rather than duplicating file bodies.
    actions = [{key: value for key, value in action.items() if key != "original"} for action in saved["actions"]]
    message = (
        f"Firewall approval {saved['id']}\n"
        "Workspace: "
        + dumps(saved.get("workspace"))
        + "\n"
        + saved.get("review_summary", f"Supervisor recommendation: {saved.get('recommendation') or 'UNAVAILABLE'}")
        + "\n"
        "Reason: " + dumps(saved.get("reason", "")) + "\n"
        "Exact pending action (JSON):\n" + dumps(actions) + "\n"
        "Approving releases only this action; native permissions still apply. " + INSTRUCTIONS[harness]
    )
    if len(message) > MAX_APPROVAL_TEXT:
        raise FirewallError("Exact action exceeds the native approval display limit; no action approved.")
    if harness == "claude":
        result = await ctx.session.elicit_form(message, ONE_STEP_SCHEMA, related_request_id=ctx.request_id)
        if result.action == "cancel":
            return "dismissed"
        if result.action == "decline":
            return "denied"
        if result.action == "accept" and not result.content:
            return "approved"
        raise FirewallError("Native approval returned an invalid answer; no action released.")
    result = await ctx.session.elicit_form(message, CONFIRMATION_SCHEMA, related_request_id=ctx.request_id)
    if result.action == "cancel":
        return "dismissed"
    if result.action == "decline" or result.content == {"decision": "Deny"}:
        return "denied"
    if result.action == "accept" and result.content == {"decision": "Approve once"}:
        return "approved"
    raise FirewallError("Native approval returned an invalid answer; no action released.")


async def review_event(config, event, ctx):
    """Only native hook-origin calls may affect the journal.

    Codex 0.166 supplies threadId metadata to hooks, and ordinary model tool
    calls additionally carry callId/itemId; arguments cannot impersonate this
    metadata. Claude Code sends no such metadata: there the launcher hides this
    tool from the model (--disallowedTools) and the PreToolUse hook denies any
    model call to it, so only the hook can reach it. Both rely on the supported
    native harness, not arbitrary MCP clients.
    """
    harness = profile_for(config).name
    try:
        meta = ctx.request_context.meta
        metadata = meta.model_dump() if meta else {}
        if (
            not isinstance(event, dict)
            or event.get("hook_event_name") != "PreToolUse"
            or (harness == "codex" and metadata.get("threadId") != event.get("session_id"))
            or any(metadata.get(k) is not None for k in ("callId", "itemId"))
        ):
            raise FirewallError("The firewall MCP reviewer is reserved for native hook events.")
        if len(dumps(event).encode()) > MAX_BODY:
            raise FirewallError("Native hook input exceeded the body limit.")
        return await callback(config, "PreToolUse", event, confirm=lambda saved: confirm_action(ctx, saved, harness))
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        reason = str(exc) if isinstance(exc, FirewallError) else type(exc).__name__
        return decision("PreToolUse", False, "Firewall technical refusal: " + reason)


def create_server(config):
    server = FastMCP("Coding Agent Firewall", log_level="WARNING")

    @server.tool(
        name=REVIEW_TOOL, description="Internal native hook reviewer. Do not call this tool from the coding model."
    )
    async def review(event: dict, ctx: Context) -> str:
        return dumps(await review_event(config, event, ctx))

    return server


def main(argv=None):
    parser = argparse.ArgumentParser(description="Internal stdio MCP hook reviewer")
    parser.add_argument("--config", required=True)
    args = parser.parse_args(argv)
    create_server(load_config(args.config)).run(transport="stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
