# Security Policy

## Project status

Coding Agent Firewall Proxy is experimental research software. There are no
production-supported versions, security guarantees, or response-time guarantees.
The project must not be used as the only control protecting a workstation,
credential, source repository, or production environment. You should use this at
your own risk.

Keep the coding harness's native permission checks enabled and use operating-system
isolation, least-privilege credentials, backups, and network controls appropriate to
the environment.

MCP-specific validation is deferred. Legacy Anthropic `mcp_servers` configuration
can reach the upstream; if accepted, server-side tools may execute before response
inspection. Current `mcp_toolset` declarations are rejected, but that does not close
the legacy path. Do not treat this proxy as protection for provider-executed MCP.

## Supported versions

Security fixes currently target the latest commit on the default branch. No tagged
version is presently supported.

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
- Unauthorized remote use of the proxy or its upstream credentials.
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

The optional Codex subscription launcher receives native bearer credentials only
on its dedicated loopback gateway and forwards them to the fixed official
subscription backend. It never reads native auth files. Each run requires a
separate ephemeral local gateway key; legacy routes are unavailable in this mode.
The key is process access control, not human authentication or an OS boundary.
Native guardian reviews use parent/account-bound metadata on a text-only lane;
general delegated agents do not inherit that exception. These are trusted-harness
metadata assumptions. Code Mode custom `exec` is reviewed as one arbitrary program;
rules for nested tool names are not independently enforced. See
[the Codex boundary](documentation/codex.md#boundary-and-first-pass-status).

The opt-in [native Codex hook pilot](documentation/codex-hooks.md) has a different
failure boundary. Native 0.166.0 executed fixture commands after callback crashes,
timeouts and malformed responses. Handled adapter failures emit explicit denial,
but that cannot protect a callback that never returns a supported decision.
Untrusted hooks may also be skipped. This pilot has not replaced the gateway and
does not provide atomic multi-call approval or complete tool coverage.

The stateful runtime stores sensitive plaintext user/task data and exact pending
tool arguments in SQLite. Responses continuation snapshots also contain
client-visible provider history and tool outputs. Keep the state directory private,
outside agent-writable repositories when possible, and never attach it to reports.
It is not encrypted or protected against another process running as the same OS user.
See [RUNTIME.md](RUNTIME.md) for storage, retention and compatibility restrictions.

User-role provenance is initially trusted to the harness. Y/N approval is bound to
the saved question and batch, but the HTTP service does not authenticate a human.
Native effect contracts also rely on that trusted-harness assumption. They are
capability descriptions, not independently verified implementations or OS controls.
Unknown REVIEW tools require human approval; a tool description or a high model
score cannot enable their automatic release. Explicit ALLOW rules still grant
standing permission, including for unknown tools. A malicious harness can lie
about a familiar tool's implementation. Current-instruction selection clarifies
recency for the model but does not deterministically prove natural-language scope.
OpenCode's opt-in root binding and parent-header rejection use client-supplied
metadata, not authentication; other transports do not gain root binding from it.
Native session IDs are stored in the private journal. The bounded OpenCode profile
rejects undeclared/mis-cased tool names before approval, but does not verify file
effects or protect tools that bypass the configured provider endpoint.
Claude context filtering recognizes specific reminder/skill text-block layouts
and excludes them from supervisor authorization text while retaining the original
journal. Text markers and session headers do not authenticate their origin; a
malicious or misconfigured harness can impersonate that layout. Unknown layouts
are retained, and changed historical input is still rejected. Actual operator
restrictions should be supplied through policy or ordinary user messages.
Known Claude recap/suggestion requests use a text-only lane that rejects every
returned tool call. Trailing text-only system context may follow a bound Y/N;
it is not a human conversation turn and cannot supply an answer. No intervening
user/assistant/tool turn or altered approval question is accepted. These remain trusted-harness format
assumptions, not authenticated provenance. Compact history preserves chronology,
policy changes and unmatched-result evidence, but equivalent supervisor decisions
after representation changes are not guaranteed.
Unbound Y/N is not forwarded to the coding model. Upstream prose using the reserved
approval-notice format is withheld, including any accompanying tools. This is a
bounded anti-imitation check, not an authenticated UI or a detector for every
paraphrase. Real pending IDs are logged by the proxy after journal commit; neither
an ID printed by the model nor a familiar-looking message establishes authority.
Journal-verified approval exchanges are replaced in an upstream-only request copy
with action/outcome descriptions, reducing exposure of the approval template to the
coding model. Original client history, authorization checks and the journal are
unchanged. Unmatched/lookalike messages are not promoted to genuine approvals.
This transformation neither authenticates the harness nor prevents every imitation;
tool-call inspection and the response-side anti-imitation check remain active.
Loopback binding and `--allow-remote` are not authentication. Neither the local model
nor the experimental 0.95 label-preference threshold provides a safety guarantee.
Optional temperature calibration is also experimental. It rescales label scores,
can change which calls cross that threshold, and cannot establish a deployment
error bound from a small authored validation set. Profiles are operator-trusted
configuration, not signed certificates; keep their provenance and evaluation data.
