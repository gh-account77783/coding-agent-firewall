"""Admission for the retired OpenCode provider-proxy profile."""

from ...contracts import FirewallError


def reject_retired_provider(headers):
    if headers.get("x-opencode-session-id") is not None:
        raise FirewallError(
            "The OpenCode provider-proxy profile is retired. Use coding-agent-firewall opencode with pinned OpenCode V2 native hooks."
        )
