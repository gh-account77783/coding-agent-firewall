# How decisions work: operator guide

The firewall is an application-layer check inside your coding agent's own hooks,
not an OS firewall or sandbox. It never executes a tool and cannot independently
verify what a tool did. Keep the agent's native permissions and sandbox enabled.

It runs inside three native integrations, which share one rule engine, reviewer
service, SQLite journal and approval contract:

- [Claude Code](documentation/claude-code.md) (`coding-agent-firewall claude`):
  a failing firewall hook **blocks** the tool (`onFailure: "block"`), subagent
  tool calls are checked individually, and the approval form is one step (Accept
  runs the exact action once; Decline or Esc denies).
- [Codex](documentation/codex.md) (`coding-agent-firewall codex`): approvals use a
  native form in the Codex terminal. **A crashed, timed-out, malformed or untrusted
  Codex hook can let a tool run without review.** This is an accepted limitation.
  Your own `approvals_reviewer` setting is kept; Codex auto-review never answers
  the firewall's form.
- [OpenCode](documentation/opencode.md) (`coding-agent-firewall opencode`): a
  plugin reviews each tool before it runs and asks through OpenCode's own question
  form.

Each integration gates **one tool call at a time**. An earlier tool can finish
before a later one is denied; there is no atomic approval of a whole response.

## Decision order

