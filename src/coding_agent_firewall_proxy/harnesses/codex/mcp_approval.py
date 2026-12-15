"""Codex entry point for the shared native-hook MCP approval server."""

from ..components.mcp_approval import (  # noqa: F401 - compatibility exports
    CONFIRMATION_SCHEMA as CONFIRMATION_SCHEMA,
    MAX_APPROVAL_TEXT as MAX_APPROVAL_TEXT,
    check_origin as check_origin,
    confirm_action as confirm_action,
    create_server as create_server,
    main as main,
    review_event as review_event,
)

if __name__ == "__main__":
    raise SystemExit(main())
