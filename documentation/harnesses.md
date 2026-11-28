# Harness ownership

The package under `src/coding_agent_firewall_proxy/` has one rule matcher,
authoritative journal, compact-history projection, reviewer and token accountant.
Provider protocols and native client integrations have separate owners.

| Client | Owned under `harnesses/` | Active boundary |
| --- | --- | --- |
| Claude Code | `claude_code/adapter.py` and `context.py` | Anthropic Messages proxy; known auxiliary-request and context handling |
| Codex | `codex/` launcher, lifecycle hooks and MCP approval adapter | Native tool hooks and standard elicitation forms; installed CLI/login stay native |
| OpenCode | `opencode/` launcher, server/TUI plugins and reviewer bridge | V2 native before-tool hooks (2.2.5 reference) and native question forms; full TUI by default, optional `mini` |
| Shared | `components/` text helpers/process locks and parent-package services | Exact action contracts, rules, persistence, model review and token accounting |

The generic API proxy continues to support Anthropic Messages, Chat Completions
and Responses JSON/SSE. Native Codex/OpenCode launchers do not intercept subscription
or coding-provider HTTP traffic. Their old integration snapshots are under
`legacy/`, outside active packaging and test discovery. Requests identifying the
retired OpenCode provider profile receive a migration refusal.

Compatibility exports retain one implementation. Native client quirks remain in
their client folder. The native adapters reuse `ReviewService`, `Policy`, `Store`,
the supervisor and common effect contracts; they do not copy the classifier.
Reviewer-specific Ollama capabilities live under `reviewers/`, alongside shared
parent-package services. Selected local/hosted reviewers reuse the
same rules, journal and human-approval paths; see [reviewer modes](reviewers.md).
OpenCode's verified V2 argument shapes are adapted only for effect lookup: native
identity and full arguments stay unchanged for rule matching, display and audit.

Use one supported conversation/launcher at a time within its configured scope.
Subagents are not supported yet: delegated agent calls are denied (Codex, OpenCode)
or need approval and may be refused (Claude Code). Launchers and setup say so.
Proxy batches are atomic; native hook integrations gate individual tools and do
not undo earlier sibling actions. Native permissions remain enabled. These are
trusted-harness integrations, not system-wide interception or verified execution.

See [Codex usage](codex.md), [OpenCode usage](opencode.md),
[runtime constraints](../RUNTIME.md) and [security boundaries](../SECURITY.md).
