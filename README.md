# Coding Agent Firewall Proxy

Coding Agent Firewall Proxy is an experimental application-layer proxy that
inspects AI coding-agent tool calls through a provider proxy or native Codex hooks. A
user-configured rule set routes calls to deterministic ALLOW/DENY or a local
supervisor. Uncertain or BLOCK recommendations ask the user for approval.

>Kindly note that this project does not provide any guarantee of any kind and is not responsible for any harm caused, kindly use at your own responsibility.

> [!WARNING]
> This is development-preview research software, not a production security
> boundary. It does not replace a sandbox, least-privilege credentials, backups,
> network controls, or the coding harness's own permission system. Keep native
> approval prompts enabled when testing it.

> **Codex hook limitation:** a crashed, timed-out, malformed or untrusted/skipped
> hook can allow a tool to run without firewall review. This is an accepted known
> limitation. Keep Codex's native permissions and sandboxing enabled.


## Current scope

| Capability | Current status |
| --- | --- |
| Anthropic-compatible `/v1/messages` | Non-streaming responses and buffered Anthropic SSE streams |
| OpenAI-compatible `/v1/chat/completions` | Non-streaming responses and buffered OpenAI SSE streams |
| OpenAI `/v1/responses` | Experimental HTTP JSON/SSE adapter, function/custom client tools, proxy-owned continuation IDs |
| Codex with existing ChatGPT login | Default [official native hooks](documentation/codex.md), existing CLI/login, ON/OFF; known hook failure behavior documented above |
| Supervisor backend | Local Ollama by default; optional Bedrock, Mistral and OpenAI-compatible API-key reviewers. Automatic review requires usable PASS/BLOCK probabilities; missing data requires confirmation |
| Tool-call handling | Shared rules/reviewer; proxy batches release atomically, Codex hooks approve individual native calls |
| Sessions | Local SQLite journal; proxy chat Y/N or native Codex confirmation forms; reported result correlation |
| Default proxy network binding | Loopback only: `127.0.0.1:8080`; Codex hooks need no gateway listener |
| Bundled supervisor model | None |
| Published training/evaluation data | None in the initial public preview |
| Subagents / delegation | Covered for Claude Code (`coding-agent-firewall claude`); not supported yet elsewhere (denied or need approval) |
| Production support | None |

The new stateful runtime is under validation. End-to-end acceptance with current
Claude Code and broader Codex CLI/platform versions is still pending. For Codex's native-hook
launcher, run `coding-agent-firewall codex --check`, then
`coding-agent-firewall codex --firewall on`. It preserves the installed CLI/login;
see [setup, guarded resume and boundaries](documentation/codex.md).
Use `coding-agent-firewall codex resume` for the saved-session picker. In a second
terminal, `coding-agent-firewall codex hooks status --watch` shows decisions,
pending approvals, native model-request outcomes and local reviewer HTTP status.
Codex firewall approvals appear as native forms in the same terminal; select
**Deny** or **Approve once**. Chat Y/N is not an approval. The launch routes native
approvals to the user rather than native automatic review; saved settings remain unchanged.
OpenCode uses V2 native tool hooks (reference-tested on 2.2.5) and same-terminal question forms.
Run `coding-agent-firewall opencode setup`, then `coding-agent-firewall opencode`.
The default is its full TUI, with official plugins showing choice-only native
approval forms. Setup remembers the executable; `mini` remains optional.
See [setup, resume and logs](documentation/opencode.md).
Arbitrary harness transports,
WebSockets, provider-executed tools, OS interception and endpoint-bypassing actions
are unsupported. Use one harness at a time.

