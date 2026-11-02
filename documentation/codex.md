# Codex with native hooks

The default `coding-agent-firewall codex` integration uses official native
hooks with your installed, unmodified CLI and existing ChatGPT login. Coding-model
traffic uses Codex's native provider; our local reviewer receives lifecycle events
without intercepting subscription HTTP or reading credentials. First-pass native
validation used **Codex 0.166.0 on Windows**. Other versions/platforms need validation.

## Known limitation

> **Tools may execute without firewall review if a hook crashes, times out,
> returns malformed output, or is skipped because it is untrusted.** This was
> reproduced in native tests and is an accepted limitation of this integration.
> Keep native permissions and sandboxing enabled. Hooks are a guardrail, not a
> complete security boundary. See the [official hook contracts](https://learn.chatgpt.com/docs/hooks).

The former subscription HTTP gateway is retired to
[`legacy/codex_subscription_gateway/`](../legacy/codex_subscription_gateway/README.md).
There is no automatic fallback and no active gateway selection in the CLI.

## Start Codex with the firewall

From your coding workspace, run:

```powershell
coding-agent-firewall codex --check
coding-agent-firewall codex --firewall on
coding-agent-firewall codex --rules .\permissions.json --policy .\policy.md
```

If discovery fails, add `--codex-path (Get-Command codex).Source`. Supply your
actual rules/policy paths; absent configuration uses empty rules and no operator
policy. Workspace `.env` files are not loaded. The local reviewer remains Gemma,
while the coding model remains your normal Codex model.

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
  0.166 rejects a bare `permissionDecision: "allow"`; the adapter avoids that shape.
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
outside the initial supported scope; observed delegation tools are explicitly withheld.
`write_stdin` does not receive a fresh pre-hook for later process input. Hosted
tools and specialized paths can bypass coverage. Other trusted hooks may rewrite
inputs or deny a tool after our review. This is a scoped guardrail, not a complete
security boundary.

## Resume, OFF and existing gateway sessions

Open a picker of saved firewall hook sessions:

```powershell
coding-agent-firewall codex resume
```

Or select one directly by its native Codex ID:

```powershell
coding-agent-firewall codex resume NATIVE_SESSION_ID
```

The wrapper finds the firewall journal, restores its workspace and keeps the
saved policy/reviewer settings. The picker shows recent registered hook sessions
and supports `q` to cancel. It excludes retired gateway, incomplete and inconsistent
sessions. Duplicate native IDs require an explicit `--firewall-session` to
disambiguate. Noninteractive terminals must supply an ID.

For a customized state root, add `--state-dir STATE_ROOT`; wrapper options can
appear before or after `resume`. Arguments after `--` still go to native Codex:

```powershell
coding-agent-firewall codex resume NATIVE_SESSION_ID --state-dir STATE_ROOT -- --no-alt-screen
```

The earlier explicit pairing syntax also remains supported:

```text
coding-agent-firewall codex --state-dir STATE_ROOT --firewall-session FIREWALL_ID -- -C WORKSPACE resume NATIVE_ID
```

Include `--codex-path` again if discovery needs it. Bare `codex resume` bypasses
this launcher and does not reattach its invocation-only firewall hooks. Hook and gateway conversations cannot use
each other's resume path. To switch off, exit and start a new conversation with
`--firewall off`. Bare `codex` and pre-existing owner/managed hooks are unchanged.

Existing hook conversations retain their settings and native-session binding.
The explicit `--integration hooks` option remains accepted, but is unnecessary.
Old gateway conversations cannot be resumed through hooks: start a new firewall
conversation. Their journals and native histories remain preserved; there is no
automatic state conversion. Archived gateway code is historical reference and is
excluded from installed packages and the active CLI.