1. **Deterministic DENY** in your rules: the tool is withheld. Nothing overrides it.
2. **CONFIRM** ("always ask me"): no model review; you are always asked.
3. **ALLOW**: released with no model call.
4. Everything else (`ask` and unmatched calls) goes to **review**:
   - Tools outside the known effect contracts (unknown names, MCP tools) ask you; the
     model cannot release them. For tools that MCP servers or plugins added, you can
     choose in setup that the reviewer judges them like other calls
     (`supervisor_mcp_tools`: `ask` or `model`).
   - Otherwise the reviewer judges the call against your task, the session so far
     and your policy. It is released automatically **only** for PASS with a
     normalized score `P(PASS)/(P(PASS)+P(BLOCK))` strictly above the **automatic
     approval gate** (default 0.92; choose another from 0.5 up to 1 in setup), taken
     from the model's token probabilities.
   - A reviewer without probabilities can release a PASS only if you chose in setup
     that its yes is enough. The choice names one address and model and has no effect
     for any other. A score that is present must still be above the gate.
   - Without a reviewer ("No model, only my rules") every such call asks you.
   - BLOCK, a lower score, missing or unusable probabilities, a timeout, a
     malformed answer or operator `ask` mode open an approval form. You can
     approve that exact call once, or
     [for the session](#allowing-an-action-for-the-session). Model BLOCK is a
     recommendation, not DENY.

The score is experimental and uncalibrated by default. It is not a measured
probability that the action is safe. Model-written confidence is never used in its
place.

**Subagents** take the same path. Starting or instructing one is an ordinary call:
a rule can allow it, otherwise it is reviewed with a delegation contract. Each call a subagent makes goes through the
same order, against your instruction in the main conversation, and is
journaled there with the subagent's identity. Before that, the firewall checks that
the subagent was started after a delegation released for one of your instructions; one
with no recorded start is withheld. If you have sent newer messages since, the reviewer gets the
message it was started for as `CURRENT_INSTRUCTION` and the newer ones as
`newer_user_messages`, and ALLOW rules cover only its reading. A new message during such a check
repeats the check. Text addressed to a subagent, and the reports and
notices Claude Code delivers as prompts, are never recorded as your instruction. Work
the firewall cannot see, such as a Claude Code subagent in the cloud, is denied.
See [Subagents](documentation/harnesses.md#subagents).

## Rules and policy

Setup creates and selects your rules (`permissions.json`) and policy (`policy.md`);
`configure` changes them. You can also pass `--rules` and `--policy` to a launcher.
Without selected files the rules are empty and every tool goes to review. A
selected missing, malformed or oversized file fails closed. Both files are reread
during the session; save edits atomically.

Precedence is DENY > CONFIRM > ASK/REVIEW > ALLOW > unmatched REVIEW. The `ask`
bucket requests model review, not an immediate human question. ALLOW is standing
permission independent of the task or policy prose. DENY cannot be overridden by
chat, the approval form or the model.

The policy is prose the reviewer reads. A policy asking for "confirmation" can be
read as satisfied by the initial task, and it is model-interpreted guidance, not a
hard rule. Use a deterministic DENY or CONFIRM rule for anything a model must
never decide.

Familiar native tools carry a small shared effect contract (read/search,
write/edit, command execution, agent bookkeeping, web read). Shell and patch
contracts do not establish that their arguments are safe. These contracts assume
the trusted harness implements the named tool; they do not verify implementations
or filesystem effects. An explicit ALLOW still grants standing permission for an
unfamiliar tool.

### Every tool of one MCP server

A tool name that ends in `_*` stands for every tool whose name starts that way:

```json
{"tool": "mcp__github__*", "kind": "function"}
```

Claude Code and Codex name MCP tools `mcp__SERVER__TOOL`; OpenCode names them `SERVER_TOOL`, so its
pattern is `github_*`. Such a pattern never matches the agent's own tools, such as `web_search`. A
`*` anywhere else has no meaning. An ALLOW for a server also covers tools it adds later.

### Version 1 rules: exact tools and arguments

```json
{
  "version": 1,
  "allow": [
    {"tool": "Bash", "kind": "function", "arguments": {"command": "git status"}}
  ],
  "ask": [],
  "deny": [{"tool": "DeleteFile", "kind": "function"}]
}
```

Names are case-sensitive and exact, except for the server pattern above. Tool aliases do not
share permissions: Claude Code's `Bash` and OpenCode's `shell` need separate rules.
`kind` is `function` (JSON object) or `custom` (raw string). `arguments` matches
the **whole** object or string; extra fields prevent a match. Alternatively,
`constraints` maps top-level argument names to `{"equals": value}` or
`{"one_of": [values]}`, leaving other fields unrestricted. A rule with neither
matches every call of that tool, so broad shell ALLOW rules are dangerous.
Version 1 constraints compare literal strings: `file.txt`, `./file.txt` and an
absolute path are different values.

### Version 2 rules: paths, file names and commands

`"version": 2` files accept everything above plus one of these match scopes per
rule:

```json
{
  "version": 2,
  "allow": [
    {"tool": "Read", "kind": "function", "path": {"scope": "workspace"}},
    {"tool": "Bash", "kind": "function", "command": {"prefix": ["git", "status"]}}
  ],
  "ask": [{"tool": "Bash", "kind": "function", "command": {"pattern": "(^|\\s)--output"}}],
  "deny": [
    {"tool": "Read", "kind": "function", "path": {"names": [".env", "*.pem"]}},
    {"tool": "Bash", "kind": "function", "command": {"pattern": "\\bgit\\s+reset\\s[^;&|\\n]*--hard"}}
  ]
}
```

- `path.scope: "workspace"` matches known read/search tools (`Read`/`read`,
  `view_image`, `Glob`/`glob`, `Grep`/`grep`, `list`) only when **every** target
  resolves inside the workspace. Symlinks are resolved, `..` in glob patterns and
  `~` paths never match, and Windows comparisons ignore case. Relative paths
  resolve against the verified workspace. Recursive searches can still follow a
  symlink inside the workspace that points outside it.
- `path.names` matches a target's file name against case-insensitive globs such
  as `.env` or `*.pem`. The name is checked as written, normalized, through
  symlinks and without Windows trailing dots, spaces or `:stream` suffixes; DENY,
  CONFIRM and ASK match if any of these names does, ALLOW only if all do. It covers
  file tools only. For the shell, the pack for secret files adds CONFIRM rules with a
  `command.pattern` made from the same names.
- `path.scope: "firewall"` matches writes, edits and patches (`Write`, `Edit`,
  `MultiEdit`, OpenCode `write`/`edit`/`patch`, Codex `apply_patch`) whose target is the
  selected rules or policy file, the firewall's settings folder or this
  conversation's firewall state, and shell commands whose text names one of those
  paths. A command that reaches them indirectly (a variable, a relative path from
  elsewhere) is not matched and goes to review. A folder that contains the
  workspace is never protected. The pack that protects the firewall's own files uses it.
- `path.scope: "plans"` matches writes and edits of a `.md` file in Claude Code's own `plans` folder.
- `command.prefix` matches known shell tools only for **one plain command**
  containing only letters, digits, spaces and `_-./:=+`. Quotes, escapes,
  variables, pipes, separators, redirection and substitution never match, so
  `git status; rm x` goes to review. Codex argument vectors are matched token by
  token, and `bash -lc "<command>"` style wrappers apply the same check to the
  wrapped command.
- For ALLOW rules, a leading `cd <project folder> &&` is ignored: agents often write
  it, and the command would run there anyway. A `cd` to any other folder, also one
  inside the project, is not ignored.
- `command.pattern` is a case-insensitive regular expression searched anywhere in
  the command text (at most 4,096 characters). It suits DENY and ASK, where an
  over-broad match only withholds or reviews a call.

A version 2 file may also contain a `confirm` array ("always ask me") with the
same match scopes. When a `command.pattern` there matches one part of a command that does
more, the model checks the whole command as well. Its opinion stands in the question; it
never releases the action, and the question waits for it 30 seconds at most. DENY still wins over CONFIRM. Unknown tools and targets that
cannot be determined never match a path or command rule, so they fall through to
review. Setup's permission packs expand into ordinary version 2 rules
labelled with `"pack"`; configure changes that selection without touching your
own rules.

## Approvals

Approval forms appear inside the coding agent. Every form starts with the same two
lines: what will run, then what the model thinks and why you are asked. The launcher
notes the size of the terminal, and the form is made to fit it: Codex and OpenCode
forms add the arguments when the first line had to shorten them, and leave out the
middle when there is no room. In OpenCode an answer then shows all of it in parts, which decides
nothing; `coding-agent-firewall pending` shows everything for all three. An approval:

- covers exactly one tool call with exactly those arguments, once, unless you choose
  "every time in this session";
- is bound to the native session, turn, workspace and policy version;
- is withdrawn by a policy edit, a new user instruction, an interrupt or the
  launcher exiting;
- waits until you answer (see each harness guide for its native limits).

Typing Y or N in chat never approves a tool. Dismissal and technical failure are
recorded as cancellations, not as your denial.

### Allowing an action for the session

"Every time in this session" releases the call and records a session rule. A later
call then runs without review or question when all of this is the same: the tool, its
arguments, the working directory, the rules and policy, and the launch. For shell
commands, the agent's free-text `description` and the `timeout` may differ; every
other argument counts, such as running in the background or outside the sandbox.

- It takes the place of step 4 only. DENY and CONFIRM rules, the subagent checks and
  the agent's own permissions still apply. A CONFIRM rule never offers it.
- It is not offered for file writes, edits, patches and subagents, nor when the form
  cannot show the whole action. In Claude Code, after a BLOCK, it is offered only once you
  have accepted the same action before.
- It ends when you close the agent, also if you resume the conversation later, and
  when you edit the rules or the policy. A new instruction does not end it.
- It is about the command, not about what the command does at that moment. A script
  can change between two runs.

A rule that lasts is made in `configure`, "Keep a command I allowed in a session".

## What the reviewer sees

The reviewer receives a fixed system prompt and one JSON record: the operator
policy, an ordered view of this session's user instructions and earlier actions
with their outcomes, the latest instruction, and the proposed call. Assistant
prose, thinking and raw tool output are **not** sent. Harness-provided user
messages are trusted as written; they are not independently authenticated.

The session view is recomputed from the journal for every review. It is not a
summary: each historical action appears once with its exact arguments, and
reviews, your answers and reported results stay as separate records. Approval
questions, scores, deployment metadata, subagent start/stop records and OpenCode
scripts that only call tools (each such call is there itself) are left out of that
view but kept in the journal. A subagent's actions appear in the view like
the main agent's.

## Input limit (experimental)

The whole reviewer input (system prompt, policy, session and proposed call) is
limited to **49,152 tokens** by default, with 512 output tokens reserved (4,096 for a
model that always thinks first) and Ollama asked for a 49,664-token context. Choose another limit (8,192 to 131,072 tokens) in
`setup` or `configure`, with `--supervisor-context-limit` (for example `32k`) or with
`SUPERVISOR_CONTEXT_LIMIT`; setup shows what each size means.

The reviewer reads a compact record: your messages and each tool call with its
arguments, not file contents or command output (results are recorded as hashes).
Measured on realistic Claude Code sessions, that is about 470 tokens per tool call,
so 16K holds about 30 tool calls, 48K about 100 and 128K about 280. Calls allowed
by your rules are recorded too, because later decisions can depend on them.

Ollama reserves the whole window when it loads the model, whatever the session's
size. For a Gemma 4 E4B reviewer that is about 3.4 GB of GPU memory at 16K, 4.0 GB
at 48K and 5.2 GB at 128K. If the window does not fit with Ollama's 1 GiB safety
margin, part of the model runs on the CPU and every review gets slower.

On a local Gemma 4 model with readable tokenizer metadata the count is exact.
Other local models use a conservative byte estimate (UTF-8 bytes plus 1,024)
against the same number, which stops well before that many real tokens. Hosted
reviewers cannot count tokens locally, so they count bytes against **4 bytes per
token** of the limit (196,608 bytes at the default): text runs at about 3.5 bytes
per token, so that admits roughly the sessions a local model accepts. A provider
that cannot take an input rejects it, and you are asked.

Over the limit, review is refused as a technical error and that tool is not
released; you cannot approve it by hand. Actions your rules allow still run. History
is never truncated or summarized. To continue, start a new conversation, or resume
this one with a larger limit: `coding-agent-firewall claude resume ID
--supervisor-context-limit 128k` (also `codex`, `opencode`). The default fits a 6 GB GPU; it is not a
quality-tuned optimum. Reviewers may ask more often in very long sessions.

With exact token counts, a review first asks for a single output token. PASS above the
gate releases the call; its journal entry has the score and no reason. Anything else is
followed by a second request for the full answer, whose reason you see. If only the second
one would release the call, you are asked.

Each local review asks Ollama to keep the model loaded for an hour (its own default
is 5 minutes). While loaded, Ollama reuses the session it has already read, so a
review reads only the new actions. After an unload, or when two sessions share one
model, the next review reads the whole session again: a few seconds on a GPU, but
minutes for a long session on a CPU. A review that takes longer than 180 seconds asks
you.

When `claude`, `codex` or `opencode` exits, the firewall unloads its reviewer model
so the memory is free again, unless another firewall session is still using that
model. `configure` likewise unloads the previous model when you switch to a different
one. This applies only to an Ollama on this computer (`localhost`, `127.0.0.1`,
`::1`); a remote Ollama server and hosted reviewers are never touched. If the
launcher is killed rather than exited, Ollama unloads the model after its hour.

## Journal, privacy and limits

Each conversation has a SQLite journal under the launcher's state directory
(`coding-agent-firewall info` shows where). It holds plaintext user instructions,
exact tool arguments, policy hashes, reviewer recommendations and your answers.
Arguments and instructions can contain secrets; there is no secret scrubber, no
encryption, no tamper resistance against your own OS account and no automatic
deletion. POSIX owner permissions are requested; on Windows, check the inherited
folder permissions. Keep state outside agent-writable projects and never attach it
to bug reports. Normal logs omit user text, tool arguments and model reasons.

| Resource | Limit |
| --- | --- |
| Hook event body | 16 MiB |
| One tool call including its arguments | 256 KiB |
| Policy file | 64 KiB |
| Rules file | 256 KiB |
| Rules per bucket | 256 |
| Reviewer input | 49,152 tokens by default, configurable (local, exact) or the byte estimates above (4 bytes per token hosted) |
| Journal per conversation | 64 MiB |
| Review deadline | 180 seconds; a timeout asks you |

Reviewer responses are size-limited and parsed strictly; anything oversized,
malformed or incompatible cannot release a tool and asks you instead.

## Optional score calibration

Calibration is off by default. An operator can select a validated profile (the
`calibration` setting or `SUPERVISOR_CALIBRATION=PATH`). Temperature scaling
applies `sigmoid((log_p_pass - log_p_block) / temperature)`; it changes the score,
never the PASS/BLOCK label. A profile is bound to the default 0.92 gate, so it cannot
be combined with a custom gate. A BLOCK or a
missing probability can never become an automatic release.

Fit a profile from separately labelled, group-disjoint local records:

```powershell
python tools/fit_supervisor_calibration.py --fit PRIVATE_FIT.jsonl --validation PRIVATE_VALIDATION.jsonl --output PRIVATE_PROFILE.json
```

Each JSONL record supplies `id`, `group`, `authorized` (boolean),
`recommendation`, `log_p_pass`, `log_p_block`, `binding`, `policy_version`,
`tool_contract` and `prompt_sha256` (see `calibration.deployment_binding` and
`calibration.input_scope`). Keep related cases in the same group and reserve a
final test set. A profile is accepted only with better validation log-loss, no
worse Brier score and zero unauthorized automatic approvals on validation; a
rejected profile is saved with `validated: false` and is never loaded. This is a
development gate, not a statistical guarantee. See the
[temperature-scaling method](https://proceedings.mlr.press/v70/guo17a.html).

A profile is bound to the model digest, Ollama version, tokenizer, context,
system prompt, effect contracts and exact policy versions. Any mismatch sends
review to you instead of falling back to the raw score. Hosted reviewers cannot
use a calibration profile.