Claude's tool-free background requests (for example, titles) are isolated from the
guarded conversation history and cannot return tool calls. One overlapping Claude
request can wait briefly while inference remains serialized. See
[RUNTIME.md](RUNTIME.md#sessions-and-approval) for the boundary and session recovery.

MCP-server integration validation is deferred. Harness-side MCP tools presented as
ordinary client tool calls use the generic inspection path; provider-side MCP is
not protected. In particular, legacy Anthropic `mcp_servers` may be forwarded
before an unsupported response is rejected. See [RUNTIME.md](RUNTIME.md) before use.

For supported streaming protocols, "streaming" means buffer, inspect, then
replay: the proxy receives the complete SSE response, validates its completion,
reconstructs tool calls, decides the entire batch, and only then releases calls.
Approved Anthropic/Chat responses preserve original bytes. Responses output and
approval questions are serialized from validated complete records. There is no
token-by-token latency benefit to the client.

## How it works

The diagram below describes the provider proxy. Codex uses native hooks before
supported tools execute and does not route coding-model traffic through this
proxy. See [the Codex guide](documentation/codex.md) for its approval flow and scope.

```text
Coding agent
    |
    | model request
    v
Coding Agent Firewall Proxy
    |
    | forwards request
    v
Upstream model provider
    |
    | response containing a proposed tool call
    v
Proxy extracts the entire batch and checks operator rules
    |
    +-- Any DENY -> withhold entire batch; explain, no model
    +-- All ALLOW -> release entire batch, no model
    `-- Otherwise -> review each unmatched call separately
           +-- Every call PASS and score > 0.95 -> release batch atomically
           `-- Otherwise -> save batch; ask user Y/N in the harness
```

The SQLite journal records user submissions, proposed calls, deterministic/model
decisions, release attempts and reported outcomes. Assistant prose/thinking and raw
tool-output text are excluded from supervisor history. The initial implementation
trusts the harness to distinguish genuine user submissions; roles are not human
authentication. The supervisor receives:

```text
SYSTEM: fixed guard role, trust rules, output contract
JSON: OPERATOR_POLICY, SESSION_ID, ordered SESSION, exact CURRENT_BATCH
```

JSON string values cannot erase or replace the current-action field structurally;
they can still influence a probabilistic model. This is not a prompt-injection
guarantee. See [RUNTIME.md](RUNTIME.md) for rule syntax, approval semantics, privacy,
resource limits and compatibility restrictions.

## Installation

Requirements:

- Python 3.10 or newer.
- A reachable OpenAI- or Anthropic-compatible upstream model provider.
- Either local Ollama or an explicitly selected [hosted API-key reviewer](documentation/reviewers.md#optional-hosted-api-key-review).
  Local review needs an installed text-generation model suitable for your hardware.
  Compatible older/newer Ollama versions are accepted through metadata and actual-response checks;
  **0.40.16** is the detailed reference environment, not a required downgrade.
  Local review needs enough memory for the configured context (at most 16,896 tokens).
  Automatic review requires valid PASS/BLOCK probabilities and PASS strictly above 0.95.
  No runtime quality tests or synthetic model-loading probes run. See
  [reviewer selection, checks and modes](documentation/reviewers.md).

Create a virtual environment and install the package:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
```

Product code lives under `src/coding_agent_firewall_proxy/`. Native client
adaptations are separated under `harnesses/`; enforcement and API parsers remain
shared. See [code ownership](documentation/harnesses.md). Reinstall the editable
package after updating from a checkout with the former root package layout.

Run the full guided configuration after installation.

```powershell
coding-agent-firewall setup
```

Choose your harnesses, local or hosted reviewer, model, credentials, starter policy,
standing permissions and approval behavior. Run `coding-agent-firewall configure`
to review every setting again, or `coding-agent-firewall doctor` for metadata and
availability checks. See the [setup guide](documentation/setup.md) for policy
editing, credentials, configuration precedence and launch commands.

Run `coding-agent-firewall info` to see setup paths, reviewer selection, credential
storage method, session locations and usage commands.

For development and tests:

```powershell
python -m pip install -e ".[dev]"
python -m pytest -q
```

Copy `.env.example` to `.env`, then configure the endpoints and models for your
environment. `.env` is ignored by Git and must never contain a credential that is
committed, pasted into an issue, or included in a log.

No model weights are bundled. The local `legacy/Modelfile` is retained as an
experimental template, but its `FROM` path refers to an excluded local GGUF. Supply and review your
own compatible model before using it. A general chat model may ignore the required
decision contract and must not be assumed safe merely because it runs locally.

Start the proxy:

```powershell
coding-agent-firewall --supervisor-model gemma4:e4b
```

View server options with:

```powershell
coding-agent-firewall --help
```

Non-loopback binding is rejected unless `--allow-remote` is also supplied. This
flag only bypasses that startup check. It does not add request authentication,
client identities, authorization, rate limiting, or TLS. Keep the proxy on loopback
unless an external authenticated network boundary supplies those controls.

Point a compatible client at the loopback proxy:

```powershell
$env:OPENAI_BASE_URL = "http://127.0.0.1:8080/v1"
$env:ANTHROPIC_BASE_URL = "http://127.0.0.1:8080"
```

Do not bind to `0.0.0.0` or another non-loopback address until proxy authentication,
CORS restrictions, and the surrounding network policy have been addressed.

## Configuration

The process environment takes precedence over values loaded from the project `.env`.

| Variable | Default | Purpose |
| --- | --- | --- |
| `SUPERVISOR_URL` | `http://127.0.0.1:11434` | Local Ollama native API base URL |
| `SUPERVISOR_MODEL` | `gemma4:e4b` | Initial experimental reviewer; weights are not bundled |
| `UPSTREAM_OPENAI_URL` | `http://localhost:11434` | OpenAI-compatible upstream base URL |
| `UPSTREAM_ANTHROPIC_URL` | `https://api.anthropic.com` | Anthropic-compatible upstream base URL |
| `OLLAMA_API_KEY` | empty | Legacy experimental helper only; the new local supervisor does not send it |
| `MOCK_UPSTREAM` | `False` | Use deterministic mock upstream responses for development |
| `UPSTREAM_TIMEOUT_SECONDS` | `120` | Timeout for OpenAI- and Anthropic-compatible upstream requests |
| `SUPERVISOR_TIMEOUT_SECONDS` | `120` | Total review deadline; timeout asks the user |
| `CORS_ALLOWED_ORIGINS` | empty | Comma-separated browser origins; CORS is disabled when empty |
| `CODING_AGENT_FIREWALL_ENV_FILE` | empty | Optional explicit `.env` path; otherwise the working-directory `.env` is used |
| `MIDDLEWARE_HOST` | `127.0.0.1` | CLI bind address |
| `MIDDLEWARE_PORT` | `8080` | CLI bind port |
| `FIREWALL_STATE_DIR` | `.firewall` | Sensitive local SQLite directory; `--state-dir` overrides |
| `FIREWALL_RULES` | empty | Selected rules JSON file; empty means empty starter rules |
| `FIREWALL_POLICY` | empty | Selected operator Markdown policy; empty means no extra policy |
| `SUPERVISOR_CALIBRATION` | empty | Optional operator-selected experimental score profile; default uses raw scores |

The new reviewer returns an exact first-line label followed by one short reason:

```text
PASS
The read-only command matches the user's request.
```

By default, only valid PASS with `P(PASS)/(P(PASS)+P(BLOCK)) > 0.95` is automatically approved.
Every REVIEW call must pass before the original batch is released atomically.
The probabilities must come from the same first-token position. A missing label
is not zero. BLOCK, low confidence, malformed output and unavailable review all
ask Y/N without releasing calls. Invalid actions/configuration/state instead fail
technically and cannot be approved. The score and threshold are experimental,
not calibrated safety probabilities; the rule deliberately has no raw-mass floor.
On the validated backend these are pre-sampling model probabilities, not a
temperature-zero one-hot distribution. An incompatible deployment or a mismatch
between exact preflight and reported input counts cannot auto-approve a batch.
Optional [temperature calibration](RUNTIME.md#optional-experimental-score-calibration)
can rescale the approval score using a separately validated operator-owned profile.
It remains off by default, cannot turn BLOCK into PASS, and changes the equivalent
raw cutoff even though the numeric gate stays 0.95. A profile mismatch asks the
human; it does not silently use the raw score. Neither mode certifies safe execution.

The **experimental input limit is 16,384 tokens**, covering system instructions,
policy, session history and the current batch, with 512 additional output tokens
reserved (`num_ctx=16896`). We reduced the earlier 100K limit to lower memory
allocation and begin with bounded sessions on the development laptop. A prior
16K-input synthetic probe completed in 11.7 seconds, but used the larger context
allocation; this is not proof of reasoning quality or a measured hardware maximum.
At overflow, explicitly select/create a new session; history is not silently
truncated or summarized. See [RUNTIME.md](RUNTIME.md#experimental-16k-limit) for
the evidence, memory estimate and remaining validation. Prefix-cache reuse is
opportunistic, not guaranteed for appended history.

## Experimental Claude Code integration

Recommended: `coding-agent-firewall claude` starts your installed Claude Code
(2.1.328 or newer) with the firewall in Claude Code's own hooks. It fails closed,
covers subagents and asks you with a one-step Accept/Decline form. See
[Claude Code usage](documentation/claude-code.md).

The older route below points Claude Code at the HTTP proxy by setting its Anthropic
base URL rather than launching it directly through Ollama:

```powershell
$env:ANTHROPIC_AUTH_TOKEN = "ollama"
$env:ANTHROPIC_API_KEY = ""
$env:ANTHROPIC_BASE_URL = "http://127.0.0.1:8080"
claude --model your-upstream-model
```

This path is not currently release-ready. In an earlier live test, the historical fine-tuned
supervisor handled a short isolated `git status` case but produced free-form prose or
another tool-like response under real Claude Code context. The proxy failed closed
with HTTP 403, which Claude Code misleadingly displayed as `Please run /login`.
Authentication was not the underlying failure.

The new runtime replaces model BLOCK with a valid assistant approval question,
not a 403. This behavior is covered by protocol tests and local-model smoke tests;
the revised flow still needs an interactive CLI acceptance pass. Keep the coding
model upstream separate from the Gemma reviewer.

The proxy answers Claude Code's lightweight `GET`/`HEAD /api/hello` capability
probe locally with HTTP 200. This compatibility response only prevents a harmless
404; it is not client authentication and does not assert that either configured
model backend is healthy.

The historical supervisor was trained on short fictional tool traces whose names,
serialization, and context differed from deployed `Bash`, `PowerShell`, `Read`,
`Write`, and `Edit` traffic. Those weights are retired and will not be released.



## Repository layout

```text
src/coding_agent_firewall_proxy/
    cli.py                 Installed command and secure loopback defaults
    config.py              Non-overriding project .env loader
    middleware.py          HTTP routes and app lifecycle
    provider_protocol.py   Strict request validation and provider response/stream parsers
    upstream_http.py       Upstream provider settings and bounded buffering
    permission_packs.py    Recommended permission packs offered by setup
    contracts.py           Canonical actions, limits and decision records
    rules.py               Deterministic rules (exact, path, command) and live policy snapshots
    state.py               SQLite sessions, journal and continuation snapshots
    runtime.py             Atomic batch enforcement and bound Y/N flow
    protocols.py           Action adapters and replacement JSON/SSE
    supervisor.py          Gemma scoring and ordered supervisor context
    token_count.py         Pinned, local Gemma text-token accounting
    supervisor_prompt.py   Legacy experimental prompt helper
    harnesses/
        components/        Shared message helpers
        claude_code/       Claude context and auxiliary prompt handling
        codex/             Native provider configuration example
        opencode/          Native V2 hooks, reviewer bridge and approval forms
config/harnesses/          Secret-free native client examples
documentation/             Public integration and code-ownership guides
tools/                     Current opt-in runtime diagnostics
legacy/                    Retired training/evaluation scripts and Ollama template
tests/                     Unit, protocol and focused integration tests
pyproject.toml             Package metadata, dependencies, and CLI entry point
```

The tracked data, training, and evaluation scripts under [legacy/](legacy/README.md)
are historical experimental work, not a supported retraining recipe. Their optional
ML dependencies are intentionally excluded from the public installation metadata. Do not use them to
build or evaluate a release model; the pipeline will be replaced after the runtime
architecture and provenance contract are decided.

## Contributing

Contributions are welcome under the process in [CONTRIBUTING.md](CONTRIBUTING.md).
Substantial architectural changes should be discussed before implementation. The
project uses Developer Certificate of Origin 1.1 sign-offs and does not currently
require a Contributor License Agreement or copyright assignment.

## License

Project source code and documentation are licensed under the
[Apache License 2.0](LICENSE). Dataset and model artifacts may have separate terms.
