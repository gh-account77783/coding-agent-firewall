# Codex through the firewall

An [experimental official-hooks pilot](codex-hooks.md) also exists. It inspects
supported nested tool calls without subscription HTTP interception, but native
callback failures can fail open. It has not replaced the default gateway below.

## Existing ChatGPT subscription: optional launcher

The development-preview launcher uses your installed, unmodified Codex CLI and
its existing ChatGPT login. It starts a dedicated loopback gateway and supplies
provider settings for that invocation. It does not edit Codex configuration,
login files, models or native sandbox settings. The local Ollama model remains
the separate firewall reviewer, not the coding model.

After installing this project, run these commands from your coding workspace:

```powershell
coding-agent-firewall codex --check
coding-agent-firewall codex --firewall on
```

If discovery fails, supply your existing executable or official npm shim:

```powershell
coding-agent-firewall codex --codex-path (Get-Command codex).Source --check
coding-agent-firewall codex --codex-path (Get-Command codex).Source --firewall on
```

Only arguments AFTER `--` are passed to Codex. For example:

```powershell
coding-agent-firewall codex --rules .\permissions.example.json --policy .\policy.example.md -- --model YOUR_CODEX_MODEL
coding-agent-firewall codex -- --no-alt-screen
coding-agent-firewall codex -- exec "Explain this project without modifying files."
```

Use your actual existing rules/policy paths; these files are not automatically
created by the launcher. Without configured rules, unmatched actions use review
and may ask for approval. Supervisor URL/model may be supplied with
`--supervisor-url` and `--supervisor-model`, or the corresponding environment
variables. Workspace `.env` files are deliberately not loaded by this launcher.
The baseline prompt, raw score strictly greater than 0.95, disabled calibration
and experimental 16,384-input-token limit are retained.

`--check` inspects native version/login and supervisor metadata without generating
a model response. Only actual model traffic can verify the route. For the TUI,
route confirmation is printed after exit so status output does not corrupt the
composer. In noninteractive mode, confirmation can appear during the run.

### Watch backend HTTP logs

The launcher enables gateway access logs and prints a **Backend log:** path at
startup. Watch that file from a second PowerShell terminal:

```powershell
Get-Content -LiteralPath 'PASTE_THE_PRINTED_BACKEND_LOG_PATH' -Tail 30 -Wait
```

The per-session `backend.log` contains HTTP request/status lines (including 200)
and backend notices such as pending approval IDs. It rotates at 5 MiB with two
backups. Internal status polling is omitted, and access lines omit query values
and never include authentication headers. Approval reasons and exact action
details remain in Codex and the private SQLite journal. HTTP 200 means a protocol
response was handled; it can carry a question or denial, not only released tools.
Restart an already running launcher to enable the new logging behavior.

To switch off, exit the guarded CLI and start a new conversation:

```powershell
coding-agent-firewall codex --firewall off
codex
```

OFF starts no proxy or supervisor and passes original arguments/environment to
the installed CLI. Bare `codex` is unchanged. Any pre-existing user or managed
gateway remains the user's configuration; OFF does not remove it. Do not switch
modes with an approval pending or resume a guarded conversation through a direct
provider. There is no silent direct fallback when ON fails.

### Guarded state and resume

Each new launch creates a separate private firewall journal outside the coding
workspace by default. The launcher prints its location and firewall session ID.
Windows uses LocalAppData; macOS uses Application Support; Linux/WSL uses the
user state directory. `--state-dir` chooses a different operator-owned root.

After exit, use the printed **Guarded resume** command, rather than the native
CLI's bare `codex resume` suggestion. The required pairing is:

```text
coding-agent-firewall codex --firewall-session FIREWALL_ID -- resume NATIVE_ID
```

Include the original `--state-dir` if customized, and use the same workspace
(or pass `-C` after `--`). Explicit native IDs are required; picker/`--last`,
forking and importing old unguarded conversations are not supported. Operator
rules/policy and supervisor choices are retained in a local manifest and reused
on resume; explicit launcher options can update them. Policy edits still reload
and invalidate stale approval as in the shared runtime. One active launcher per
firewall conversation is enforced with an OS file lock. Native/account changes,
history rewrites and context overflow refuse continuation instead of resetting
authorization. Exit and launch a fresh guarded conversation after `/new` or
compaction; automatic migration is not provided.

In noninteractive `exec`, a firewall question ends that turn without executing
the withheld batch. Resume the same native/firewall pair with standalone Y or N:

```text
coding-agent-firewall codex --firewall-session FIREWALL_ID -- exec resume NATIVE_ID Y
```

### Boundary and first-pass status

The gateway forwards only the subscription model catalog and guarded HTTP
Responses to the official Codex subscription endpoint. Native authentication and
refresh remain owned by Codex. An ephemeral local key protects every gateway
route and is never forwarded upstream. This is local process access control,
not human authentication or protection from another process running as you.
Redirects are not followed; TLS verification remains enabled. Corporate CA
configuration honors `CODEX_CA_CERTIFICATE`, then `SSL_CERT_FILE`; inherited proxy
settings are used for external traffic with loopback excluded.

Native web search is disabled for this invocation because provider-executed tools
are outside the inspection boundary. WebSockets, remote/cloud/shared-daemon
sessions, ordinary delegated agents and cross-mode resume are unsupported. Native
guardian review is recognized through parent-bound harness metadata and has a
text-only lane: it cannot release tool calls or alter the human session history.
Native permission checks continue after a firewall release and can still refuse
execution. Tools that bypass the model endpoint are outside this proxy.

Codex Code Mode can propose a custom tool named `exec`. The firewall reviews the
**whole code cell** as arbitrary execution. It does not parse JavaScript or apply
individual rules to nested calls. For example, a DENY for `exec_command` does not
match a custom `exec` cell containing `tools.exec_command(...)`. Use a rule for
the actual outer identity/kind when that is your intended restriction. A broad
ALLOW for custom `exec` grants standing permission to its whole program. New
Code Mode review quality has not been established by a dedicated evaluation.

The first native subscription checks use Windows npm Codex 0.164.0. Portable
implementation does not establish macOS/Linux/WSL or managed-workspace acceptance;
those broader tests remain deferred. Eligibility, service locations, residency
and workspace policy still apply. Alternate regional/residency upstream endpoints
are not configured by this first pass; do not use it where your requirements
mandate a different endpoint. An existing elevated Windows sandbox
provisioning failure can block shell commands even after successful firewall
approval; see below. Do not weaken native permissions to hide such a failure.

This integration follows the official [gateway contract](https://learn.chatgpt.com/docs/enterprise/connect-to-a-gateway)
and [native authentication](https://learn.chatgpt.com/docs/auth).

## Separate API-compatible provider example

Use the separate provider/profile example in
[`harnesses/codex/config.example.toml`](../src/coding_agent_firewall_proxy/harnesses/codex/config.example.toml).
Merge it deliberately into your configuration; do not overwrite other settings.
Start the proxy and a fresh firewall session before starting a new conversation.
The profile uses HTTP Responses and an Ollama/Gemma coding model. It does not
use the ChatGPT subscription launcher. Keep Codex's native permissions enabled.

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
