"""Checks for the pinned OpenCode provider boundary, without copying its SDK."""
from ...contracts import FirewallError


def applies(provider, headers):
    return provider == "openai" and bool(headers.get("x-opencode-session-id"))


def bind(store, session, headers):
    # Native metadata is a routing hint under the trusted-harness assumption,
    # not authentication. A child must never inherit the root's pending approval.
    if headers.get("x-opencode-parent-session-id") or headers.get("x-parent-session-id"):
        raise FirewallError("OpenCode child sessions are unsupported. Use one primary conversation.")
    store.bind_harness(session, "opencode", headers["x-opencode-session-id"])


def validate_actions(data, actions):
    # OpenCode's SDK can repair mis-cased names before execution. Review only
    # declared exact names so the reviewed and executed identities stay equal.
    declared = {tool["function"]["name"] for tool in data.get("tools", [])}
    if any(action.kind != "function" or action.name not in declared for action in actions):
        raise FirewallError("OpenCode returned an undeclared or mis-cased tool name; no tools released.")
