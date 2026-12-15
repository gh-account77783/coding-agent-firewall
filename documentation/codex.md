# Codex with native hooks

The default `coding-agent-firewall codex` integration uses official native
hooks with your installed, unmodified CLI and existing ChatGPT login. Coding-model
traffic uses Codex's native provider; our local reviewer receives lifecycle events
without intercepting subscription HTTP or reading credentials. First-pass native
validation used **Codex 0.166.0 on Windows**, with release follow-up checks on
**0.167.0**. Compatible older/newer CLIs are accepted when they expose required
native hooks, invocation isolation and MCP approval interfaces. A version number
alone does not establish coverage; other-platform acceptance remains separate.

A bounded Windows smoke check also used **0.172.0** with the existing subscription
login and controlled loopback reviewer responses: automatic release, deterministic
denial and native Approve once produced the expected journal and filesystem results.
This verifies those integration paths, not classifier quality or all tool coverage.

## Known limitation

> **Tools may execute without firewall review if a hook crashes, times out,
> returns malformed output, or is skipped because it is untrusted.** This was
> reproduced in native tests and is an accepted limitation of this integration.
> Keep native permissions and sandboxing enabled. Hooks are a guardrail, not a
> complete security boundary. See the [official hook contracts](https://learn.chatgpt.com/docs/hooks).

The former subscription HTTP gateway is retired and was removed from the repository; earlier versions remain in the Git history.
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

For optional reproduction or rollback, you can install a reference official version in a
separate directory using `npm install --prefix DIRECTORY @openai/codex@0.167.0`.
Select its `DIRECTORY/node_modules/@openai/codex/bin/codex.js` entry point during
setup or with `--codex-path`. This uses the official npm package and your existing
native login; it does not patch Codex or downgrade the global installation. Skip
the native update offer when exercising this fixed release profile.

Only arguments after `--` go to Codex. Login, coding model and sandbox remain
native. Hosted web search is disabled for this invocation because it bypasses
local tool hooks. No owner configuration file is edited. Review and trust the
generated callbacks in **`/hooks`** before requesting work. Codex remembers the trust
for later sessions, until an update of the firewall or its Python environment changes
the hooks; check `/hooks` again then. The launcher does not bypass hook trust;
untrusted hooks are skipped, so startup does not prove coverage.

## Approve inside the Codex terminal

When the reviewer needs your decision, Codex displays a native **Firewall
approval** form in the same terminal. Like the Claude Code and OpenCode forms, it
starts with what will run (`Run Bash: rm -rf build?`) and the reviewer's verdict,
score and reason (or `Your rule: always ask me`); the exact action JSON and details
follow. Use arrow keys to choose **Deny** or **Approve once** and press Enter. The form
shows the actual PASS gate score when available and explains why confirmation is
required (for example, operator `ask` mode or an advisory reviewer). This score is
experimental, not a measured probability of safety. Deny is listed first. Cancel
or Escape withholds the action; there is no session-wide approval option.
Model BLOCK is a recommendation you can override for this exact action.
Deterministic DENY remains final and never opens an approval form.

Feedback distinguishes an explicit denial, an Escape dismissal, approval expiry,
policy changes and a disconnected/failed form. Only an explicit Deny is recorded
as a negative human answer; dismissal and technical failure are cancellations.
In the accepted native CLI, an already-open form can remain visible after policy
invalidation or expiry. Close that stale form with Escape to continue. Its display
does not keep the approval valid; the journal checks still withhold the action.

`PreToolUse` calls our local stdio MCP reviewer using the official MCP hook
handler. The reviewer requests a standard MCP elicitation form only when human
input is needed. It reuses the existing rules, local model and SQLite journal;
the installed native CLI executes the original action. No shell-input rewrite,
browser, subscription gateway or Codex CLI patch is involved.

The adapter uses the official MCP Python SDK **2.3.0** (MIT, copyright Anthropic,
PBC), pinned in both dependency manifests. It is installed with this package;
no upstream repository or native Codex source is copied into the active product.

The launcher keeps your own `approvals_reviewer` setting. With
`approvals_reviewer="auto_review"`, Codex auto-review answers Codex's own native
approval requests (sandbox escalations, network access and similar), as you
configured. It does not answer the firewall's form: Codex auto-review only takes
over MCP forms that carry an approval tag and have no fields, and the firewall
form has a Deny / Approve once field and no tag, so it always comes to you. The
launch banner shows the reviewer it found in `config.toml`, a `--profile`
overlay or `-c` overrides; organization-managed settings are not shown. Saved
configuration, sandbox and permission restrictions are unchanged. A native policy that disallows MCP
elicitation (including noninteractive `never` mode) can reject the form; no
affirmative response means no firewall approval. Managed restrictions still apply.

**Typing Y/N into Codex chat does not approve a firewall request.** Use the form.
The former operator-terminal `hooks answer` command is retired and was removed from the repository; earlier versions remain in the Git history.

## Optional backend activity

To watch logs, optionally open another terminal and activate the virtual environment
there too if necessary. Approvals do not require this terminal:

```powershell
coding-agent-firewall codex hooks status --watch
```

It shows hook activity, rule/reviewer decisions, pending IDs, native coding-model
request outcomes (`completed`, `failed`, `cancelled`) and local supervisor HTTP
status codes, including `200`. **These HTTP codes belong to the local reviewer;
Codex's upstream HTTPS traffic is not intercepted.** A `200` does not mean the
action was approved. The view omits prompts, tool contents, response bodies and
authentication. It reads the local SQLite journal; there is no gateway listener.

Add `--state-dir STATE_ROOT` if customized, or `--firewall-session FIREWALL_ID`
to filter a session. You can also target one exact `--config PATH` instead.

The activity view shows the read-only config path and pending approval ID.
You can inspect the saved action without answering it from another terminal:

```powershell
coding-agent-firewall codex hooks pending --config 'PRINTED_HOOK_CONFIG_PATH' --watch
```

If the native TUI cleared the startup path, recover it at any time using
`coding-agent-firewall codex hooks list`. Add `--state-dir STATE_ROOT` if customized.
Select your exact session from this list when inspecting activity.

Stop the watch with Ctrl+C when you need to enter another command; stopping the
activity view does not approve/cancel a tool. Pending output contains private
arguments. Keep state outside the coding workspace, as the default does.

Answers bind the native session, turn, tool ID, exact input, workspace and policy
version. Approval waits until you answer. Because Codex lets a tool run when a
hook times out, the launch sets a 24-hour native hook timeout and the firewall
denies an unanswered approval shortly before it (after about 23.8 hours). This
long timeout is configured but not yet verified against every Codex release. An
approval cannot be reused, is invalidated by a policy edit and is canceled on a
new instruction, native interrupt or launcher exit. An expired/canceled callback cannot leave a live approval blocking the next
task. After expiry, automatic REVIEW retries are withheld until a new instruction;
they do not repeatedly create fresh questions. Native permissions still apply.

A PASS recommendation at or below the automatic approval gate (default 0.92)
still needs operator approval. Explanations and model scores can be wrong.

## Decisions and lifecycle

- `UserPromptSubmit` records instructions without scraping transcript files.
- `PreToolUse` inspects supported nested calls inside Code Mode. Shell commands
  arrive as `Bash`, and file patches as `apply_patch`.
- Shared deterministic DENY withholds the action; ALLOW skips inference.
  Otherwise the existing reviewer uses the retained prompt, raw score strictly
  greater than the gate (default 0.92) and disabled calibration. Compatible local
  or hosted models may supply this score; missing probabilities require [human confirmation](reviewers.md).
- Model BLOCK, low confidence, unavailable review and unknown effects open a
  native MCP confirmation form. No unsupported `permissionDecision: "ask"` is emitted.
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
- `Interrupt` cancels a pending wait, and `PostModelRequest` records native
  coding-model completion metadata. Neither introduces HTTP interception.

Approval covers **one native tool**, not an atomic response batch. Earlier effects
can finish before a later call is denied. Overlapping tool proposals queue for
serialized review/approval with a bounded wait; they do not share approvals.
New user submissions within the same native turn are recorded in order and
invalidate an older in-flight review. Subagents are covered: your rules or the
reviewer decide on `spawn_agent` and the tools that instruct a subagent, and each
subagent tool call reaches the
same hooks and is checked against your instruction (the subagent is identified by
the thread Codex reports). See [Subagents](harnesses.md#subagents). A crashed or
timed-out hook can still let a subagent's tool run, as for the main agent.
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
