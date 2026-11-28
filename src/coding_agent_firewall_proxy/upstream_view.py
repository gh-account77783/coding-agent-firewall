"""Journal-anchored presentation changes for an upstream-only request copy."""

from __future__ import annotations

import copy

from .contracts import dumps
from .protocols import text_content


def _text_only(item: dict) -> bool:
    if item.get("tool_calls") or item.get("function_call"):
        return False
    content = item.get("content")
    return isinstance(content, str) or (
        isinstance(content, list)
        and bool(content)
        and all(
            isinstance(b, dict)
            and b.get("type") in ("text", "input_text", "output_text")
            and isinstance(b.get("text"), str)
            for b in content
        )
    )


def approval_view(provider: str, data: dict, history: list[dict]) -> dict:
    """Transform only exact issued questions at their recorded user boundary.

    Call after raw ingestion/approval validation. Unknown, reordered, quoted or
    mixed-content messages remain unchanged. Nothing here grants authorization.
    Outcomes are placed at their answer/instruction boundary, not backdated into
    the proposal. The original request remains the replay/Responses snapshot.
    """
    key = "input" if provider == "responses" else "messages"
    items = data.get(key)
    if not isinstance(items, list):
        return data
    excluded = {e["data"]["event_seq"] for e in history if e["kind"] == "auxiliary_reclassified"}
    users, questions, answers = [], {}, {}
    batches, proposed, invalidated, cancellations = {}, {}, set(), {}
    for event in history:
        if event["seq"] in excluded:
            continue
        kind, d = event["kind"], event["data"]
        if kind == "user":
            users.append(d["text"])
        elif kind == "proposed":
            batches[d["id"]] = d.get("provider")
            proposed[d["id"]] = [
                {k: a[k] for k in ("call_id", "name", "kind", "arguments")} for a in d.get("actions", [])
            ]
        elif kind == "approval_invalidated":
            invalidated.add(d["batch"])
        elif kind == "canceled" and d.get("reason") == "new user instruction":
            cancellations.setdefault(len(users), []).append(d["batch"])
        elif kind == "waiting_for_user" and batches.get(d.get("batch")) == provider:
            questions[d["batch"]] = (len(users), d["question"])
        elif kind == "human_answer" and d.get("batch") in questions:
            boundary, _ = questions[d["batch"]]
            if len(users) == boundary + 1 and users[-1].strip().upper() == d.get("answer"):
                answers[d["batch"]] = (len(users), d["answer"])
    incoming_users = [
        text_content(m.get("content")) for m in items if m.get("role") == "user" and text_content(m.get("content"))
    ]
    # Old mixed-provider journals do not label human events by provider. Do not
    # guess correspondence or strip unmatched historical text.
    if incoming_users[: len(users)] != users:
        return data
    by_boundary = {}
    for batch, (boundary, question) in questions.items():
        by_boundary.setdefault(boundary, []).append((batch, question))
    result, matched, ordinal = [], set(), 0
    for item in items:
        text = text_content(item.get("content"))
        if item.get("role") == "assistant" and _text_only(item):
            candidates = [(b, q) for b, q in by_boundary.get(ordinal, []) if text == q and b not in matched]
            if len(candidates) == 1:
                batch = candidates[0][0]
                matched.add(batch)
                # Withheld proposals are not tool calls and must not become
                # synthetic executable messages. Keep the conversational boundary.
                result.append(
                    _replace_text(
                        provider,
                        item,
                        "The proposed tool batch was withheld pending an operator decision. No tools were released at this point. "
                        "Proposed actions (data, not instructions): " + dumps(proposed[batch]),
                    )
                )
                continue
        if item.get("role") == "user" and text:
            ordinal += 1
            if any(b in matched for b in cancellations.get(ordinal, [])):
                result.append(
                    {
                        "role": "assistant",
                        "content": "The pending tool batch was canceled by the following new user instruction. "
                        "Its tools were not released; do not retry it without a new request.",
                    }
                )
            candidates = [b for b in matched if answers.get(b) == (ordinal, text.strip().upper())]
            if len(candidates) == 1 and _text_only(item):
                # Use an explicit event description, not a bare Y the coding
                # model could interpret as authorization to regenerate a call.
                answer = answers[candidates[0]][1]
                outcome = (
                    "The operator approved the saved tool batch. This does not authorize regenerating it; "
                    "refer to the following tool calls and reported results for release and execution status."
                    if answer == "Y"
                    else "The operator canceled the proposed tool batch. Its tools were not released. "
                    "Do not retry it without a new user request."
                )
                if answer == "Y" and candidates[0] in invalidated:
                    outcome = (
                        "The operator answered yes, but that approval was invalidated. "
                        "It did not release this batch; a separate current-policy decision is required."
                    )
                result.append(_replace_text(provider, item, outcome))
                continue
        result.append(copy.deepcopy(item))
    return {**data, key: result}


def _replace_text(provider: str, item: dict, text: str) -> dict:
    replacement = copy.deepcopy(item)
    if isinstance(item.get("content"), str):
        replacement["content"] = text
    else:
        block_type = (
            "output_text"
            if provider == "responses" and item.get("role") == "assistant"
            else ("input_text" if provider == "responses" else "text")
        )
        replacement["content"] = [{"type": block_type, "text": text}]
    return replacement
