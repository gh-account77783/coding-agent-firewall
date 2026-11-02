# Experimental native Codex hooks

The pilot uses the installed, unmodified Codex CLI and its existing login.
Coding-model traffic uses the native provider. Our callback receives local
lifecycle events without intercepting subscription HTTP or reading credentials.
The current native validation target is **Codex 0.166.0 on Windows**.

**This has not replaced the subscription gateway.** In live tests, a crashed
callback, a timeout and malformed output each let the canary command execute.
Explicit supported denial did stop execution. Hooks alone therefore do not
preserve refusal on inspection failure. The gateway remains the default and has
not been retired to `legacy/`. See the [official hook contracts](https://learn.chatgpt.com/docs/hooks).

## Start the pilot

Use only a disposable workspace while assessing this experimental path:

```powershell
coding-agent-firewall codex --integration hooks --codex-path (Get-Command codex).Source --rules .\permissions.json --policy .\policy.md
```

Only arguments after `--` go to Codex. Login, coding model and sandbox remain
native. Hosted web search is disabled for this invocation because it bypasses
local tool hooks. No owner configuration file is edited. Review and trust the
generated callbacks in **`/hooks`** before requesting work. The launcher does not
bypass hook trust; untrusted hooks are skipped, so startup does not prove coverage.

The launcher prints an **Operator config** path. Human approval happens in a
second terminal, rather than through model-visible chat Y/N:

```powershell
coding-agent-firewall codex hooks pending --config 'PRINTED_HOOK_CONFIG_PATH' --watch
coding-agent-firewall codex hooks answer --config 'PRINTED_HOOK_CONFIG_PATH' EXACT_APPROVAL_ID Y
coding-agent-firewall codex hooks answer --config 'PRINTED_HOOK_CONFIG_PATH' EXACT_APPROVAL_ID N
```

If the native TUI cleared the startup path, recover it at any time using
`coding-agent-firewall codex hooks list`. Add `--state-dir STATE_ROOT` if customized.
Select your exact session from this list; the operator command never guesses which
conversation to approve.

Choose one answer after reviewing the saved action and reason. These are operator
commands; do not ask the coding agent to approve itself. Pending output contains
private arguments. Keep state outside the coding workspace, as the default does.

Answers bind the native session, turn, tool ID, exact input, workspace and policy
version. Approval expires after 90 seconds, cannot be reused, is invalidated by a
policy edit and is canceled on launcher exit. Native permissions still apply.

## Decisions and lifecycle

- `UserPromptSubmit` records instructions without scraping transcript files.
- `PreToolUse` inspects supported nested calls inside Code Mode. Shell commands
  arrive as `Bash`, and file patches as `apply_patch`.
- Shared deterministic DENY withholds the action; ALLOW skips inference.
  Otherwise the existing reviewer uses the retained prompt, raw score strictly
  greater than 0.95 and disabled calibration.
- Model BLOCK, low confidence, unavailable review and unknown effects wait for
  the local operator. No unsupported `permissionDecision: "ask"` is emitted.
- Approved pre-hooks return empty success without rewriting the tool. Native
  0.166 rejects a bare `permissionDecision: "allow"`; the pilot avoids that shape.
- Handled parsing, policy and journal errors return explicit technical refusal.
  This cannot protect a callback that never runs, crashes, is killed, times out
  or returns an invalid response.
- `PermissionRequest` applies deterministic DENY where applicable, otherwise
  preserving native approval. A firewall PASS does not automatically grant
  sandbox or network escalation.
- `PostToolUse` records an output hash and basic reported-result metadata. It
  cannot undo effects; hook approval is attempted release, not verified success.

Approval covers **one native tool**, not an atomic response batch. Earlier effects
can finish before a later call is denied. Parallel calls and delegated agents are
outside this pilot; observed delegation tools are explicitly withheld.
`write_stdin` does not receive a fresh pre-hook for later process input. Hosted
tools and specialized paths can bypass coverage. Other trusted hooks may rewrite
inputs or deny a tool after our review. This is a scoped guardrail, not a complete
security boundary.

## Resume, OFF and promotion

After exit, use the printed native ID and the same firewall session, state root,
workspace and **`--integration hooks`**:

```text
coding-agent-firewall codex --integration hooks --state-dir STATE_ROOT --firewall-session FIREWALL_ID -- -C WORKSPACE resume NATIVE_ID
```

Include `--codex-path` again if needed. Hook and gateway conversations cannot use
each other's resume path. To switch off, exit and start a new conversation with
`--firewall off`. Bare `codex` and pre-existing owner/managed hooks are unchanged.

Promotion requires supported prevention of execution on hook infrastructure
failure, verified operator approval, required-event coverage, trusted config and
lifecycle/resume/cleanup. The native crash, timeout and malformed-output gate
currently fails. Do not remove the gateway or claim the pilot replaces it.
