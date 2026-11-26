# Selecting a reviewer

Reviewer selection is separate from the coding model. Local Ollama remains the default. The proxy, Claude Code,
native Codex hooks and native OpenCode hooks share the same review service,
deterministic rules, journal and approval contracts.

| State | Meaning | REVIEW calls |
| --- | --- | --- |
| `ready` / `automatic_profile` | Configuration or local metadata checks succeeded; no inference performed | Actual responses still need validation |
| `automatic` | An actual response supplied comparable PASS/BLOCK label probabilities | May release PASS strictly above 0.95 when operator settings and supported tool effects permit |
| `advisory` | Valid recommendation, but required probabilities are absent or unusable | Human confirmation required |
| `unavailable` | Missing model/credential, failed transport or invalid response | No usable recommendation; existing human-confirmation path remains |

ALLOW and DENY remain deterministic and skip reviewer inference. `ask` mode
always requires confirmation. BLOCK and uncertain results request confirmation.
The release gate remains **raw PASS/BLOCK label probabilities normalized over
those two labels, strictly greater than 0.95**; calibration is OFF by default.
This is not a calibrated probability of safety. Model-written confidence is never
substituted for token probabilities. Custom thresholds/contracts are deferred.
Gemma remains the default; no model is automatically selected or downloaded.

## Compatibility across updates

Tested versions are reference evidence, not runtime allowlists. Compatible older
and newer Ollama installations and selected local/hosted models use the same
response checks. An unfamiliar version or unevaluated model alone does not
disable automatic approval. Required data and interfaces still matter: a provider
without comparable PASS/BLOCK probabilities cannot supply the fixed score.

Setup, startup, ordinary `doctor` and `reviewer check` perform configuration or
metadata checks, without loading weights or generating test answers. A new session
does not start compatibility experiments. The first actual review and later reviews
validate their own complete output, token usage and probabilities. They do not
test judgment correctness, calibration or known-answer questions.

