# Harness ownership

The package under `src/coding_agent_firewall_proxy/` has one firewall runtime, rule matcher, journal, supervisor,
token accountant and approval projection. API protocols remain reusable across
clients: Anthropic Messages, Chat Completions and Responses are not client names.

| Native client | Owned under `harnesses/` | Shared provider path |
| --- | --- | --- |
| Claude Code | `claude_code/adapter.py`: known auxiliary prompts/system envelopes; `context.py`: supervisor-only user-context projection | Anthropic Messages |
| Codex | `codex/config.example.toml`: separate native provider/profile example; no copied Responses parser | Responses HTTP JSON/SSE |
| OpenCode | `opencode/adapter.py`: exact declared-tool checks, native root/child routing | Chat Completions JSON/SSE |
| Common | `components/messages.py`: visible-text extraction/cache envelopes | Rules, approvals, persistence and model review in the parent package |

Old `claude_context` imports and native helper names exported by `protocols` are
thin compatibility exports with a single implementation. Routing headers rely on
the prototype's trusted-harness assumption and do not authenticate a human.

Codex's packaged TOML is a configuration example, not evidence of native CLI
acceptance. Its real upstream must support Responses, independently of support
for Chat Completions. Choose the actual coding-model ID and retain Codex native
permissions. Do not overwrite owner configuration or share a selected firewall
conversation between clients. Native Codex validation remains a release task.

See [OpenCode usage](opencode.md) and [runtime constraints](../RUNTIME.md).
