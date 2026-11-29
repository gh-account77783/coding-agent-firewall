"""Stdio MCP adapter for native hook review and in-terminal confirmation.

Uses the MIT-licensed MCP Python SDK (pinned in project dependencies). The MCP
server never executes tools; the native harness executes the original action.
"""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
import re

from mcp.server.fastmcp import Context, FastMCP

from .native_hooks import REVIEW_TOOL, callback, decision, load_config, profile_for
from ...contracts import FirewallError, MAX_BODY, PASS_THRESHOLD, dumps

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


SUMMARY_LIMIT = 100
REASON_LIMIT = 120
FULL_ACTION_HINT = "Full action: coding-agent-firewall claude hooks pending"


def _printable(text):
    """Escape control characters only, so paths keep their real backslashes."""
    return "".join(c if c.isprintable() or c == " " else c.encode("unicode_escape").decode() for c in text)


def _clip(text, limit):
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + "..."


def action_summary(action, workspace=None):
    """(one line naming the tool and its key argument, whether that shows everything)."""
    arguments = action.get("arguments")
    detail, complete = None, False
    if isinstance(arguments, dict):
        for key in ("command", "cmd", "file_path", "filePath", "path", "url", "query", "prompt", "pattern"):
            if isinstance(arguments.get(key), str):
                detail = arguments[key]
                if key in ("file_path", "filePath", "path") and workspace:
                    # Display only: paths inside the workspace are shown relative.
                    try:
                        relative = Path(detail).relative_to(workspace)
                        detail = str(relative) if str(relative) != "." else detail
                    except ValueError:
                        pass
                # Complete only when this one argument is all the action carries
                # (Claude Code's Bash adds a free-text description).
                complete = set(arguments) <= {key, "description"}
                break
        if detail is not None and isinstance(arguments.get("content"), str):
            detail += f" ({len(arguments['content'])} characters of content)"
    text = dumps(arguments) if detail is None else _printable(detail)
    clipped = _clip(text, SUMMARY_LIMIT)
    return f"{action.get('name', 'tool')}: {clipped}", complete and clipped == " ".join(text.split())


def claude_message(saved, actions):
    """Exactly three lines: Claude Code shows only about three lines of a form
    message (the rest cannot be expanded) and cuts each at the terminal width.
    The full action stays in the journal and `claude hooks pending`."""
    summaries = [action_summary(action, saved.get("workspace")) for action in actions]
    review = saved.get("review_summary", "")
    score = re.search(r"PASS score: ([0-9.]+)", review)
    if "NOT REVIEWED" in review:
        verdict = "Your rule: always ask me (no model review)."
    else:
        verdict = "Reviewer: " + (saved.get("recommendation") or "unavailable")
        if score:
            verdict += f", score {float(score.group(1)):.2f} (runs on its own above {PASS_THRESHOLD:.2f})"
        if saved.get("reason"):
            verdict += ". " + _printable(_clip(str(saved["reason"]), REASON_LIMIT))
    choice = "Accept = run once. Decline or Esc = deny."
    if len(summaries) != 1 or not summaries[0][1]:
        choice += " " + FULL_ACTION_HINT
    return "\n".join(["Run " + "; ".join(text for text, _ in summaries) + "?", verdict, choice])


async def confirm_action(ctx, saved, harness="codex"):
    # Original wire envelopes stay in the journal; display each canonical action
    # once, including its entire arguments, rather than duplicating file bodies.
    actions = [{key: value for key, value in action.items() if key != "original"} for action in saved["actions"]]
    if harness == "claude":
        message = claude_message(saved, actions)
        if len(message) > MAX_APPROVAL_TEXT:
            raise FirewallError("Exact action exceeds the native approval display limit; no action approved.")
        result = await ctx.session.elicit_form(message, ONE_STEP_SCHEMA, related_request_id=ctx.request_id)
        if result.action == "cancel":
            return "dismissed"
        if result.action == "decline":
            return "denied"
        if result.action == "accept" and not result.content:
            return "approved"
        raise FirewallError("Native approval returned an invalid answer; no action released.")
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
