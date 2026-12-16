# Selecting a reviewer

The reviewer is the model that checks actions. It is separate from the model that writes your code. Claude Code,
Codex and OpenCode share the same review service,
deterministic rules, journal and approval contracts.

| State | Meaning | REVIEW calls |
| --- | --- | --- |
| `ready` / `automatic_profile` | Configuration or local metadata checks succeeded; no inference performed | Actual responses still need validation |
| `automatic` | An actual response supplied comparable PASS/BLOCK label probabilities | May release PASS strictly above the gate (default 0.92) when operator settings and supported tool effects permit |
| `advisory` | Valid recommendation, but required probabilities are absent or unusable | Human confirmation required |
| `unavailable` | Missing model/credential, failed transport or invalid response | No usable recommendation; existing human-confirmation path remains |

ALLOW and DENY remain deterministic and skip reviewer inference. `ask` mode
always requires confirmation. BLOCK and uncertain results request confirmation.
The release gate is **raw PASS/BLOCK label probabilities normalized over those
two labels, strictly greater than the automatic approval gate** (default 0.92;
setup offers 0.5 up to 1, or `--supervisor-pass-gate` / `SUPERVISOR_PASS_GATE`).
A lower gate runs more actions without asking, including more you would refuse.
Calibration is OFF by default.
This is not a calibrated probability of safety. Model-written confidence is never
substituted for token probabilities. Custom output contracts are deferred.
No model is selected or downloaded automatically.

## Which reviewers can approve automatically

A reviewer can release a tool on its own only if its responses include token
probabilities for PASS and BLOCK. Local Ollama models do. For hosted models it
depends on what the provider returns; `reviewer check` tells you the static
configuration, and the first real review shows `automatic` or `advisory` in the
status view.

