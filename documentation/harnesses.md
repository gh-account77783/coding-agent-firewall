# Harness ownership

The package under `src/coding_agent_firewall_proxy/` has one rule matcher,
authoritative journal, compact-history projection, reviewer and token accountant.
Provider protocols and native client integrations have separate owners.

| Client | Owned under `harnesses/` | Active boundary |
| --- | --- | --- |
| Claude Code | `claude_code/` launcher and hook settings; `adapter.py`/`context.py` for the proxy route | Native tool hooks (fail closed, subagents covered) and one-step elicitation forms; the Anthropic Messages proxy remains for other clients |
| Codex | `codex/` launcher and lifecycle hook overrides | Native tool hooks and standard elicitation forms; installed CLI/login stay native |
| OpenCode | `opencode/` launcher, server/TUI plugins and reviewer bridge | V2 native before-tool hooks (2.2.5 reference) and native question forms; full TUI by default, optional `mini` |
| Shared | `components/`: native hook adapter, MCP approval server, hook session catalog/CLI, launch helpers, text helpers and locks | Exact action contracts, rules, persistence, model review and token accounting |

The generic API proxy continues to support Anthropic Messages, Chat Completions
and Responses JSON/SSE. Native Codex/OpenCode launchers do not intercept subscription
or coding-provider HTTP traffic. Their old integration snapshots were removed from the repository; earlier versions remain in the Git history. Requests identifying the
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
Subagents are covered for Claude Code launched with `coding-agent-firewall claude`:
each subagent tool call reaches the same hook. Elsewhere they are not supported yet:
delegated calls are denied (Codex, OpenCode) or need approval (the HTTP proxy).
Launchers and setup say so.
Proxy batches are atomic; native hook integrations gate individual tools and do
not undo earlier sibling actions. Native permissions remain enabled. These are
trusted-harness integrations, not system-wide interception or verified execution.

See [Claude Code usage](claude-code.md), [Codex usage](codex.md), [OpenCode usage](opencode.md),
[runtime constraints](../RUNTIME.md) and [security boundaries](../SECURITY.md).