The detailed local reference measurements used Ollama **0.40.16**, including the
Gemma tokenizer/template, 16,384-token input boundary, 16,896-token context and
prefix caching. Maintainer live checks and recorded-response contracts are
separate from user startup. See [runtime evidence](../RUNTIME.md#validated-local-deployment).
Two bounded actual Gemma reviews on **0.40.18** also passed exact input accounting
and supplied usable PASS/BLOCK scores. This did not repeat the full context/cache
study or establish judgment quality for that runtime or another model.
Ollama documents a [backward-compatible API](https://docs.ollama.com/api/introduction);
this does not guarantee every future model or custom server behaves correctly.

Use your compatible installed runtime normally. If you need to reproduce the
reference environment, the official [Ollama 0.40.16 archive](https://github.com/ollama/ollama/releases/tag/v0.40.16)
can be extracted separately and started on another loopback port. This is optional;
the firewall never silently upgrades, downgrades or changes updater settings.
A missing required feature gets a specific error, rather than a demand to install
the newest release. Broken interception cannot be repaired by a human-only reviewer.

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

Exit 0 means configuration/metadata checks succeeded, not a passing accuracy evaluation. Exit 1 means unavailable/incompatible. Both the mode and its
reason are printed. A model artifact or relevant accounting settings changed during use require a restart with the intended selection.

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
Local review uses native Ollama chat formatting and the existing two-line PASS/BLOCK output contract. The fixed score requires both labels at the same generated position; split labels or missing alternatives cannot produce an automatic score. Missing/malformed/truncated answers are not PASS.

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

Artifact/template/accounting-settings identity is checked before each review. A
relevant change within a reviewer instance refuses reuse; a runtime version change alone does not invalidate it; restart with the intended
selection. SQLite history stays intact. Cache behavior belongs to Ollama and the
selected model; switching models does not transfer a KV cache or calibration.

The selected server is trusted to honor its API and metadata. A custom or
compromised server cannot be authenticated by a version string. Use a trusted
local server. Remote-backed Ollama tags are refused before sending review context;
select a hosted provider explicitly instead. `OLLAMA_API_KEY` belongs to
the coding-upstream connection and is not a reviewer credential. Reviewer URLs
cannot contain embedded credentials, query parameters or fragments.

Model recommendations need separate maintainer quality evaluations. The runtime checks interface compatibility and required data, not model judgment quality; selecting a model does not certify unattended execution. Native hook coverage and failure behavior remain as documented in
[security boundaries](../SECURITY.md).


## Optional hosted API-key review

Explicitly selecting mistral, bedrock or openai-compatible permits sending
operator policy, retained user instructions/history and exact proposed tool
arguments to that provider. These can contain private code or secrets. No action
redaction or history truncation silently changes what is reviewed. Provider data
handling and billing policies apply. Native launches print a hosted-data warning;
your coding provider/login and native permission checks remain separate.

The shared adapter uses documented OpenAI-compatible Chat Completions with
Bearer-key authentication. This is a common interface, not a universal standard
for every vendor. Native Anthropic/Gemini APIs, SigV4 and vendors requiring a
different authentication header are outside this adapter. No LiteLLM, OpenAI SDK
or AWS SDK is required. See [Bedrock's official interface](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-chat-completions.html)
and [Mistral's API](https://docs.mistral.ai/api).

Store keys in your operator environment or an explicitly selected private dotenv
file. Defaults are MISTRAL_API_KEY, AMAZON_BEDROCK_API_KEY (also accepts
AWS_BEARER_TOKEN_BEDROCK), and SUPERVISOR_API_KEY for a generic endpoint.
The --supervisor-key-env MY_REVIEW_KEY option selects a variable NAME, allowing
a dedicated reviewer key. Never pass the key value on the command line.

For example, with your environment activated and the matching key in .env:

```powershell
coding-agent-firewall reviewer check --supervisor-provider mistral --supervisor-model ministral-3b-2512 --supervisor-env-file .env
coding-agent-firewall opencode --supervisor-provider mistral --supervisor-model ministral-3b-2512 --supervisor-env-file .env
```

Bedrock uses the API-key-compatible Mantle endpoint by default:

```powershell
coding-agent-firewall codex --supervisor-provider bedrock --supervisor-model minimax.minimax-m2.5 --supervisor-region us-east-1 --supervisor-env-file .env
```

For proxy use, the same reviewer flags follow coding-agent-firewall directly.
For another compatible vendor, supply its operator-approved HTTPS base URL:

```powershell
coding-agent-firewall --supervisor-provider openai-compatible --supervisor-url https://PROVIDER.example/v1 --supervisor-model MODEL --supervisor-env-file .env
```

These are configuration examples and functional integration profiles, not model
quality recommendations. The native launchers save provider/model/URL/region and
credential references, never key values. Subsequent OpenCode launches and guarded
Codex resume retain that selection. Changing providers clears inherited endpoint,
model, format and custom key-variable selections unless explicitly supplied for
the new provider. Key rotation in the selected file takes effect on a later
review; protect that file and operator settings against agent modification.

Native clients do not automatically read the coding workspace's .env.
The --supervisor-env-file option is an explicit operator choice, read only for the
selected reviewer credential; it is not loaded into the coding process environment.
A selected variable in that explicit file takes precedence over the same variable
in the process environment, so a separate review-key file can override a coding key.
The proxy also supports SUPERVISOR_PROVIDER, SUPERVISOR_ENV_FILE,
SUPERVISOR_KEY_ENV, SUPERVISOR_REGION and SUPERVISOR_FORMAT environment settings.

The reviewer check command performs no inference. For hosted profiles it validates
local configuration/key availability, NOT authentication or model availability.
Actual review records the returned model and token usage. Model aliases/server
metadata are not cryptographic identity guarantees.

Mistral defaults to json_schema; Bedrock and generic profiles default to
json_object. An endpoint needing another supported mode can use
--supervisor-format json_schema, json_object or text. Text mode still demands a
strict two-line PASS/BLOCK response (strict decision/reason JSON is also accepted). There are no automatic format retries or
provider/model fallbacks. Extra fields, refusals, tool calls, truncated answers and
invalid/missing token usage do not become recommendations.

Hosted review retains the conservative input guard and explicit 512-token output
cap. In `auto` mode the actual request asks for `logprobs` and `top_logprobs=20`.
Comparable label probabilities can supply the same fixed gate; missing alternatives,
split labels or misaligned tokens require confirmation. In `ask` mode probabilities
are not requested. If an endpoint rejects probability options, select `ask` for
recommendations with human confirmation. There is no billable format/option retry
or invented score. No local model download is needed.

Keep the proxy on loopback: anyone who can access an unauthenticated exposed
proxy may consume its configured provider credentials. Normal use has no built-in
dollar spending cap; use provider billing controls and monitor usage. API errors,
rate limits and timeouts produce unavailable review without automatic retries.
