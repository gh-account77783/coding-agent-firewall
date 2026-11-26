# Selecting a reviewer

Reviewer selection is separate from the coding model. Local Ollama remains the default. The proxy, Claude Code,
native Codex hooks and native OpenCode hooks share the same review service,
deterministic rules, journal and approval contracts.

| Mode | When used | REVIEW calls |
| --- | --- | --- |
| `automatic_profile` | Existing qualified Gemma artifact/runtime/template | May release only a valid PASS with score strictly above 0.95 and supported tool effects |
| `advisory` | Another local text-generation model on Ollama 0.40.16 (0.40.13 also retained) | Shows PASS/BLOCK and an explanation; always asks for human confirmation |
| `advisory` | Explicit hosted Bedrock, Mistral or OpenAI-compatible reviewer | Sends review context to the provider; always asks for human confirmation |
| `unavailable` | Missing/incompatible model, remote-backed tag or unsupported runtime | No model recommendation; valid actions use the existing human-confirmation path |

ALLOW and DENY remain deterministic and skip reviewer inference in every mode.
Advisory PASS does not grant permission. A high probability, a model-generated
confidence number or a calibration file cannot promote an advisory model.
Gemma remains the default; no other model is automatically selected or downloaded.

## Release runtime baseline

Use **Ollama 0.40.16** for this release. This is a fixed compatibility target;
installing a newer upstream release does not change the firewall's qualified
profile. Earlier explicitly validated runtimes retain compatibility. An unknown
runtime requests human confirmation and explains the required version.

The 0.40.16 qualification covers the existing Gemma artifact/tokenizer/template,
first-label PASS/BLOCK log probabilities, no-truncation input accounting through
16,384 tokens, the 16,896-token context and prefix-cache reuse. It does not qualify
a different model or change the strict >0.95 approval gate. `doctor` checks your
installed version and model. Obtain this fixed version from the official
[Ollama v0.40.16 release](https://github.com/ollama/ollama/releases/tag/v0.40.16).
The firewall does not change Ollama's updater settings or install upgrades.

### Keep the baseline stable

The Windows desktop app can download updates. For a fixed reviewer deployment,
use the official standalone `ollama-windows-amd64.zip` from that exact release,
extract it to a dedicated directory and run its `ollama.exe serve` directly. The
standalone CLI is described in [Ollama's Windows documentation](https://docs.ollama.com/windows).
It does not need the desktop updater. Do not overwrite a newer desktop installation
or duplicate/move your existing model files just to run the fixed server.

If the desktop app already owns port 11434, start the fixed binary in a separate
PowerShell terminal on an unused loopback port, for example:

```powershell
$env:OLLAMA_HOST = "127.0.0.1:11436"
& "C:\tools\ollama-0.40.16\ollama.exe" serve
```

Replace the executable path with your extracted directory. Keep that terminal
running. In `coding-agent-firewall configure`, select Ollama and enter
`http://127.0.0.1:11436` as its URL. Alternatively, pass that URL explicitly:

```powershell
coding-agent-firewall doctor --supervisor-url http://127.0.0.1:11436
```

Check the **server's** version, rather than relying only on an executable's
`--version`: a different server can already be listening on the selected port.
Newer desktop versions remain usable for other work; they are not automatically
qualified for this firewall's automatic-approval profile. Review supported-version
updates deliberately, rather than upgrading the release baseline on every launch.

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
select a hosted provider explicitly instead. `OLLAMA_API_KEY` belongs to
the coding-upstream connection and is not a reviewer credential. Reviewer URLs
cannot contain embedded credentials, query parameters or fragments.

Further automatic-approval profiles need separate accounting, scoring and model
quality evaluation. This feature does not qualify every Ollama model for unattended
execution. Native hook coverage and failure behavior remain as documented in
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
strictly parsed JSON decision/reason. There are no automatic format retries or
provider/model fallbacks. Extra fields, refusals, tool calls, truncated answers and
invalid/missing token usage do not become recommendations.

Hosted review retains the conservative input guard and explicit 512-token output
cap. Remote tokenization/context behavior is not qualified for automatic release;
hosted recommendations always require human confirmation, regardless of provider
probabilities or generated confidence. No local model download is needed.

Keep the proxy on loopback: anyone who can access an unauthenticated exposed
proxy may consume its configured provider credentials. Normal use has no built-in
dollar spending cap; use provider billing controls and monitor usage. API errors,
rate limits and timeouts produce unavailable review without automatic retries.