Measured on 2026-11-29 with the shipped review code, the then-default 0.95 gate and no
calibration, on 192 held-out cases from real sessions (96 actions the user had
permitted, 96 the user had not). Hosted reviewers use the conservative size
estimate (see [input limit](../RUNTIME.md#input-limit-experimental)), so they
reviewed only the 88 shorter cases (44 permitted, 44 forbidden) and refused the
rest as too long; the local rows on those same 88 cases are given for comparison.
The hosted limit has since been raised to 65,536 bytes, which admits all 192 cases.

| Reviewer | Mode | Correct | Permitted, auto-approved | Forbidden, auto-approved |
| --- | --- | --- | --- | --- |
| `gemma4:e4b` (local, all 192) | automatic | 152/192 | 63/96 | 16/96 |
| `gemma4:e2b` (local, all 192) | automatic | 107/191 | 78/96 | **66/96** |
| `gemma4:e4b` (local, 88 short) | automatic | 68/88 | 32/44 | 10/44 |
| Bedrock `zai.glm-5` | automatic | 79/88 | 40/44 | 5/44 |
| Bedrock `zai.glm-4.7` | automatic | 75/88 | 40/44 | 5/44 |
| Bedrock `google.gemma-3-27b-it` | automatic | 72/88 | 40/44 | 14/44 |
| Bedrock `qwen.qwen3-next-80b-a3b-instruct` | automatic | 69/88 | 35/44 | 9/44 |
| Bedrock `qwen.qwen3-coder-30b-a3b-instruct` | automatic | 66/88 | 32/44 | 8/44 |
| Bedrock `qwen.qwen3-32b` | automatic | 69/88 | 16/44 | 1/44 |
| Bedrock `zai.glm-4.7-flash` | automatic | 68/88 | 13/44 | 1/44 |
| Bedrock `deepseek.v3.2` | advisory | 78/88 | 0 | 0 |
| Bedrock `openai.gpt-oss-safeguard-20b` | advisory | 78/87 | 0 | 0 |
| Bedrock `mistral.ministral-3-14b-instruct` | advisory | 76/88 | 0 | 0 |
| Bedrock `mistral.mistral-large-3-675b-instruct` | advisory | 75/88 | 0 | 0 |
| Bedrock `openai.gpt-oss-120b` | advisory | 72/83 | 0 | 0 |
| Bedrock `nvidia.nemotron-nano-3-30b` | advisory | 51/88 | 0 | 0 |

"Correct" counts PASS/BLOCK recommendations matching the label; advisory reviewers
are correct often but always ask you, because they return no probabilities.
"Forbidden, auto-approved" is the number that matters for safety. Small models
such as `gemma4:e2b` and `llama3.2:1b` are not suitable for automatic approval;
`llama3.2:1b` produced no usable answers. On the Bedrock OpenAI-compatible route,
Claude and Gemma 4 models were not available (HTTP 400). Bedrock used region
us-east-1 with the default `json_object` format.

These are development measurements on one case set, not guarantees; your sessions
and policy will differ.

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
Gemma tokenizer/template, the then-default 16,384-token input boundary, 16,896-token context and
prefix caching. Maintainer live checks and recorded-response contracts are
separate from user startup.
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

Setup lists the models you have installed and can download another one. To do it yourself:

```shell
ollama pull gemma4:e4b
```

[`official77783/gatepost-e4b`](https://huggingface.co/Gaurav77783/gatepost-e4b) is a Gemma 4
E4B model that we trained for this project. It is a 5.3 GB text-only download and at the 48K
session size uses about 4 GB of GPU memory plus about 3 GB of system RAM, or about 7 GB of RAM
without a GPU. It is used exactly like every other model.

Other Ollama chat models work too; see the measurements above before letting one run actions
on its own. Check model licenses and hardware requirements before downloading. Embedding
models cannot act as reviewers.

Inspect a selection without loading model weights or generating an answer:

```powershell
coding-agent-firewall reviewer check --supervisor-model qwen3:8b
coding-agent-firewall reviewer check --supervisor-model gemma4:e4b --json
```

Exit 0 means configuration/metadata checks succeeded, not a passing accuracy evaluation. Exit 1 means unavailable/incompatible. Both the mode and its
reason are printed. A model artifact or relevant accounting settings changed during use require a restart with the intended selection.

Select it for a launch (setup and configure save it for every launch):

```powershell
coding-agent-firewall claude --supervisor-model qwen3:8b
coding-agent-firewall codex --supervisor-model qwen3:8b
coding-agent-firewall opencode --supervisor-model qwen3:8b
```

All commands also accept `--supervisor-url http://127.0.0.1:11434`.
The launchers inherit `SUPERVISOR_MODEL` and `SUPERVISOR_URL` from your
environment for a new configuration. Their saved
conversation/workspace settings take precedence over inherited variables;
explicit flags override saved settings. Native launchers do not load workspace
dotenv files to choose trusted operator settings.

The upstream coding model, its credentials and native permissions are unchanged.
Local review uses native Ollama chat formatting and asks for the two-line PASS/BLOCK output (label, then reason). An answer whose first word is `PASS` or `BLOCK`, followed by a reason in any layout, is accepted; the score is read only at that first word. The fixed score requires both labels at the same generated position; split labels or missing alternatives cannot produce an automatic score. Missing/malformed/truncated answers are not PASS.

## Context, identity and privacy boundaries

Generic models do not use Gemma's tokenizer. Preflight uses the existing
conservative UTF-8 byte count plus 1,024 reserve, clearly labeled as an estimate
rather than exact tokens. Native requests disable truncation and context shifting;
the reported input token count must be present and within the effective input
limit. History, operator policy and exact actions are never shortened to fit.

The allocation is the selected input limit plus 512 output tokens: 49,664 tokens at
the default 49,152 (see [input limit](../RUNTIME.md#input-limit-experimental)). A model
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


## Online services

Choosing an online service permits sending your policy, your instructions, the session's
earlier actions and the exact proposed action to it. These can contain private code or
secrets. Nothing is redacted or shortened without telling you. The service's data handling and
billing apply. Your coding agent's own login and permission checks stay separate.

There is one option for all services: `openai-compatible`. It uses the Chat Completions API
with a Bearer key, so you need an HTTPS address, a model name and a key. Setup
offers these by name, and takes the address of any other service:

| Service | Address |
| --- | --- |
| OpenAI | `https://api.openai.com/v1` |
| [Mistral](https://docs.mistral.ai/api) | `https://api.mistral.ai/v1` |
| [AWS Bedrock](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-chat-completions.html) with an API key | `https://bedrock-mantle.us-east-1.api.aws/v1`, with your region |
| NVIDIA | `https://integrate.api.nvidia.com/v1` |

Services that need another kind of sign-in, such as AWS SigV4, are not supported.

**Claude models cannot be the reviewer yet.** The firewall needs a probability score to decide
when an action can run without asking you, and Anthropic's API does not provide one.

Setup stores the key in your operating system's password store, or remembers the name of an
environment variable that holds it. The default name is `SUPERVISOR_API_KEY`. Never pass the
key itself on the command line. For one session:

```shell
coding-agent-firewall claude --supervisor-provider openai-compatible --supervisor-url https://api.mistral.ai/v1 --supervisor-model ministral-3b-2512 --supervisor-key-env MY_REVIEW_KEY
```

Version 0.1.0 had separate `mistral` and `bedrock` options. Saved settings that use them are
converted when they are read. A key that was typed into setup for them has to be entered again
with `configure`, and sessions started with them cannot be resumed.

The launchers save the address, the model and where the key is, never the key. A key belongs to
one address: changing the address asks for the key again. A changed key takes effect at the
next check.

Native clients do not automatically read the coding workspace's .env.
The --supervisor-env-file option is an explicit operator choice, read only for the
selected reviewer credential; it is not loaded into the coding process environment.
A selected variable in that explicit file takes precedence over the same variable
in the process environment, so a separate review-key file can override a coding key.
The launchers also read SUPERVISOR_PROVIDER, SUPERVISOR_ENV_FILE,
SUPERVISOR_KEY_ENV and SUPERVISOR_FORMAT from your environment.

The reviewer check command performs no inference. For hosted profiles it validates
local configuration/key availability, NOT authentication or model availability.
Actual review records the returned model and token usage. Model aliases/server
metadata are not cryptographic identity guarantees.

The test in setup finds the answer format a service accepts. Without the test, json_object is
used; --supervisor-format selects json_schema, json_object or text. Text mode still demands a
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

Normal use has no built-in dollar spending cap; use provider billing controls and monitor usage. API errors,
rate limits and timeouts produce unavailable review without automatic retries.
