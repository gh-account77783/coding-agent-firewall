# OpenCode native integration

The default interactive profile uses **OpenCode V2 full TUI** (reference-tested on
**2.2.5**), its official
server/TUI plugin APIs and its native question forms. The coding provider and login
remain owned by OpenCode; model traffic does not pass through the firewall.

## Install and start

Install this Python project in your environment, then install the pinned official
CLI into the firewall's private tool directory. Node/npm is needed for this step:

```powershell
python -m pip install -e .
coding-agent-firewall opencode setup
coding-agent-firewall opencode --rules permissions.example.json --policy policy.example.md
```

The setup command installs `@opencode/cli@2.2.5` locally, without changing your
global CLI or PATH. Setup reuses an existing private managed installation. To
register another existing V2 executable once, without downloading it:

```powershell
coding-agent-firewall opencode setup --opencode-path "C:\path\to\opencode.exe"
coding-agent-firewall opencode
```

The validated absolute path is stored privately in `tool.json` under the firewall
state directory. Subsequent launches need no path flag. An explicit
`--opencode-path` overrides that registration and a successful version check on
an ON launch remembers it. A missing registered executable produces a setup
instruction instead of silently switching to a different global CLI.
V1's `opencode-ai` package is a different channel and cannot
provide these hooks. The separate SDK `@opencode/plugin@2.2.5` was used to inspect
the contract; our small structural plugin needs no additional npm dependency.

OpenCode keeps responsibility for `/connect`, provider credentials and model
selection. Use your usual native provider, not the retired `firewall/...` provider
example. The local reviewer defaults to `gemma4:e4b` at
`http://127.0.0.1:11434`; use `--supervisor-model` or `--supervisor-url` to select it.
This launcher does not load a workspace `.env` to choose its operator configuration.
Compatible local/hosted reviewers can supply the fixed automatic score; missing
probabilities require human confirmation. Older/newer V2 installations must register
the required native interfaces and pass the nonce/workspace/runtime readiness handshake. Check the selected mode with `coding-agent-firewall reviewer
check --supervisor-model MODEL`; see [reviewer selection](reviewers.md).

Rules use exact native names and arguments. For example, this standing permission
allows only the native `read` tool with exactly that argument object:

```json
{"version":1,"allow":[{"tool":"read","kind":"function","arguments":{"path":"fixture.txt"}}],"ask":[],"deny":[]}
```

ALLOW is unconditional standing permission; DENY cannot be overridden by chat or
the approval form. Unmatched calls go to the shared reviewer. Known effects may
pass automatically only with a PASS score **strictly greater than the gate** (default 0.92). Unknown
effects, BLOCK, low scores and unavailable review require a human. The score is
experimental, not a measured probability of safety.

## Approve, resume and switch off

A native **Firewall approval** form starts with the same two lines as the Codex
and Claude Code forms: what will run and the reviewer's verdict, score and reason
(or `Your rule: always ask me`). Below them it shows the exact action JSON, PASS gate
score when available, why confirmation is required, the workspace and the approval ID. The full TUI offers only **Deny** and
**Approve once**, with no custom-text answer. **Deny** is first. Select **Approve once** to
release only that action. Esc, Deny, a custom answer such as Y, expired approval,
changed policy or a newer user task withholds it. Chat Y/N does not approve tools.
Native permission checks still run separately; native Always permissions do not
answer the firewall form.

