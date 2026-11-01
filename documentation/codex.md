# Codex through the firewall

Use the separate provider/profile example in
[`harnesses/codex/config.example.toml`](../src/coding_agent_firewall_proxy/harnesses/codex/config.example.toml).
Merge it deliberately into your configuration; do not overwrite other settings.
Start the proxy and a fresh firewall session before starting a new conversation.
The profile uses HTTP Responses. Keep Codex's native permissions enabled.

## Windows execution refusals

A proxy approval releases a proposal to Codex; it does not grant native sandbox
permission. Inspect the actual tool result, not only a successful CLI exit code.
For example, `CreateProcess ... rejected: blocked by policy` can occur after
the proxy has approved a harmless read.

Configure a supported Windows sandbox using the
[official Windows sandbox guide](https://learn.chatgpt.com/docs/windows/windows-sandbox).
Check the selected backend in Codex's sandbox log under
`CODEX_HOME/.sandbox/`. A restricted permission profile without an enabled backend
can be refused because Codex cannot enforce its boundary. Changing from
`read-only` to `workspace-write` does not supply a missing backend.

An isolated Codex 0.166.0 read-only trial on Windows successfully read a canary
file with `windows.sandbox = "unelevated"`. This legacy fallback has weaker
network isolation and is not appropriate for every permission profile; prefer
the supported backend appropriate to your system and managed requirements.
For an existing configuration that needs this fallback, the root setting is:

```toml
[windows]
sandbox = "unelevated"
```

This is an operator configuration choice, not a proxy default. Do not disable the
sandbox or use permission-bypass flags to make a test pass. If a sandbox launch
fails with `CreateRestrictedToken failed: 87` inside another restricted process,
test from a normal terminal while retaining Codex's own sandbox. The same isolated
read-only fixture succeeded outside the enclosing test sandbox. This diagnoses
that environment; it does not certify all Windows configurations or native CLI
lifecycle flows. Share only sanitized logs, never `.sandbox-secrets`.
