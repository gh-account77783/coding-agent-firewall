"""Compatibility exports for the Claude-owned supervisor context view."""

from .harnesses.claude_code.context import PROFILE, request_views, user_view

__all__ = ["PROFILE", "request_views", "user_view"]