The form waits until you answer; no tool runs while it is open, and other tool
calls queue behind it. Subagents are covered: your rules or the reviewer decide
whether the `subagent` tool may start one, each tool call in its child session is checked against your
instruction, and its approval forms open in this main session, marked
`[subagent general]`. See [Subagents](harnesses.md#subagents).

Use arrow keys to highlight a choice and Enter to submit; Esc dismisses. Feedback
distinguishes explicit denial, dismissal, expiry, policy changes and form failure.
Dismissal and technical failure are cancellations, rather than fabricated human
denials. An unavailable/advisory reviewer never gains an invented confidence score.

For full-TUI approvals, a small official RPC exposes pending presentation data;
the TUI creates a native form with `custom: false`. It never submits an answer.
The server accepts the native form event only after matching its ID, session and
exact field specification. The RPC has no approve/deny method. Policy/action/
submission/deadline checks still apply. This avoids the pinned built-in question
tool, which hard-codes `custom: true`. Optional `mini` retains that built-in tool;
its custom answers remain non-approvals.

Keep the native session ID shown by OpenCode on exit:

```powershell
coding-agent-firewall opencode resume ses_REPLACE_WITH_NATIVE_ID
```

Use the same workspace and `--state-dir` when resuming. Rules/policy/reviewer
selection are retained per workspace; explicit launcher flags update them.
Existing unguarded native sessions can be resumed, but their earlier history is
not imported as authorization: submit a new task before guarded tool use.

```powershell
# Native invocation, with no firewall plugin or provider overrides:
coding-agent-firewall opencode --firewall off

# Optional simpler native interface, also guarded:
coding-agent-firewall opencode -- mini

# Bounded headless use; uncertain calls cannot get interactive approval:
coding-agent-firewall opencode -- run --format json "Read fixture.txt once."
```

Firewall ON uses a private `--standalone` server. It does not attach to a shared
daemon. One guarded launcher owns a workspace/state-directory pair at a time.
Implicit `--continue`, forks, external servers and `--auto` are rejected in this
initial profile. Arguments after `--` belong to the native CLI. Use the OFF path
for other native commands.

## Checking the setup

`coding-agent-firewall opencode --check` checks the OpenCode version, your rules
and policy, and the reviewer's metadata without starting OpenCode or running a
model.

## Logs and state

In a second terminal, from the same workspace:

```powershell
coding-agent-firewall opencode status --watch
```

The command prints the durable log path again, so it need not be copied before
the TUI starts. Add the same `--state-dir` or `--workspace` if customized.
`backend.log` records decisions, native form lifecycle and local supervisor HTTP
status. Coding-provider HTTP requests stay inside OpenCode and are not logged here. Exact actions, human decisions and reported outcomes are in
per-native-session SQLite journals under the printed `sessions` directory.

Defaults are under `%LOCALAPPDATA%\CodingAgentFirewall\opencode` on Windows,
`~/Library/Application Support/CodingAgentFirewall/opencode` on macOS, and
`${XDG_STATE_HOME:-~/.local/state}/coding-agent-firewall/opencode` on Linux.
These are sensitive plaintext records. Keep them outside agent-writable projects
and do not attach them to bug reports. The firewall never reads provider tokens.

## Verified scope and limitations

The functional pilot used the stock Windows CLI with a deterministic local coding
provider. It verified actual ALLOW/DENY, native approval and dismissal, a fixture
write, policy-change invalidation, continuation and guarded resume against the
journal and filesystem. Automated tests cover strict score gating, exact bindings,
replay, session isolation, unknown effects and registration failure.
The same native CLI flow also completed an automatic approval using the real
local `gemma4:e4b` reviewer. A separate bounded adapter probe verified exact token
accounting and the unchanged score gate. These are integration checks, not a new
classifier-accuracy evaluation.

The full TUI's initial pilot exposed a missing-location form event: the server had
a pending question, but the client discarded its creation event. The firewall's
small official TUI plugin now invalidates and refreshes that native form list;
OpenCode still renders the form and collects the answer. It also refreshes after
settlement and recovers pending forms at startup. No host store or upstream source
is patched. The follow-up Windows full-TUI checks cover real approval, denial,
dismissal, policy-change cancellation and resume. `mini` remains optional.
Other platforms, native GUI/ACP,
provider-specific execution and a deployment-wide acceptance matrix remain release
validation work. This is not a claim that all OpenCode surfaces are protected.

The native before-tool hook covers individual proposed tools, even ones without
their own permission check, including those of subagents in child sessions, which
are reported under the root conversation. The `opencode` and `schedule` tools of
older versions stay denied. It does not provide atomic approval of an entire
model response: a declined sibling does not undo earlier tool effects. Code Mode
cells with unknown effects require human review; native nested calls are also
subject to the registered hook. Background process input and actions outside
these hooks are not a system-wide security boundary.

The launcher checks plugin registration before starting coding work. A registered
before-tool exception rejects that call in the pinned implementation. This still
depends on a trusted native host and other installed plugins; unloading/skipping
hooks or code running with your OS account is not contained by this prototype.
Native policy denies remain final, including a policy that disables questions.
Tools that do not have a verified effect contract require a human unless covered
by explicit deterministic ALLOW. No tools are executed by the Python bridge.

## Upstream basis

The implementation uses the official
[server hook and tool API](https://opencode.ai/v2/docs/build/plugins/server/),
[TUI plugin API](https://opencode.ai/v2/docs/build/plugins/cli/),
[native permissions](https://opencode.ai/v2/docs/permissions/) and
[standalone CLI](https://opencode.ai/v2/docs/cli/).
The pinned source is [OpenCode v2.2.5](https://github.com/anomalyco/opencode/tree/v2.2.5)
(MIT). We reuse its native question tool through the SDK's tool-list contract;
no upstream repository, CLI modification or copied enforcement engine is shipped.
The registry integrity recorded for the CLI package is
`sha512-sJAwrwuVa5b+pA3O1UOiSDcC9DgdPVmtkWv6aF6q3+rOiOTCqrE41tkz1kyyE2O8BYPs4eOvBuzkQ6oEm8w5Mw==`.
