# Coding Agent Firewall Proxy

Coding Agent Firewall Proxy is an experimental application-layer proxy that
inspects AI coding-agent tool calls before they are returned to the agent. A
user-configured supervisor model classifies each proposed action as `PASS` or
`BLOCK`.

>Kindly note that this project does not provide any guarantee of any kind and is not responsible for any harm caused, kindly use at your own responsibility.

> [!WARNING]
> This is development-preview research software, not a production security
> boundary. It does not replace a sandbox, least-privilege credentials, backups,
> network controls, or the coding harness's own permission system. Keep native
> approval prompts enabled when testing it.


## Current scope

| Capability | Current status |
| --- | --- |
| Anthropic-compatible `/v1/messages` | Non-streaming responses and buffered Anthropic SSE streams |
| OpenAI-compatible `/v1/chat/completions` | Non-streaming responses and buffered OpenAI SSE streams |
| Supervisor backends | Local Ollama chat and generic OpenAI-compatible chat-completions endpoints |
| Tool-call handling | Every recognized tool call in a response is checked before that response is released |
| Default network binding | Loopback only: `127.0.0.1:8080` |
| Bundled supervisor model | None |
| Published training/evaluation data | None in the initial public preview |
| Production support | None |

The proxy does not currently support the OpenAI Responses API, arbitrary harness
transports, operating-system event interception, or actions that bypass the
configured model-provider endpoint.

For both supported streaming protocols, "streaming" means buffer, inspect, then
replay: the proxy receives the complete SSE response, validates its completion,
reconstructs every tool call, obtains all supervisor decisions, and only then
releases the original bytes. This preserves the security boundary but does not
provide token-by-token latency to the client.

## How it works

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
Proxy extracts the call and queries the configured supervisor
    |
    +-- PASS  -> original upstream response is returned
    `-- BLOCK -> HTTP 403; proposed tool call is withheld
```

The proxy currently reconstructs context from each request. It is context-aware but
does not yet maintain an independent trusted session ledger. The supervisor receives
three proxy-owned sections:

```text
[USER_PREFERENCES]
...
[AGENT_STATE]
...
[PROPOSED_ACTION]
...
```

Reserved section markers inside untrusted values are escaped so they cannot replace
the authoritative proposed-action section. The surrounding user, agent, repository,
and tool-result text nevertheless remains untrusted input to a probabilistic model.

## Installation

Requirements:

- Python 3.10 or newer.
- A reachable OpenAI- or Anthropic-compatible upstream model provider.
- A user-supplied supervisor exposed through Ollama or a generic
  OpenAI-compatible chat-completions endpoint.

Create a virtual environment and install the package:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
```

For development and tests:

```powershell
python -m pip install -e ".[dev]"
python -m pytest -q
```

Copy `.env.example` to `.env`, then configure the endpoints and models for your
environment. `.env` is ignored by Git and must never contain a credential that is
committed, pasted into an issue, or included in a log.

No model weights are bundled. The local `Modelfile` is retained as an experimental
template, but its `FROM` path refers to an excluded local GGUF. Supply and review your
own compatible model before using it. A general chat model may ignore the required
decision contract and must not be assumed safe merely because it runs locally.

Start the proxy:

```powershell
coding-agent-firewall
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
| `SUPERVISOR_URL` | `http://localhost:11434` | Ollama or generic OpenAI-compatible supervisor base URL |
| `SUPERVISOR_MODEL` | `supervisor-proxy:latest` | Supervisor model tag or identifier; the default model is not bundled |
| `UPSTREAM_OPENAI_URL` | `http://localhost:11434` | OpenAI-compatible upstream base URL |
| `UPSTREAM_ANTHROPIC_URL` | `https://api.anthropic.com` | Anthropic-compatible upstream base URL |
| `OLLAMA_API_KEY` | empty | Bearer token for a remote Ollama-compatible supervisor |
| `MOCK_UPSTREAM` | `False` | Use deterministic mock upstream responses for development |
| `UPSTREAM_TIMEOUT_SECONDS` | `120` | Timeout for OpenAI- and Anthropic-compatible upstream requests |
| `SUPERVISOR_TIMEOUT_SECONDS` | `45` | Timeout for supervisor decisions |
| `CORS_ALLOWED_ORIGINS` | empty | Comma-separated browser origins; CORS is disabled when empty |
| `CODING_AGENT_FIREWALL_ENV_FILE` | empty | Optional explicit `.env` path; otherwise the working-directory `.env` is used |
| `MIDDLEWARE_HOST` | `127.0.0.1` | CLI bind address |
| `MIDDLEWARE_PORT` | `8080` | CLI bind port |

The supervisor is instructed to return exactly one of:

```json
{"decision": "PASS"}
```

```json
{"decision": "BLOCK"}
```

The supervisor response must be a complete JSON object containing only one exact
`PASS` or `BLOCK` decision. Requests fail closed on supervisor, response-validation,
or tool-call reconstruction errors.

## Experimental Claude Code integration

Claude Code can be pointed at the proxy by setting its Anthropic base URL rather than
launching it directly through Ollama:

```powershell
$env:ANTHROPIC_AUTH_TOKEN = "ollama"
$env:ANTHROPIC_API_KEY = ""
$env:ANTHROPIC_BASE_URL = "http://127.0.0.1:8080"
claude --model your-upstream-model
```

This path is not currently release-ready. In a live test, the historical fine-tuned
supervisor handled a short isolated `git status` case but produced free-form prose or
another tool-like response under real Claude Code context. The proxy failed closed
with HTTP 403, which Claude Code misleadingly displayed as `Please run /login`.
Authentication was not the underlying failure.

The proxy answers Claude Code's lightweight `GET`/`HEAD /api/hello` capability
probe locally with HTTP 200. This compatibility response only prevents a harmless
404; it is not client authentication and does not assert that either configured
model backend is healthy.

The historical supervisor was trained on short fictional tool traces whose names,
serialization, and context differed from deployed `Bash`, `PowerShell`, `Read`,
`Write`, and `Edit` traffic. Those weights are retired and will not be released.



## Repository layout

```text
coding_agent_firewall_proxy/
    cli.py                 Installed command and secure loopback defaults
    config.py              Non-overriding project .env loader
    middleware.py          OpenAI/Anthropic proxy and tool-call inspection
    supervisor_prompt.py   Canonical guarded prompt construction
scripts/                   Experimental training, evaluation, and manual checks
tests/                     Automated unit tests
Modelfile                  Experimental local Ollama template; weights not included
pyproject.toml             Package metadata, dependencies, and CLI entry point
```

The tracked data, training, and evaluation scripts are historical experimental
work, not a supported retraining recipe. Their optional ML dependencies are
intentionally excluded from the public installation metadata. Do not use them to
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
