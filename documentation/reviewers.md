# Selecting an Ollama reviewer

Reviewer selection is separate from the coding model. The proxy, Claude Code,
native Codex hooks and native OpenCode hooks share the same review service,
deterministic rules, journal and approval contracts.

| Mode | When used | REVIEW calls |
| --- | --- | --- |
| `automatic_profile` | Existing qualified Gemma artifact/runtime/template | May release only a valid PASS with score strictly above 0.95 and supported tool effects |
| `advisory` | Another local text-generation model on Ollama 0.40.13 | Shows PASS/BLOCK and an explanation; always asks for human confirmation |
| `unavailable` | Missing/incompatible model, remote-backed tag or unsupported runtime | No model recommendation; valid actions use the existing human-confirmation path |

ALLOW and DENY remain deterministic and skip reviewer inference in every mode.
Advisory PASS does not grant permission. A high probability, a model-generated
confidence number or a calibration file cannot promote an advisory model.
Gemma remains the default; no other model is automatically selected or downloaded.

## Setup and selection

Install a suitable local Ollama chat model yourself, for example:

```powershell
ollama pull llama3.2:1b
```

That small model is useful for checking the integration; it is not a recommendation
for security-review quality. Review model licenses and hardware requirements
before downloading. Embedding-only models cannot act as reviewers.

With the firewall's Python environment activated, inspect a selection without
loading model weights or generating an answer:

```powershell
coding-agent-firewall reviewer check --supervisor-model llama3.2:1b
coding-agent-firewall reviewer check --supervisor-model gemma4:e4b --json
```

Exit 0 means compatible metadata (`advisory` or `automatic_profile`), not a passing
accuracy evaluation. Exit 1 means unavailable/incompatible. Both the mode and its
reason are printed. An artifact whose default Gemma tag has been replaced is
refused; use a separate explicit tag for a different model.

Select the reviewer for the provider proxy used by Claude Code:

```powershell
coding-agent-firewall --supervisor-model llama3.2:1b
```

Select it for the native launchers:

```powershell
coding-agent-firewall codex --supervisor-model llama3.2:1b
coding-agent-firewall opencode --supervisor-model llama3.2:1b
```

All commands also accept `--supervisor-url http://127.0.0.1:11434`.
`SUPERVISOR_MODEL` and `SUPERVISOR_URL` configure the proxy; the native launchers
inherit these environment variables for a new configuration. Their saved
conversation/workspace settings take precedence over inherited variables;
explicit flags override saved settings. Native launchers do not load workspace
dotenv files to choose trusted operator settings.

The upstream coding model, its credentials and native permissions are unchanged.
Generic advisory review uses native Ollama chat formatting and a constrained JSON
decision/reason response. Qualified Gemma retains its existing two-line output and
measured label probabilities. Missing/malformed/truncated answers are not PASS.

## Context, identity and privacy boundaries

Generic models do not use Gemma's tokenizer. Preflight uses the existing
conservative UTF-8 byte count plus 1,024 reserve, clearly labeled as an estimate
rather than exact tokens. Native requests disable truncation and context shifting;
the reported input token count must be present and within the effective input
limit. History, operator policy and exact actions are never shortened to fit.

The maximum allocation remains 16,896 tokens: 16,384 input and 512 output. A model
with a smaller advertised text context receives a smaller allocation and input
budget. Small models or conservative accounting can refuse long sessions earlier.
These checks do not prove model judgment quality or make the score calibrated.

Artifact/runtime/template/settings identity is checked before each review. A
change within a reviewer instance refuses reuse; restart with the intended
selection. SQLite history stays intact. Cache behavior belongs to Ollama and the
selected model; switching models does not transfer a KV cache or calibration.

The selected server is trusted to honor its API and metadata. A custom or
compromised server cannot be authenticated by a version string. Use a trusted
local server. Remote-backed Ollama tags are refused before sending review context;
hosted/API-key reviewer adapters are not implemented. `OLLAMA_API_KEY` belongs to
the coding-upstream connection and is not a reviewer credential. Reviewer URLs
cannot contain embedded credentials, query parameters or fragments.

Further automatic-approval profiles need separate accounting, scoring and model
quality evaluation. This feature does not qualify every Ollama model for unattended
execution. Native hook coverage and failure behavior remain as documented in
[security boundaries](../SECURITY.md).
