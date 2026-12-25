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
| PASS without a score | You are asked, unless you decided that [its yes is enough](#when-a-model-gives-no-score) |
| BLOCK | You are asked. You can still approve it once |
| No usable answer | You are asked |

The score is not a measured chance that an action is safe. A model can be sure and wrong. The
firewall never uses a score that the model writes in its text.

Local models in Ollama give scores. With an online service it depends on the model; the test in
setup tells you. These are the ones we tried:

| Service | With scores | Without scores |
| --- | --- | --- |
| AWS Bedrock, November 2026 | `zai.glm-5`, `zai.glm-4.7`, `zai.glm-4.7-flash`, `google.gemma-3-27b-it`, `qwen.qwen3-next-80b-a3b-instruct`, `qwen.qwen3-coder-30b-a3b-instruct`, `qwen.qwen3-32b` | `deepseek.v3.2`, `openai.gpt-oss-120b`, `openai.gpt-oss-safeguard-20b`, `mistral.mistral-large-3-675b-instruct`, `mistral.ministral-3-14b-instruct`, `nvidia.nemotron-nano-3-30b` |
| NVIDIA, December 2026 | `minimaxai/minimax-m3.1-flash` | `nvidia/nemotron-3.5-super-vl-120b-a12b` |
| Mistral, December 2026 | | `ministral-3b-2512` |
| Anthropic | | All Claude models |

Giving scores does not mean that a model judges well. The
[benchmark](../README.md#benchmark) compares local models. **Very small models can be sure of a
wrong yes.** With one of those, choose "Ask me about every action the model checks" in setup.

### When a model gives no score

Setup asks whether its yes is enough for you:

- **Yes, run what it says yes to.** Fewer questions. An unsure yes looks the same as a sure one, so
  when the model is wrong, something you would have refused runs. Choose it only for a model you
  trust.
- **No, ask me about every action it checks.** You decide, with its opinion in front of you.

A no, a refusal, an incomplete answer or a timeout always asks you, and your rules still come first.
The live view shows such actions as "model: yes, no score".

Your decision belongs to one model at one address. If you change either, it no longer counts and
setup asks again. Setup offers it only after its test got an answer without a score, or for Claude
models, which never give one.

### One word is enough for a yes

With Gatepost and other Gemma 4 models on your computer, the firewall first asks for one word. If it
is PASS with a score above your limit, the action runs, and the record holds the score but no
written reason. Otherwise the model is asked again for its full answer, so you always see a reason
when you have to decide. If the two answers disagree, you are asked.

## Models that think before they answer

Some models always think first, and it cannot be turned off. The firewall gives them room for that, up
to 4,096 tokens, and reads only the final answer. A yes or no inside the thinking never counts. If a
model uses up its room before it answers, you are asked.

- **They are slower,** because the thinking takes time. A small local model can need more than a
  minute for one check on a laptop, and after 3 minutes you are asked. Setup tells you when a local
  model always thinks.
- **They usually give no score.** Setup then asks
  [whether their yes is enough](#when-a-model-gives-no-score).
- **OpenAI's thinking models** need their own form of request: little thinking, no scores. The test in
  setup finds this out and saves it (`supervisor_thinking`). So do not skip it for these models. This
  form was tested with a thinking model at another service, not yet at OpenAI.

A local model whose thinking can be turned off is used without it.

## Tools from MCP servers

MCP servers and plugins add tools to your agent, such as one that opens a GitHub issue. The firewall
sees the name and the exact input of each use, but does not know what the tool does. In setup you
choose who decides:

- **Ask me about each use.** This also applies if you have chosen nothing.
- **Let the model decide, as for other actions.** The model compares the tool's name and input with
  your request.

A rule for a whole server comes before both; see
[Rules and policy](../RUNTIME.md#every-tool-of-one-mcp-server). OpenCode does not mark which tools
come from MCP servers, so there the model may also judge tools of other plugins.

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

It also needs about 3 GB of normal memory. Before you use a model, setup, `doctor` and the start of a
session compare its size with the memory that is free now, and tell you when it is too large. A model
that is only just small enough can still fail to load; the question then says so. Only NVIDIA cards
report their free memory, so with another card the number may be too low.

If the model does not fit on the graphics card, part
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
of any other one with an OpenAI-compatible API (Chat Completions with a Bearer key).

| Service | Address |
| --- | --- |
| [Anthropic](https://platform.claude.com/docs/en/api/messages) | `https://api.anthropic.com/v1` |
| OpenAI | `https://api.openai.com/v1` |
| [Mistral](https://docs.mistral.ai/api) | `https://api.mistral.ai/v1` |
| [AWS Bedrock](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-chat-completions.html) with an API key | `https://bedrock-mantle.us-east-1.api.aws/v1`, with your region |
| NVIDIA | `https://integrate.api.nvidia.com/v1` |
| [Google Gemini](https://ai.google.dev/gemini-api/docs/openai) | `https://generativelanguage.googleapis.com/v1beta/openai` |

Services that need another kind of sign-in, such as AWS SigV4, are not supported.

Gemini gave no scores in our test (`gemini-3.5-flash-lite`), so setup asks
[whether its yes is enough](#when-a-model-gives-no-score). With a free Gemini key, Google may use what you send to
improve its products, and people may read it. See [Google's terms](https://ai.google.dev/gemini-api/terms) before you
use one for private work.

### Claude models

Pick Anthropic in setup, then a model. You need an API key from the
[Claude Console](https://platform.claude.com); a Claude subscription does not include one. Claude
models give no scores, so setup asks [whether their yes is enough](#when-a-model-gives-no-score).

The firewall asks for a short answer with low effort, and marks the earlier part of the session for
Anthropic's prompt cache, so it does not cost the full price again at every check. Claude models on
AWS Bedrock or Google Cloud are not supported through this option.

This part was built from Anthropic's documentation and tested with simulated answers, not yet with
the real service. Send the test in setup before you rely on it.

For one session:

```shell
coding-agent-firewall claude --supervisor-provider anthropic --supervisor-model claude-opus-5-6 --supervisor-key-env MY_REVIEW_KEY
```

### Your API key

Setup keeps the key in your operating system's password store, or remembers the name of an
environment variable that holds it. The settings file never contains the key. A key belongs to one
address: if you change the address, you are asked for the key again.

**On a computer that is not yours, or a cloud machine,** choose **Type it each time I start an agent**. The key is then
saved nowhere. The firewall asks for it at each start, also when you resume a session, and it is gone when you close the
agent. While the agent runs, it is an environment variable of that session, so the agent's own commands could read it,
as with any variable you set yourself.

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
