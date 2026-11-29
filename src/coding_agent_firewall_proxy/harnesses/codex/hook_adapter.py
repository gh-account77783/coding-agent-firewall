"""Codex native hooks. Explicit denials work; native hook failures can fail open.

The adapter itself is shared with Claude Code (components.native_hooks); this
module keeps the Codex names and the Codex event list.
"""

from ..components.native_hooks import (  # noqa: F401 - compatibility exports
    APPROVAL_LIMIT as APPROVAL_LIMIT,
    CALLBACK_LIMIT as CALLBACK_LIMIT,
    CODEX,
    HOOK_TIMEOUT as HOOK_TIMEOUT,
    HookAdapter as HookAdapter,
    action_for as action_for,
    approval_seconds as approval_seconds,
    decision as decision,
    policy_for as policy_for,
)

EVENTS = CODEX.events
