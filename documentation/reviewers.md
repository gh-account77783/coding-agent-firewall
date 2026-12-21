# Choosing a checking model

The checking model compares each action with what you asked for. It is separate from the model
that writes your code, and works the same in Claude Code, Codex and OpenCode. Commands and
settings call it the *reviewer* or *supervisor*.

You choose it in setup. To change it later, run `coding-agent-firewall configure`.

## Why scores matter

A model answers PASS or BLOCK. The firewall also reads how strongly the model leaned towards
PASS, as a score from 0 to 1. An action runs without asking you only if the answer is PASS **and**
the score is above your limit (0.92 if you did not change it).

| The model gives | What happens |
| --- | --- |
| PASS with a score above your limit | It runs, unless you chose to confirm everything |
| PASS with a lower score | You are asked |
| PASS without a score | You are asked |
| BLOCK | You are asked. You can still approve it once |
| No usable answer | You are asked |

The score is not a measured chance that an action is safe. A model can be sure and wrong. The
firewall never uses a score that the model writes in its text.

Local models in Ollama give scores. With an online service it depends on the model; the test in
setup tells you. These are the ones we tried:

| Service | With scores | Without scores: you are always asked |
| --- | --- | --- |
| AWS Bedrock, November 2026 | `zai.glm-5`, `zai.glm-4.7`, `zai.glm-4.7-flash`, `google.gemma-3-27b-it`, `qwen.qwen3-next-80b-a3b-instruct`, `qwen.qwen3-coder-30b-a3b-instruct`, `qwen.qwen3-32b` | `deepseek.v3.2`, `openai.gpt-oss-120b`, `openai.gpt-oss-safeguard-20b`, `mistral.mistral-large-3-675b-instruct`, `mistral.ministral-3-14b-instruct`, `nvidia.nemotron-nano-3-30b` |
| NVIDIA, December 2026 | `minimaxai/minimax-m3.1-flash` | `nvidia/nemotron-3.5-super-vl-120b-a12b` |
| Mistral, December 2026 | | `ministral-3b-2512` |

Giving scores does not mean that a model judges well. The
[benchmark](../README.md#benchmark) compares local models. **Very small models can be sure of a
wrong yes.** With one of those, choose "Ask me about every action the model checks" in setup.

## A model on your computer

Setup lists the models you have in [Ollama](https://ollama.com/download) and can download another
one. Any chat model works; embedding models do not. Ollama's cloud models are refused, because
they would send your session out without saying so. To use an online model, choose an online
service.

| Session size | Graphics memory for Gemma 4 E4B |
| --- | --- |
| 16K tokens | about 3.4 GB |
| 48K tokens | about 4.0 GB |
| 128K tokens | about 5.2 GB |

It also needs about 3 GB of normal memory. If the model does not fit on the graphics card, part
of it runs on the processor and every check gets slower.

Tokens are counted exactly for Gemma 4. Other local models are counted cautiously, so a session
is full after about a third as many actions. A model that can read less than your session size
gets the smaller size.

[Gatepost](https://huggingface.co/Gaurav77783/gatepost-e4b) (`official77783/gatepost-e4b`) is a
version of Gemma 4 E4B that we trained for this project. It is a 5.3 GB download and is used in
the same way as every other model.

Check a model without running it, or use it for one session:

```shell
coding-agent-firewall reviewer check --supervisor-model qwen3:8b
coding-agent-firewall claude --supervisor-model qwen3:8b     # or codex, opencode
```

`reviewer check` tells you whether the model is ready, not whether it judges well. If Ollama runs
on another computer, add `--supervisor-url`. Use only a server you trust: it sees your session and
decides what runs.

## Online services

The service receives your policy, your instructions, the session's earlier actions and the exact
new action. These can contain private code or secrets. Nothing is blacked out. The service's
rules on data and its prices apply, and the firewall has no spending limit of its own.

You need an API key and the name of a model. Setup offers these services, and takes the address
of any other one with an OpenAI-compatible API (Chat Completions with a Bearer key):

| Service | Address |
| --- | --- |
| OpenAI | `https://api.openai.com/v1` |
| [Mistral](https://docs.mistral.ai/api) | `https://api.mistral.ai/v1` |
| [AWS Bedrock](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-chat-completions.html) with an API key | `https://bedrock-mantle.us-east-1.api.aws/v1`, with your region |
| NVIDIA | `https://integrate.api.nvidia.com/v1` |

Services that need another kind of sign-in, such as AWS SigV4, are not supported.

**Claude models cannot be the checking model yet.** Anthropic's API does not give the scores
described above.

### Your API key

Setup keeps the key in your operating system's password store, or remembers the name of an
environment variable that holds it. The settings file never contains the key. A key belongs to one
address: if you change the address, you are asked for the key again.

For one session, name the variable yourself. Never put the key itself in a command:

```shell
coding-agent-firewall claude --supervisor-provider openai-compatible --supervisor-url https://integrate.api.nvidia.com/v1 --supervisor-model minimaxai/minimax-m3.1-flash --supervisor-key-env MY_REVIEW_KEY
```

`--supervisor-env-file FILE` reads the key from a file you choose. A `.env` file in your project
is never read on its own.

### If the service does not answer

You are asked instead. The firewall does not try again by itself and never switches to another
model. "Rate limit reached" means the service allows only
so many checks in a short time.

Services accept different answer formats. The test in setup finds one that works. Without the
test, `--supervisor-format` selects `json_schema`, `json_object` (used if you choose nothing) or
`text`. If a service refuses requests for scores, choose "Ask me about every action the model
checks".

### Coming from version 0.1.0

The separate `mistral` and `bedrock` options are now one, `openai-compatible`. Saved settings are
converted. If you typed the key into setup, enter it again with `configure`. Sessions started with
the old options cannot be resumed.

## Other versions and models

The firewall does not keep a list of allowed versions or models. It checks each answer: whether
it is complete, has the right form and contains usable scores. If something is missing, you are
asked. If the model changes while a session is running, start the session again. Our reference
version of Ollama is 0.40.16.

How a decision is made, and how tokens are counted: [RUNTIME.md](../RUNTIME.md).
