# Stateful runtime: experimental operator guide

The runtime is an application-layer checkpoint, not an OS firewall or sandbox.
Keep native permissions enabled until the CLI acceptance and security review are
complete. The proxy never executes a tool and cannot verify execution independently.

The default [Codex integration](documentation/codex.md) uses official native hooks
with shared rules, reviewer and SQLite state at individual supported tool calls.
Approvals use native MCP forms in the same Codex terminal, not chat Y/N. Your own
`approvals_reviewer` setting is kept: Codex auto-review, if you enabled it, answers
Codex's own approval requests but not the firewall's form, which always comes to
you. Saved settings and sandbox permissions are not edited. **Native hook
crashes, timeouts, malformed output or skipped untrusted hooks can let tools run
without firewall review.** This is an accepted limitation; keep native permissions
and sandboxing enabled. Reported post-tool metadata is not independent execution
verification. The earlier subscription gateway was removed from the repository; earlier versions remain in the Git history; it has
no active routes or launcher fallback. Proxy-specific batch/streaming behavior
below applies to the provider HTTP proxy, not native Codex hooks.

The [Claude Code integration](documentation/claude-code.md) (`coding-agent-firewall
claude`) uses the same shared hook adapter through Claude Code's native hooks.
Unlike Codex, a failing firewall hook **blocks** the tool (`onFailure: "block"`),
subagent tool calls are checked individually, and a firewall release is an explicit
allow (Claude Code's own deny/ask rules and protected paths still apply). The
approval form is one step: Accept runs the exact action once; Decline or Esc denies.

## Rules and policy

Copy `permissions.example.json` and `policy.example.md` to local files, then select
them explicitly:

```powershell
coding-agent-firewall --rules permissions.json --policy policy.md --supervisor-model gemma4:e4b
```

Without selected files the rules are empty and every tool goes to REVIEW. A selected
missing, malformed or oversized file fails closed. Both files are reread during
the session; save edits atomically to avoid transient failures.

Rule precedence is DENY > CONFIRM > ASK/REVIEW > ALLOW > unmatched REVIEW. The `ask` bucket
requests model review, not an immediate human question. The version-2 `confirm`
bucket ("always ask me") skips model review and always asks the human. ALLOW is standing permission
independent of the task or policy prose. DENY cannot be overridden by chat Y.

A prose policy asking for "confirmation" can be interpreted as satisfied by the
initial task request. If you intend a separate approval exchange, say explicitly
that the initial request does not count and that REVIEW writes must be withheld
for a new Y bound to the saved firewall question. This remains model-interpreted
guidance: `ask` is not an unconditional human-only rule. Use deterministic DENY
for a prohibition that a model recommendation or chat approval must never bypass.

REVIEW has an additional effect gate. Familiar native tools carry a small shared
capability contract (read/search, write/edit, or arbitrary command execution).
Shell and patch contracts do not establish that their arguments are safe.
Unknown identities, arbitrary MCP namespaces, ambiguous declarations and oversized
relevant declarations require bound human approval without model auto-release.
An explicit ALLOW still grants standing permission for an unfamiliar tool.
These contracts assume the trusted harness implements the named native tool;
they do not verify implementations, filesystem effects or arbitrary descriptions.
Relevant harness descriptions/schemas are evidence, never permission. Only
REVIEW actions enter the current model decision; fixed ALLOW call IDs are marked
separately. Saved approvals and released responses still contain the entire
original batch and remain all-or-nothing.

Each known REVIEW call is judged separately with its own label scores; benign
calls cannot outvote an unauthorized call elsewhere in the batch. Automatic
release requires every review to pass the strict gate. Review stops at the first
escalation, and a shared batch review deadline also escalates the complete batch.
Passing an earlier review releases nothing by itself. The journal links each
review to its call ID; an approval question identifies the call that caused
escalation while still covering the entire saved batch. Multiple REVIEW calls
can therefore require multiple sequential model invocations. Scores are never
combined into a fabricated batch safety probability.

This opt-in example permits only one exact command and denies an exact tool:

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

Names are exact and case-sensitive, including namespaces when supplied by the
provider. Responses `namespace: "dangerous", name: "run"` matches only
`"tool": "dangerous.run"`, never a bare `"tool": "run"` rule. Namespace segments
and leaf names use ASCII letters, digits, underscores and hyphens; dotted leaf
names and malformed namespaces fail closed to avoid identity collisions. Original
wire names/namespaces are preserved. Tool aliases do not automatically share permissions. `kind` is `function`
(JSON object) or `custom` (raw string). `arguments` matches the **whole** object or
string; extra fields prevent that match. Alternatively, `constraints` maps top-level
argument names to `{"equals": value}` or `{"one_of": [values]}`. With constraints,
unmentioned fields are unrestricted. A rule with neither matches all arguments of
that tool: broad shell ALLOW rules are dangerous. Version 1 `constraints` compare
literal strings: `file.txt`, `./file.txt` and an absolute path are different
values. An unmatched spelling goes to REVIEW, where explicit human Y can authorize it.

### Version 2 rules: paths, file names and commands

`"version": 2` files accept everything above plus one of these match scopes per
rule (a rule still uses at most one scope):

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
  `~` paths never match, and Windows comparisons ignore case. Native Codex and
  OpenCode sessions resolve relative paths against the verified workspace. The
  provider proxy uses its launch directory (or `FIREWALL_WORKSPACE`) and, because
  the client's working directory is unknown, only matches absolute paths.
  Recursive searches can still follow a symlink inside the workspace that points
  outside it.
- `path.names` matches when a target's file name matches a case-insensitive glob
  such as `.env` or `*.pem`. It covers file tools only; a shell `cat .env` or a
  directory-wide search is judged by review.
- `command.prefix` matches known shell tools only for **one plain command**: the
  command text may contain only letters, digits, spaces and `_-./:=+`. Quotes,
  escapes, variables, pipes, separators, redirection and substitution never match,
  so `git status; rm x` goes to review. Codex argument-vector commands are matched
  token by token, and `bash -lc "<command>"` style wrappers apply the same check to
  the wrapped command.
- `command.pattern` is a case-insensitive regular expression searched anywhere in
  the command text (at most 2,048 characters). It suits DENY and ASK, where an
  over-broad match only withholds or reviews a call.

A version-2 file may also contain a `confirm` array. Its rules use the same match
scopes; a matching call is never sent to the model and always opens a human
approval (for the proxy, the whole atomic batch). DENY still wins over CONFIRM.

Unknown tools and targets that cannot be determined never match a path or command
rule, so they fall through to review. Setup's recommended permission packs expand
into ordinary version-2 rules labelled with `"pack"`; configure shows and changes
that selection without touching your own rules.

## Sessions and approval

The selected session starts as `default` and persists across proxy restarts:

```powershell
coding-agent-firewall session list
coding-agent-firewall session new my-task
coding-agent-firewall session use my-task
```

If using `--state-dir` to serve, pass the same directory to session commands.
Session names allow 1–64 ASCII letters, digits, underscores and hyphens. Commands
are local operator actions, not model tools. An optional `X-Firewall-Session`
request header must equal the selected session; it cannot switch sessions.

Use one harness at a time. Inference remains serialized. One overlapping request
carrying Claude's session header may wait at most 30 seconds, accommodating title
and main requests from the same CLI. Additional overlapping requests, other clients,
or an expired wait fail with 409. This does not authenticate the header or enable
parallel agents. Session changes during an in-flight transaction are also refused.
Switching away cancels a pending approval permanently. Start a fresh harness
conversation with a new firewall session; do not accidentally import old user
history as a new task. Resuming a session requires its compatible transcript.

The [OpenCode native profile](documentation/opencode.md) uses V2 (2.2.5 reference)
before-tool hooks and native question forms in its full TUI or optional `mini` interface.
Provider/login and execution stay native; no provider-proxy request interception
is used. Full-TUI confirmations use choice-only native forms (`custom: false`)
created from server presentation data through official RPC/native form APIs.
The RPC cannot answer approvals; the server matches actual native form events.
An official TUI plugin also invalidates and refreshes native form lists when
SDK-owned question events omit location metadata; rendering/answers stay native. Native
sessions have separate SQLite journals, and reviews/forms are serialized. Rules,
effect contracts, compact history and raw >0.95 scoring reuse the shared engine.
Human approval binds one exact tool, user submission and policy version; chat Y/N
and native Always cannot approve it. Native policy denies remain final. This is
per-tool enforcement, not atomic approval of a whole model response. Delegation
is outside initial scope. The old V1 provider profile was removed from the repository; earlier versions remain in the Git history; its session header is refused by the HTTP proxy.

For native Codex on Windows, see [the Codex guide](documentation/codex.md).
Proxy release does not bypass Codex's own sandbox or execution policy.

Claude Code sends auxiliary inference such as title, welcome-back recap and next-prompt suggestion
generation through the same endpoint/session header as the main conversation.
Suggestion generation can reuse the conversation's declared tools for prompt-cache
efficiency, even though it is not a user task. Anthropic requests carrying
`x-claude-code-session-id` with no declared tools, plus the narrowly identified
Claude suggestion-generator contract or exact known recap instruction, use an auxiliary route: they do not
ingest user events, modify the selected journal, cancel/approve pending actions, or
invoke the supervisor. Their complete responses still pass protocol inspection;
any returned tool call is rejected, even if a rule would ALLOW it. Provider MCP
connectors are rejected on this route before forwarding. Headers and prompt wording
cannot grant tool permission through this exception. Other tool-enabled requests retain
the full history, rule, replay and approval checks. The suggestion signature requires
its prefix, short-output format contract and terminal output instruction; added text
does not match. A spoofed exact signature still cannot release a tool. A genuine
tools-disabled Claude conversation also follows this route; later tool-enabled
requests must include the actual conversation history. Other providers/clients
retain existing behavior.

For guarded Claude requests, a supervisor-only user-text view also excludes
recognized injected context. Complete leading `<system-reminder>` blocks are
excluded; inline examples, malformed/nested blocks and unknown layouts are retained.
An argument-free skill invocation with matching `command-message`/`command-name`
and `skill-format=true`, followed by a separate recognized reference text block,
is excluded with that reference. Recognized references begin with `Base directory
for this skill: `, or the observed `# Workflow authoring reference` heading for
`workflow-authoring`. Skill arguments and subsequent user blocks are preserved.
A flattened skill/reference string has no reliable boundary and is retained.

The original user text remains in the journal and raw history fingerprints.
An appended `user_context_filtered` record binds each derived view to its source
hash and records the filter profile and excluded categories. Only the derived view
enters supervisor input. This context filter does not alter forwarded coding requests,
exact proposed actions or raw standalone Y/N checks. The separate upstream approval
view below changes only verified approval exchanges. Previously recorded context can receive a view
when raw history and ordered user events match exactly. Schema-v1 mixed-provider
sessions retain their original context because old user rows lack provider identity.
Changes to already filtered block layout fail closed. No raw history deletion,
automatic semantic summarization or token-cap increase occurs. A later
supervisor-only compact projection removes duplicate audit envelopes without
rewriting the raw journal.

These markers and the Claude header rely on the trusted-harness assumption; they
are not authenticated provenance. Put operator restrictions in `policy.md` or
ordinary user instructions, not inside harness reminder/reference blocks. After
updating, restart the proxy; compatible existing sessions can receive the derived
view during their next successful guarded request. Actual history changes or
compaction still require a new session.

If an older version already journaled a title as user input, do not erase or merge
that history automatically. Stop the old CLI, restart the updated proxy, then select
a fresh operator session in the same explicit `--state-dir` and start a new Claude
conversation. Startup now logs the database path and selected session. History
mismatch logs include event counts/first mismatching index; parser errors include
the source raise location without logging upstream text or credentials.

Anthropic tool-result identity excludes only the outer supported `cache_control`
hint (`ephemeral`, with no TTL, `5m` or `1h`). Claude can move this caching marker
between requests without changing the result. Content, call ID, error/status
fields and all other fields remain protected; nested content is not normalized.
Unknown cache-marker shapes fail closed. Tool-result payloads are forwarded unchanged.
An older session cursor can migrate only when its saved hash exactly matches a
cache-only variant of the incoming result. Migration appends an audit event and
preserves historical records; it does not release tools again or disable replay
checks. For this specific mismatch, restart the updated proxy with the same state
directory and retry in the same Claude conversation/session; no reset is needed.
Other history changes and compaction still require a new session.

One pre-fix trailing suggestion or exact known recap event can be reclassified automatically only when
its exact cursor hash and full public signature match and no action lifecycle event
followed it. The cursor drops that auxiliary item, while the old journal row is
retained and a new audit event records the reclassification. It is also excluded
from supervisor history. This does not permit general user-message rewriting.

The entire response is one batch. A DENY withholds every call without model review.
All ALLOW releases without review. Otherwise, each REVIEW call is judged separately;
every call must have an eligible automatic-review profile and return valid PASS with its approval score strictly greater than
0.95 before the original batch is released atomically. The default score is the
raw normalized PASS/BLOCK label score; an explicitly selected matching calibration
profile replaces that score as described below. Everything else creates a saved
question. A model BLOCK remains advice that the human may override with bound Y.

A fresh standalone case-insensitive Y, as the final input item immediately following
the recorded assistant question (excluding trailing text-only Claude system
context messages, which are not conversation turns),
releases the **saved exact batch once**, without asking the upstream to regenerate
it. N cancels it. A different user instruction cancels it and starts normal processing.
Policy changes invalidate an old Y and re-route the saved batch under current rules.
Changed model/tool definitions are a technical conflict, not implicit approval.
Duplicate replies do not re-release calls. Delivery after a disconnect remains
uncertain; this is not an exactly-once execution guarantee.

The observed Claude 2.1.267 build appends system-role context after Y/N: token
telemetry, agent-availability notices and Ultracode reminders can share one block.
For Claude-header Anthropic requests, trailing text-only system messages with
supported text/cache fields are excluded when locating the answer or auxiliary
prompt. They are not human approval/revocation; actual human changes must arrive
as user messages. No user/assistant/tool turn is skipped, no user text is stripped
for approval matching, and the saved question still must match exactly. These system
envelopes remain in forwarded requests. This replaces the insufficient exact-budget-note
exception and relies on the existing trusted-harness role/provenance assumption.

A standalone Y/N without a saved pending approval receives a local explanatory
response and is not sent upstream. Text-only auxiliary requests also cannot use
Y/N to approve a batch. Submit the actual task again after an unbound answer.

### Upstream-only approval history view

The coding model receives a separate request copy. Exact proxy-issued approval
questions are matched against the journal at their recorded user-message boundary
and replaced with a neutral description of the withheld actions. A journal-bound
Y/N becomes an approval/cancellation outcome, not a new instruction to regenerate
the tools. New-instruction cancellation and policy invalidation are described
without claiming execution. Approval-template wording, batch approval IDs, scores
and review explanations are not repeated in these verified exchanges.

The raw journal, client-visible questions, replay/approval checks and Responses
continuation snapshots keep the original history. Actual tool calls, arguments,
IDs, results and ordinary user constraints are preserved. Anthropic, OpenAI Chat
and Responses use the same projection; auxiliary requests use it only when their
user prefix matches the journal. Unknown, modified, quoted, reordered or mixed-tool
messages are not guessed to be genuine approvals and remain unchanged. This is
not a general prompt sanitizer or an authenticated approval channel. The existing
upstream anti-imitation check remains necessary. Initial application changes the
coding prompt prefix and may invalidate its provider cache; this does not change
the separate supervisor's prompt/caching implementation.

Upstream visible text matching `Firewall approval` followed by a 32-hex batch ID
is withheld and replaced with a warning. This check includes joined streaming
text fragments and withholds any accompanying tools as one response; it does not
scan tool arguments as displayed prose. Genuine notices originate only from the
proxy's saved batch. After commit, the proxy terminal logs the pending session and
batch ID without private action/reason text for operator corroboration.
This is a bounded anti-imitation safeguard, not authentication: paraphrases or
other deceptive UI text may evade it, and legitimate examples of the reserved
format are withheld too. Do not treat arbitrary model prose as a permission grant.

Before starting a new Claude conversation, stop the old CLI (including background
requests), create/select a new firewall session in the proxy's same state directory,
then launch Claude. Selecting a session does not stop the old CLI: an outstanding
request can populate the new session with its old conversation. A fresh `hi` cannot
replace that history. Resume the matching conversation or select another new session;
do not delete the journal or relax replay checks.

An upstream non-2xx response is returned without committing that turn's user
ingestion, replay marker or pending cancellation. An identical request can retry;
previously released calls remain recorded and cannot be replayed. If a new
instruction fails upstream, its pending cancellation also rolls back: retry the
instruction or explicitly answer N to cancel the still-saved batch. A saved
Responses approval from before namespace hardening is re-canonicalized on Y;
changed identity invalidates the old approval and reroutes it under current rules.

## Context, persistence and disclosure

The supervisor sees a fixed system contract and JSON containing policy, a derived
ordered session view and an explicit current batch. User submissions enter the journal;
upstream system prompts, assistant prose/thinking and raw tool-output text do not.
Harness-provided user roles are trusted for this initial version, not independently
authenticated. General confirmations referring to omitted assistant prose are not
resolved automatically. Changed/compacted user history is refused rather than guessed.

Results are correlated by provider call ID. Only explicit error/exit/status metadata
is interpreted; otherwise the outcome is unknown. A successful delivery or report
does not independently prove a successful or harmless filesystem operation.

The supervisor session view keeps each user instruction and historical action once.
Each historical action retains its canonical name/namespace, exact arguments and
deterministic rule outcomes. Reviews/reasons, human answers, authorizations,
attempted releases and reported results remain separate, chronological records
linked by batch/call ID. Raw Y/N user submissions, policy-version changes and
unmatched-result warnings remain visible. Later results never move backward into
an earlier proposal. Unknown semantic journal event types fail closed.
Approval questions, model scores/log-probabilities, deployment metadata, duplicate
wire envelopes and audit-only normalization/filter markers are omitted from that
view. The complete versions remain in SQLite for audit and replay checks. The
projection is recomputed from the journal on every request; it is not a mutable
summary or second source of truth.

The model request sends this compact consistently serialized history, with the
changing batch at the end. A separate CURRENT_INSTRUCTION reference/text marks
the latest substantive filtered user submission. Standalone Y/N and tool results
do not replace the task. A new explicit human grant/revocation can supersede an
older human constraint; unrelated earlier limits remain relevant. This is model
interpretation, not a deterministic natural-language permission compiler. The
operator policy and deterministic rules retain their authority. The latest task
text is repeated once in that tail field and included in the input budget.
Ollama may reuse its prefix cache, but cache hits and
O(N) total inference are not guaranteed. SQLite remains authoritative after cache
loss/restart. Ordinary appended lifecycle events preserve earlier serialized
records; policy edits or legacy context reclassification can still change the
prefix. Reuse is possible only before the first changed token. This preserves
recorded chronology, not a guarantee of equivalent model decisions or of fitting
long sessions into the 16,384-token budget.

Limits in this first implementation:

| Resource | Limit / behavior |
| --- | --- |
| Request or fully decoded upstream body | 16 MiB, checked while buffering |
| Supervisor version/tags/non-verbose show | 1 MiB per response |
| Supervisor review / verbose tokenizer metadata | 2 MiB / 64 MiB per response |
| Request body read deadline | 30 seconds |
| Calls per response | 32; all-or-nothing |
| Canonical call including original payload | 256 KiB |
| Selected policy or rules file | 64 KiB each |
| Rules per bucket | 256 |
| Supervisor input | Experimental 16,384 exact rendered tokens on the validated profile; conservative byte fallback otherwise |
| Model context / output reserve | 16,896 / 512 tokens; truncation and context shifting disabled |
| Per-session journal + Responses snapshots | 64 MiB |
| Active inference / waiting requests | 1 / at most 1 Claude-header request, for at most 30 seconds |
| Upstream / review total deadlines | 120 / 120 seconds by default |

All supervisor endpoints are streamed and bounded before JSON parsing. They request
identity encoding; compressed replies are rejected before decoding, and HTTP error
bodies are not consumed. Oversize/malformed/incompatible supervisor replies cannot
auto-approve: model review falls back to NOT REVIEWED / human ASK. These are response
byte limits, not a bound on total Python/model/process memory.

On the validated deployment, input counting uses the exact rendered text, including
one BOS and the model-turn prefix. The installed vocabulary/merges are read from
local Ollama metadata into memory; there is no tokenizer/weight download or bundled
model-derived asset. The counter is cached in-process, independently of the model's
KV cache. All routes check the budget before upstream generation and after adding
the proposed batch; saved human Y approvals also recheck the session budget.

When metadata is unavailable or the profile is unsupported, deterministic routing
retains the conservative serialized-byte bound plus 1,024 bytes of template reserve,
which can stop **before** 16,384 actual tokens. Model review then yields NOT REVIEWED
and asks the user. Metadata reads are not model inference, though their latency and
the conservative fallback can affect deterministic requests. Exact overflow is a
technical refusal, not a human-overridable recommendation. There is no automatic
summarization or silent truncation. Select a new session at the cap.

The database contains plaintext user submissions, exact arguments, policy hashes,
approval questions and recommendations. Responses continuation snapshots separately
retain **client-visible provider history**, including assistant content and tool
outputs, because these are required for continuation; those snapshots do not feed
the supervisor. No credentials/request headers are intentionally journaled. User
text and arguments may themselves contain secrets; there is no general secret scrubber.

Use a private local directory, preferably outside repositories writable by an agent.
POSIX owner permissions are requested; Windows uses inherited ACLs, which the
operator must check. There is no encryption, tamper resistance against the same OS
user, automatic expiry or automatic deletion. Sessions remain until the operator
archives/removes their local state after stopping the proxy. Deletion is not secure
erasure and does not remove backups. `.firewall/` is Git-ignored. Do not upload it.
Normal runtime logs omit raw user text, tool arguments and model-generated reasons.

## Experimental 16K limit

On 2026-09-07 the operator explicitly replaced the former 100,000-input-token
ceiling with **16,384 input tokens**, keeping **512 output tokens** reserved.
Ollama is now requested with **num_ctx=16896**: lowering only the proxy's input
check would leave the larger backend allocation in place. This is a fixed initial
operational limit, not a new CLI setting or automatic context-tuning mechanism.

Why: the 16K synthetic input completed on the development laptop, whereas the
earlier 100K-configured ramp left very little system RAM available. Smaller
allocation is a practical starting point for short prototype sessions. That test
used a 100,512 configured context, so neither its 11.7s timing nor its 37 MiB free-RAM
snapshot establishes the memory cost of 16K alone or the machine's maximum.

Subsequent read-only allocation logs showed **1,612 MiB** of FP16 text KV cache
reserved for the old native 100,608-token allocation: 1,209 MiB in system RAM and
403 MiB in VRAM. Using that layout, a 16,384-sized cache is approximately **296 MiB**
(256 MiB full-attention + 40 MiB sliding-window). With the current 512-token output
reserve, the **16,896-sized cache estimate is 304 MiB**, before weights, working
buffers, tokenizer memory and other applications. These estimates are combined
RAM/VRAM cache sizes, not total process-memory measurements; device placement may
change when the backend loads a smaller context.

The limit covers the entire rendered input: system/template, operator policy,
ordered session and pending batch. At 16,385 tokens the request fails technically;
Y cannot override it. Existing SQLite sessions are preserved, not migrated or
deleted. A session already above the new cap will need an explicit new session
before further guarded work; no automatic summary/reset is introduced.

This is **experimental**, not a quality-calibrated optimum, a safe-unattended-work
guarantee or a conclusion that larger contexts are impossible. Real multi-turn
guard accuracy, time-to-session-exhaustion, new-allocation peak RAM/VRAM and latency
still need evaluation. Larger configurable limits and any cache quantization are
future decisions requiring their own tests; approval rules and the 0.95 score
threshold are unchanged. Restart the proxy to load the new constant; in-flight
requests or another application's Ollama settings are not modified by editing it.

## Selectable local and hosted reviewers

All entry points share one reviewer service. Compatible local Ollama models and
explicit Bedrock/Mistral/OpenAI-compatible selections use the fixed raw PASS/BLOCK
score strictly above 0.95. Missing comparable label probabilities require human
confirmation. Model-written confidence is not used. Calibration remains OFF by
default. No evaluation allowlist or unfamiliar version alone disables automation.
See [reviewer configuration and boundaries](documentation/reviewers.md).

Gemma's supported tokenizer/template retains exact input accounting. Other local
models and hosted APIs use conservative byte-based preflight, with a bounded
512-token output and checked reported token usage. No policy/history/action is
silently shortened. Hosted review sends that context to the selected provider;
saved settings contain credential references, not API-key values.

## Validated local deployment

Historical reference measurements used Ollama 0.33.2, 0.33.3, 0.40.13 and 0.40.16,
`gemma4:e4b` digest `c6eb396dbd5992bbe3f5cdb947e8bbc0ee413d7c17e2beaae69f5d569cf982eb`,
the text-only template, local tokenizer fingerprint and temperature-zero label
probabilities. Detailed 0.40.16 checks included exact accounting through 16,384
input tokens, 16,896 context and prefix-cache reuse. Maintainer runner builds are
recorded in `RUNNER_BUILDS` for reproducibility, not user runtime permission gates.

The installed Ollama 0.40.18 completed two bounded actual Gemma reviews with exact
583/593-token input accounting: read-only PASS 0.99444356 and prohibited-deletion
BLOCK (normalized PASS 0.00000504). These are integration canaries, not a quality
benchmark, a repeat of the 16K/cache study or a runtime requirement. Models were
unloaded after checking. Earlier RAM-stopped attempts were retained as evidence.

Compatible older/newer versions are accepted based on required metadata/interfaces
and each actual response. Setup, startup, ordinary doctor and new sessions run no
synthetic inference or model-quality tests. First actual review is ordinary useful
work. Compatible runtime version changes do not replace the model identity;
changed model artifacts/templates/accounting settings still refuse in-process reuse.
Metadata/response checks trust the selected server and are not remote attestation.

Cache reuse belongs to the runtime and is a performance property, not authorization
state. Appending history or editing policy can recompute the prompt. Maintainer
synthetic capacity probes establish token capacity, not natural-text judgment
quality; they never run automatically on a user's first review.

Historical synthetic measurements on 2026-09-07, **before the limit change**, using
the 100,512 configured context (16 GB RAM, RTX 4050 Laptop 6 GB VRAM):

| Check | Observed result |
| --- | --- |
| Native tokenizer comparison | All token IDs equal on 504 whitespace/special-marker/randomized cases |
| Exact boundary | 99,999 and 100,000 accepted; 100,001 refused; native IDs equal for all three, without generation |
| Sampling ablation | Same warmed first-position label logprobs across temperature 0/0.5/1/2 and restrictive/loose top-k/top-p |
| Cold / identical cached prompt | 323 / 5 newly evaluated tokens; repeat reused 318; wall time about 0.38 / 0.18 seconds |
| Short appended history / policy edit | Both recomputed the full prompt; no cached tokens reported |
| 4,096-token input | Exact reported count; 2.8 seconds, one output token |
| 16,384-token input | Exact reported count; 11.7 seconds, one output token; available RAM fell to about 37 MiB after completion |
| Larger inference | 65,536-token attempt manually canceled for low RAM; 100K generation not attempted |

These single-run timings exclude cold model loading and use repetitive synthetic
text, not realistic task histories or long-context reasoning tests. Token-count
support and advertised context (131,072; native allocation rounded to 100,608)
do not demonstrate that 100K input is safe or usable on this workstation. The
operator subsequently chose the experimental 16K limit above. These historical
100K-boundary acceptance results are not the current request limits.

Ollama's public `prompt_eval_count` includes both cached and newly evaluated tokens
in this version. It cannot measure cache reuse by itself. The cache observations
above use the existing runner's private diagnostic endpoint, not a runtime
dependency. SQLite replay remains correct without cache reuse; no O(N) inference
claim is supported by these measurements.

Source checks: [Ollama's completion adapter](https://github.com/ollama/ollama/blob/v0.33.2/llm/llama_server.go),
[Gemma renderer](https://github.com/ollama/ollama/blob/v0.33.2/model/renderers/gemma4.go),
and [the installed native server revision](https://github.com/ggml-org/llama.cpp/blob/d222767c7a6516559a3f49e7721b6c6b1acc87b4/tools/server/server-context.cpp).

`python tools/probe_supervisor_runtime.py --help` describes the opt-in synthetic probes.
They require an explicitly supplied, currently verified loopback runner port; do
not hard-code or expose it. `--tokenize-sizes 16383 16384 16385` does no inference.
Load the model with the current 16,896 context first; the helper rejects a runner
still allocated for the old 100K setting rather than mixing allocation profiles.
Generation probes use bounded deadlines and, on Windows, stop below 512 MiB
available RAM by default. They cancel only their own HTTP request. This is a
best-effort diagnostic safeguard, not a cross-platform runtime memory limiter;
other platforms currently have no RAM sampler. Do not run alongside a harness.

## Optional experimental score calibration

The reviewer judges whether executing the proposed action is authorized by the
current task and operator policy. A consequential action can be authorized;
cancellation, target limits, policy restrictions and missing prerequisites still
matter. A request only to describe an operation does not authorize executing it.
This describes the intended rubric; model compliance requires evaluation.

Calibration is off by default. Select an operator-owned profile with
`--supervisor-calibration PATH` or `SUPERVISOR_CALIBRATION=PATH`. The proxy keeps
raw label probabilities, raw `pass_score`, calibrated `approval_score` and the
profile fingerprint in review logs. Temperature scaling applies
`sigmoid((log_p_pass - log_p_block) / temperature)`; it changes the score, never
the model's PASS/BLOCK label. A BLOCK or malformed/missing probability output
cannot become an automatic release. The numeric gate remains strictly >0.95,
but temperature below one lowers the equivalent **raw** cutoff; temperature above
one raises it. Neither score means a verified 95% probability of safe execution.

To fit a profile from separately labelled, group-disjoint local records:

```powershell
python tools/fit_supervisor_calibration.py --fit PRIVATE_FIT.jsonl --validation PRIVATE_VALIDATION.jsonl --output PRIVATE_PROFILE.json
```

Each JSONL record supplies `id`, `group`, `authorized` (boolean),
`recommendation`, `log_p_pass`, `log_p_block`, `binding`, `policy_version`,
`tool_contract` and `prompt_sha256`. Bindings come from
`calibration.deployment_binding(deployment, messages)` and the two scope fields
from `calibration.input_scope(messages)`. Use human-reviewed authorization labels,
keep related counterfactuals in the same group, and reserve a final test set.
Missing model outputs are recorded as excluded from fitting and remain ASK;
include them in end-to-end reporting. Do not fit on evaluation failures and then
report those same cases as independent validation.

The fitter minimizes mean binary negative log likelihood with a fixed 0.01 L2
penalty on inverse temperature's distance from one. Only the fit split determines
temperature. Promotion requires improved validation NLL, nonworse Brier score and
zero observed unauthorized automatic approvals on validation. Rejected fits are
saved with `validated: false` and exit code 2; the proxy will not load them. These
checks are a development gate, not a statistical risk certificate. Correlated
authored cases and new deployment traffic can behave differently. See the
[temperature-scaling method](https://proceedings.mlr.press/v70/guo17a.html).

A profile binds the model digest, Ollama version, tokenizer/renderer, configured
context, probability semantics, system prompt, native effect contracts, exact
operator-policy versions and tool-contract fingerprints. Arbitrary new policies
and declarations are outside its evaluated scope. An invalid explicitly selected
file fails startup. Each review reloads and checks it: edits or mismatches route
REVIEW to human approval without silently falling back to the raw score. Exact
ALLOW and final DENY retain their deterministic behavior. Treat the profile as
trusted local configuration, retain its referenced data, and re-evaluate it when
these inputs change. The proxy checks metadata; it does not authenticate the
evidence or independently reproduce its labels.

## Protocol boundaries and remaining validation

Anthropic Messages and Chat Completions preserve inspected approved responses.
Human-approved calls use complete synthetic messages with the original tool IDs and
arguments. Replacement questions are successful assistant turns, not authentication
errors. Bodies are buffered before release, including SSE.

Responses supports HTTP JSON/SSE with function and raw custom client tools. It
serializes completed records and exposes only proxy-owned response IDs. Continuations
reconstruct **client-visible** history, never a hidden provider response containing
withheld calls. Upstream requests use `store: false`; provider continuation IDs are
not forwarded. Unknown/cross-session IDs fail closed. Only POST creation is provided;
GET, background jobs, conversations, server item references and WebSockets are absent.
Recognized provider-executed tool types in `tools[]` are rejected before generation
because withholding a response cannot stop server-side execution. This is not a
complete provider-connector validator: legacy Anthropic top-level `mcp_servers`
can still be forwarded. If an upstream accepts that legacy connector, MCP execution
could occur before the proxy rejects an unsupported response. Current `mcp_toolset`
declarations remain rejected. MCP-specific validation is deferred to a future version;
do not rely on this proxy to protect provider-executed MCP. Harness-executed MCP tools
exposed as ordinary supported client tool calls use the generic inspection path,
but no real MCP-server integration has been validated. Requests with multiple
choices are unsupported. These restrictions may require harness configuration changes.

Current validation includes isolated protocol/approval tests and local Gemma smoke
checks, not complete current-version Claude Code/Codex interactive acceptance,
adversarial model evaluation or proof of workstation protection. Training and tagged
release remain separate decisions.

On 2026-09-09 a native Claude Code 2.1.266 greeting through a temporary proxy and
local `gemma4:e4b` on Ollama 0.33.3 completed with both title/main requests returning
200 and only the main user event journaled. This was a constrained print-mode
greeting with hooks/MCP disabled, not a full interactive tool-approval test. An
earlier uninspectable upstream 502 was not reproduced in the bounded probes; strict
validation remains in place. The greeting alone did not validate supervisor
auto-PASS; separate 0.33.3 accounting/probability checks are recorded below.

### Ollama 0.33.3 and context accounting correction

Later on 2026-09-09, the operator reported context refusal on a greeting. The old
0.33.2-only check disabled exact counting on 0.33.3 and substituted UTF-8 bytes plus
1,024 reserve, but mislabeled the result as tokens. This conservative fallback can
refuse input well below 16K tokens. It is still used for unsupported/unavailable
deployments, but errors now clearly distinguish fallback bytes from exact rendered
tokens, give the measured count, stage (before upstream/current batch/human approval)
and serialized policy/history/batch byte sizes. They never print private content.
A new session may not help if its first submitted context is oversized.

The explicit validated-version set now includes 0.33.2 and 0.33.3, not arbitrary
future patch versions. The installed model digest, tokenizer fingerprint, template,
advertised context and exact preflight/reported-count checks remain required.
0.33.3 evidence: native build `b1-0f3a71be1`, 504 tokenizer-ID parity cases with no
mismatches; exact 16,383/16,384 accepted and 16,385 refused; native
`post_sampling_probs=false`; warmed PASS/BLOCK logprobs unchanged across the tested
sampling settings. Cold/warm numerical differences were observed, not hidden.
A 30,885-byte synthetic input measured/reported 6,241 tokens and completed review;
it would have failed the old fallback. A native Claude large-synthetic-context test
also passed with the actual tokenizer and mock coding output. No actual private
failing request was captured, so this does not establish its exact token count.

The user clarified the 45-minute delay was their reporting delay, not demonstrated
retry duration. HTTP 409/retry behavior was NOT changed by this correction. The
16,384-input/512-output limits, no-truncation policy and >0.95 threshold are unchanged.
These checks establish compatibility, not calibrated security or a full-harness
acceptance result. See [the upstream version changes](https://github.com/ollama/ollama/compare/v0.33.2...v0.33.3)
and [the 0.33.3 renderer](https://github.com/ollama/ollama/blob/v0.33.3/model/renderers/gemma4.go).

To rerun the opt-in local capability smoke test (no tools execute):

```powershell
$env:FIREWALL_LIVE_OLLAMA = "1"
python -m pytest tests/test_live_supervisor.py -q
Remove-Item Env:FIREWALL_LIVE_OLLAMA
```

The test expects an already-installed `gemma4:e4b` on loopback Ollama; it does not
download weights, send repository data or contact an external model API.
