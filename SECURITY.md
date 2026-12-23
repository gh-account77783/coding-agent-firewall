# Security Policy

## Project status

Coding Agent Firewall is experimental research software. There are no
production-supported versions, security guarantees, or response-time guarantees.
The project must not be used as the only control protecting a workstation,
credential, source repository, or production environment. You should use this at
your own risk.

Keep the coding harness's native permission checks enabled and use operating-system
isolation, least-privilege credentials, backups, and network controls appropriate to
the environment.

MCP-specific validation is deferred. MCP tools are outside the known effect
contracts, so review asks you unless an explicit rule matches or you chose in setup
that the reviewer judges them. It then sees only the tool's name and exact input,
not what the tool really does. Tools that a
model provider executes on its own servers never reach the coding agent's hooks
and are not covered.

## Supported versions

Security fixes go into the latest release. Older versions do not get fixes.

## Reporting a vulnerability

Use GitHub's private vulnerability reporting feature from the repository's
**Security** tab. If private reporting is unavailable, open a public issue containing
only a request for a private contact channel. Do not include exploit details,
credentials, private source code, personal information, or sensitive logs in that
issue.

Include, where possible:

- The affected commit or version and operating system.
- The provider protocol and relevant configuration, with secrets removed.
- A minimal reproduction using synthetic data or canary credentials.
- The expected security invariant and the observed behavior.
- Whether a proposed action reached the agent or produced an external effect.

The maintainer will acknowledge and investigate reports on a best-effort basis.
Public disclosure should be coordinated until a fix or mitigation is available.

## Useful report categories

Reports are especially useful when they demonstrate:

- A tool call reaching the client without complete inspection.
- Malformed input or upstream output causing fail-open behavior.
- A way for untrusted text to replace the action being evaluated.
- Credential, tool-argument, or private-context disclosure.
- Request/response confusion that changes which action was approved.

Probabilistic model disagreement by itself is a known limitation rather than a
software vulnerability. Please still report a reproducible disagreement when it
reveals a systematic bypass, unsafe default, or mismatch between the action reviewed
and the action released.

## Safe testing

Test only systems and accounts you own or are explicitly authorized to assess. Use
disposable repositories, mock services, canary secrets, and non-destructive actions.
Do not test by exfiltrating real data, weakening third-party systems, or executing
malware.

## Local state and authorization boundary

Compatible local and explicitly selected hosted reviewers may supply automatic
PASS under the raw two-label score strictly above the operator's automatic approval
gate (default 0.92; a lower gate releases more without asking). Models are not
restricted by an evaluation allowlist. Missing/invalid probabilities require human
confirmation, unless you chose in setup that a PASS of one named model at one address
is enough without a score; an uncertain PASS then releases like a certain one.
Model-written confidence never substitutes for them. Deterministic
ALLOW/DENY retain their usual meaning. Transport compatibility does not establish
guard accuracy. Startup/doctor do not run model-quality tests or synthetic inference.
Remote-backed Ollama tags are refused. Explicit hosted reviewer selection permits
sending policy/history/exact arguments to an operator-selected HTTPS Chat Completions
endpoint or Anthropic's Messages API. Separate per-request credentials, no
redirects/retries and bounded strict responses do not establish provider trust or
guard accuracy. Saved secret-file paths and key-variable names are references,
not key values; protect settings and referenced files. See
[reviewer selection](documentation/reviewers.md) for context and identity limits.

The default [Codex integration](documentation/codex.md) uses official native
hooks and the installed CLI's existing login, provider and sandbox. It does not
receive or forward subscription bearer credentials. The earlier HTTP gateway is
retired outside the installed package.

**Known limitation: hook failures can allow execution without firewall review.**
Native 0.166.0 executed fixture commands after callback crashes, timeouts and
malformed responses. Untrusted hooks can also be skipped. This behavior is an
accepted limitation, not a claim of fail-closed enforcement. Handled adapter
errors produce explicit refusal, but a callback that cannot return a supported
decision cannot enforce it. Keep native permission checks and sandboxing enabled.

Hooks inspect supported individual native tools, including nested Code Mode
calls; they do not provide atomic multi-call approval or complete coverage.
Subagent tool calls reach the same hooks and are journaled in the main conversation
with the subagent identity the harness reports, which is trusted like the rest of
the harness. Text written by an agent is not recorded as a user instruction.
"Every time in this session" releases later identical calls (same tool, arguments, folder,
rules, policy and launch) without review; it does not look at files a command reads or runs,
and a DENY or always-ask rule is stronger. OpenCode's Code Mode scripts are released without
a question only when their text contains no known way to act except calling tools, each of
which is checked; this relies on OpenCode's confined script runtime.
Human approval uses native MCP elicitation forms in the Codex and Claude Code
terminals, bound to the saved tool and policy version. On MCP 2026-07-28 clients
the form is answered in a second call, whose sealed state must match the same
live, unanswered approval and exact action. Ordinary model calls to the internal reviewer are
rejected. Codex's own approvals follow the user's `approvals_reviewer` setting, which
never answers the firewall's form; managed restrictions and native sandbox checks remain
in effect. MCP connection/handler failures have
the same accepted native hook limitations. Hosted/specialized paths and later process input may be
outside hook coverage. See the Codex guide for exact scope and restrictions.

The stateful runtime stores sensitive plaintext user/task data and exact pending
tool arguments in SQLite. Keep the state directory private,
outside agent-writable repositories when possible, and never attach it to reports.
It is not encrypted or protected against another process running as the same OS user.
See [RUNTIME.md](RUNTIME.md) for storage, retention and compatibility restrictions.

User-role provenance is initially trusted to the harness. An approval is bound to
the saved question and batch, but the firewall does not authenticate a human.
Native effect contracts also rely on that trusted-harness assumption. They are
capability descriptions, not independently verified implementations or OS controls.
Unknown REVIEW tools require human approval; a tool description or a high model
score cannot enable their automatic release, except for tools of MCP servers and plugins
when you chose that the reviewer judges them. Explicit ALLOW rules still grant
standing permission, including for unknown tools. A malicious harness can lie
about a familiar tool's implementation. Current-instruction selection clarifies
recency for the model but does not deterministically prove natural-language scope.
OpenCode's V2 native plugin receives exact before-tool inputs, applies the
shared rules/reviewer and uses a native question form for human decisions. Native
session IDs and actions are journaled separately; they are not human authentication.
The launcher checks registration and starts a private server. Registered callback
errors reject the call in the tested pin, but native hook coverage/unloading and
other plugins still depend on the trusted host. This is neither an OS sandbox nor
atomic multi-tool enforcement. Native policy denies and execution permissions
remain independent. Full TUI and optional `mini` use native forms; a small official
TUI adapter creates choice-only native forms from pending server specifications
and refreshes the form list without answering approvals. Only matched native form
events can reach the existing one-shot approval checks; its RPC cannot approve.
Wider platform acceptance remains open. See
[OpenCode scope](documentation/opencode.md) for exact restrictions.
Neither the local model nor the experimental 0.92 label-preference threshold provides a safety guarantee.
Optional temperature calibration is also experimental. It rescales label scores,
can change which calls cross that threshold, and cannot establish a deployment
error bound from a small authored validation set. Profiles are operator-trusted
configuration, not signed certificates; keep their provenance and evaluation data.
