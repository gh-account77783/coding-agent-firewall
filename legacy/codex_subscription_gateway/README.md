# Retired Codex subscription gateway

Retired on 2026-11-02 when the maintainer accepted native hooks as the default
Codex integration, including their documented failure behavior.

This directory preserves the earlier HTTP-interception launcher, transport,
gateway process, outer Code Mode effect contract, provider example, tests and
usage documentation. It is historical reference, not an active fallback. The
current CLI cannot select it, it is outside the Python package, and its tests
are no longer part of the active suite.

These archived modules retain their original imports. They are not a standalone
application against the current shared runtime, whose subscription-specific
branches and routes were removed. For the complete pre-retirement implementation,
inspect commit `8502280` in an isolated checkout; do not copy archived modules into
the installed package or overwrite current user settings.

Existing private gateway journals were not moved, rebuilt or converted. Start a
new native-hook conversation rather than resuming one through a different
enforcement path. No credentials, session records or acceptance logs are included
in this archive.

The current [Codex guide](../../documentation/codex.md) documents native hooks and
their known limitation: callback crashes, timeouts, malformed output or skipped
untrusted hooks can allow execution without firewall review. Native permissions
and sandboxing still apply. This limitation was accepted, not repaired.
