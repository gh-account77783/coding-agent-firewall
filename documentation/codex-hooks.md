# Native Codex hooks

Native hooks are now the default Codex integration. See the canonical
[setup, operator approval, resume and limitations guide](codex.md).

**Known limitation:** callback crashes, timeouts, malformed output or skipped
untrusted hooks can allow tool execution without firewall review. Keep native
permissions and sandboxing enabled. The former subscription gateway is retired and was removed from the repository; earlier versions remain in the Git history; it is not an active fallback.
