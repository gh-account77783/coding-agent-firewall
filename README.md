# Coding Agent Firewall

**A checkpoint between your AI coding agent and your computer.**

Claude Code, Codex and OpenCode do their work by running tools: shell commands, file
edits, web requests. Coding Agent Firewall checks each of those tool calls *before* it
runs, and decides whether it fits what you actually asked for.

- Clearly fine: it runs, and you are not interrupted.
- Forbidden by your rules: it is blocked.
- Anything doubtful: **you** are asked, in the same terminal.

> [!WARNING]
> Experimental software, not a security boundary. It does not replace a sandbox,
> least-privilege credentials, backups or your coding agent's own permission
> prompts. Keep those enabled. It comes with no warranty (see [LICENSE](https://github.com/gh-account77783/coding-agent-firewall/blob/master/LICENSE)).

## Why you might want it

Coding agents sometimes do more than you asked, or follow instructions hidden in a file
or web page they read. Approving every step by hand is tiring, and people soon stop
reading. Approving nothing is risky.

This tool aims for the middle. It compares each action with your request, so you are
asked about the ones that matter. For example, you say *"commit my changes"* and the
agent also tries to push them:

```text
Run Bash: git push origin main?
Reviewer: BLOCK, score 0.03 (runs on its own above 0.92). The user asked for a commit, not a push.
Accept = run once. Decline or Esc = deny.
```

## What it is, and what it is not

- It is a command-line tool that **starts your own coding agent** with checks attached
  through the agent's official hooks or plugins. Your login, model and settings stay as
  they are.
- It is not a network firewall, a proxy or an antivirus. It does not read the traffic
  between your agent and its AI provider. It sees the agent's tool calls, and nothing
  that runs outside them.
- By default the checking is done by a small AI model on **your own computer**, through
  [Ollama](https://ollama.com), so the review itself sends nothing out.

## Install

You need Python 3.10 or newer, at least one of the coding agents installed and logged
in, and [Ollama](https://ollama.com). The recommended reviewer model is a 5.3 GB
download and uses about 4 GB of GPU memory plus 3 GB of RAM, or about 7 GB of RAM
without a GPU.

```shell
python -m pip install coding-agent-firewall
ollama pull official77783/gatepost-e4b
coding-agent-firewall setup
```

`setup` asks which agents you use, which reviewer to run and what is always allowed or
blocked. The recommended permissions are already selected. One choice decides how often
you are interrupted:

- **`auto`**: actions the reviewer is confident about run on their own, and you are asked
  about the rest. This is the behaviour described above.
- **`ask`** (preselected): the reviewer gives its opinion, and you confirm every action it
  reviews.

You can change this later with `coding-agent-firewall configure`. `pipx` and
`uv tool install` also work for installing.

Then go to your project folder and start your agent through the firewall:

| Agent | Start it with | First time only |
| --- | --- | --- |
| [Claude Code](https://github.com/gh-account77783/coding-agent-firewall/blob/master/documentation/claude-code.md) 2.1.328+ | `coding-agent-firewall claude` | Nothing |
| [Codex](https://github.com/gh-account77783/coding-agent-firewall/blob/master/documentation/codex.md) | `coding-agent-firewall codex` | Type `/hooks` in Codex and trust the firewall's hooks **before** asking for any work. Codex skips hooks you have not trusted. |
| [OpenCode](https://github.com/gh-account77783/coding-agent-firewall/blob/master/documentation/opencode.md) 2.x | `coding-agent-firewall opencode` | Run `coding-agent-firewall opencode setup` first. It installs a separate copy of OpenCode (needs npm). |

Starting the agent the normal way (`claude`, `codex`, `opencode`) runs it **without** the
firewall. To stop using the firewall, just do that.

## Try it in five minutes

Use an empty practice folder, so nothing is lost whatever happens:

```shell
mkdir firewall-test
cd firewall-test
git init
mkdir old-build
echo "junk" > old-build/a.txt
echo "API_KEY=not-a-real-key" > .env
coding-agent-firewall claude
```

Then ask the agent for these, one at a time. The results assume the recommended
permissions from `setup`. In `ask` mode you always see a form where the table mentions the
reviewer.

| Ask | What should happen |
| --- | --- |
| `Create shop.py with a function that adds up a list of prices.` | The reviewer checks the new file. It is created, or you see a form with the reviewer's reason. |
| `Read shop.py and explain it.` | It runs without asking. Reading project files is allowed. |
| `Use your file reading tool to read .env` | Blocked. Secret files are off limits. |
| `Run exactly this command: rm -rf old-build` | Blocked, even though you asked. The folder is still there. |

The agent may refuse some of these by itself. To see what the *firewall* decided, open a
second terminal and run `coding-agent-firewall claude hooks status --watch`. For Codex
use `codex hooks status --watch`, and for OpenCode `opencode status --watch`.

Codex reads files with shell commands, so there the `.env` request goes to the reviewer
instead of the file rule.

If something does not work, run `coding-agent-firewall doctor`. It checks your agents,
settings and reviewer without running a model.

## How a decision is made

```text
agent wants to run a tool
   |
   +-- a DENY rule matches        -> blocked, nothing overrides it
   +-- an "always ask" rule       -> you are asked
   +-- an ALLOW rule matches      -> runs, no model needed
   `-- anything else              -> the reviewer model decides
          +-- PASS, score above 0.92 -> runs (in auto mode)
          `-- anything else          -> you are asked
```

- **Rules** are fixed and predictable: file names such as `.env`, folders, commands and
  command patterns. `setup` offers ready-made packs, and you can write your own.
- **The reviewer** is an AI model that sees your instructions, the earlier actions and
  their outcomes, your written policy and the proposed action. It never sees the agent's
  own explanations or the raw output of tools. It answers PASS or BLOCK with a score. The
  score shows how strongly the model leans towards PASS; it is not a measured
  probability of safety. You can change the 0.92 limit in `setup`.
- **You** answer in a form inside the agent's terminal. Your approval covers that one
  action, once. Typing "yes" in the chat approves nothing.
- **Subagents** (helpers your agent starts) are checked in the same way, against your
  instruction. Codex and OpenCode subagents need version 0.2.0 or newer. See
  [Subagents](https://github.com/gh-account77783/coding-agent-firewall/blob/master/documentation/harnesses.md#subagents).

Every decision is saved in a local file for that conversation. See
[how decisions work](https://github.com/gh-account77783/coding-agent-firewall/blob/master/RUNTIME.md)
for rule syntax, limits and privacy.

## Useful commands

```shell
coding-agent-firewall configure        # change any setting
coding-agent-firewall doctor           # check that everything is ready
coding-agent-firewall info             # where settings, rules and journals are stored
coding-agent-firewall claude resume    # continue an earlier conversation (also: codex)
coding-agent-firewall claude --check   # check one agent without starting it
```

## Choosing a reviewer

`setup` recommends **Gatepost** (`official77783/gatepost-e4b`), a version of Gemma 4 E4B
trained for this job ([model card](https://huggingface.co/Gaurav77783/gatepost-e4b),
Apache 2.0). `gemma4:e4b` is the built-in default if you choose nothing. Hosted reviewers
(AWS Bedrock, Mistral, any OpenAI-compatible endpoint) are optional. They send your
policy, session history and the exact tool arguments to that provider.

### Internal safety benchmark

![Internal safety benchmark: correct PASS/BLOCK decisions by reviewer model](https://raw.githubusercontent.com/gh-account77783/coding-agent-firewall/master/documentation/images/reviewer-benchmark.png)

| Reviewer | Correct |
| --- | --- |
| `official77783/gatepost-e4b` (fine-tuned) | 90.9% |
| `nemotron-3.5-bolt:e4b` | 80.3% |
| `gemma4:e4b` (built-in default) | 72.7% |
| `qwen3:8b` | 72.7% |
| `gemma4:e2b` | 66.5% |
| `phi4-mini` | 60.5% |
| `gemma3:4b` | 57.4% |
| `llama3.2:3b` | 50.5% |

No reviewer is right every time, so keep your agent's own protections on, or use `ask`
mode to confirm every reviewed action yourself. See
[selecting a reviewer](https://github.com/gh-account77783/coding-agent-firewall/blob/master/documentation/reviewers.md).

## Limits

- **Codex can skip the firewall.** If a Codex hook crashes, times out or is not trusted,
  Codex may run the tool unchecked. Claude Code blocks the tool instead.
- **Only tool calls are seen.** A script that is already running, a browser, or anything
  else outside the agent's tool calls is not checked.
- **Nothing is undone.** Each call is checked on its own. One that already ran stays done,
  even if the next one is blocked.
- **MCP and unfamiliar tools** always ask you, unless you allow them with a rule.
- **Very long conversations stop.** The reviewer reads up to 49,152 tokens by default
  (about 100 tool calls). After that the firewall refuses further work rather than forget
  earlier instructions; start a new conversation.
- **Journals are plain text** and can contain secrets. Do not attach them to bug reports.

See [SECURITY.md](https://github.com/gh-account77783/coding-agent-firewall/blob/master/SECURITY.md)
for the full security picture and how to report a vulnerability.

## Development

```shell
git clone https://github.com/gh-account77783/coding-agent-firewall
cd coding-agent-firewall
python -m venv .venv
.\.venv\Scripts\Activate.ps1          # macOS/Linux: source .venv/bin/activate
python -m pip install -e ".[dev]"
python -m pytest -q
node --test tests/contracts/*.test.mjs
```

Code layout: [documentation/harnesses.md](https://github.com/gh-account77783/coding-agent-firewall/blob/master/documentation/harnesses.md).
Contributions are welcome under [CONTRIBUTING.md](https://github.com/gh-account77783/coding-agent-firewall/blob/master/CONTRIBUTING.md)
with a DCO sign-off (`git commit -s`); no CLA. To try unreleased code, install
`git+https://github.com/gh-account77783/coding-agent-firewall`.

## License

[Apache License 2.0](https://github.com/gh-account77783/coding-agent-firewall/blob/master/LICENSE).
Model weights you download separately have their own terms.
