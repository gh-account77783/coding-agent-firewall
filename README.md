# Coding Agent Firewall

**A checkpoint between your AI coding agent and your computer.**

Claude Code, Codex and OpenCode work by running tools: shell commands, file edits, web
requests. Coding Agent Firewall looks at each of those actions *before* it runs and
compares it with what you asked for.

- It fits your request: it runs.
- Your rules forbid it: it is blocked.
- It is doubtful: **you** are asked, in the same terminal.

For example, you say *"commit my changes"* and the agent also tries to push them:

```text
Run Bash: git push origin main?
Model: no, score 0.03. The user asked for a commit, not a push.
Accept = run once. Decline or Esc = deny.
```

> [!WARNING]
> Experimental software, not a security boundary. Keep your agent's own permission
> prompts, sandbox and your backups. It comes with no warranty.

**Contents:** [How it works](#how-it-works) ·
[Choose who checks](#choose-who-checks-this-computer-or-online) ·
[Install](#install) · [Start your agent](#start-your-agent) ·
[Watch it live](#watch-every-decision-live) · [When it asks you](#when-it-asks-you) ·
[When a session is full](#when-a-session-is-full) ·
[Stop, resume, uninstall](#stop-resume-uninstall) · [All commands](#all-commands) ·
[Problems](#if-something-does-not-work) · [Limits](#limits)

## How it works

You start your agent *through* the firewall, in the terminal you always use:

```shell
cd my-project
coding-agent-firewall claude
```

Claude Code opens as usual, with your own login, model and settings. From then on, every
action the agent wants to take goes through this:

```text
the agent wants to do something
   |
   +-- a rule says "never"        -> blocked, even if you asked for it
   +-- a rule says "ask me"       -> you are asked
   +-- a rule says "always"       -> it runs
   `-- no rule covers it          -> an AI model checks it
          +-- yes, and it is sure -> it runs
          `-- no, or not sure     -> you are asked
```

**You need only one terminal.** A second one is optional, for
[watching decisions live](#watch-every-decision-live).

The model that checks is separate from the model that writes your code. It sees your
instructions, the agent's earlier actions and the new action, including the text the agent
wants to write into a file. It does not see files the agent reads, command output or the
agent's own explanations.

The model answers yes or no with a score from 0 to 1 for how strongly it leans towards yes.
"Sure" means a score above the limit you choose in setup. The score is not a measured chance
that an action is safe.

It is not a network firewall, a proxy or an antivirus. It sees what your agent does
through its tools, and nothing else on your computer.

## Choose who checks: this computer or online

Setup asks where the checking model should run. You can change it at any time.

| | A model on this computer | An online service |
| --- | --- | --- |
| **Privacy** | The check sends nothing out | Your instructions, policy and the agent's exact commands and edits go to that service |
| **Cost** | Free | The service may charge for each check |
| **You need** | [Ollama](https://ollama.com/download), disk space for the model, and memory while you work: for a Gemma 4 E4B model about 4 GB of graphics memory plus 3 GB of RAM, or about 7 GB of RAM without a graphics card | An API key and the address of any service with an OpenAI-compatible API, such as OpenAI, Mistral or AWS Bedrock |
| **Speed** | Depends on your computer; much slower without a graphics card | Depends on the service |

You can use **any** local model that Ollama runs, or any model your online service offers.
Setup chooses nothing for you. [The benchmark](#benchmark) may help you decide.

**Already have a local model?** Then there is nothing to download. Setup lists the models
you have, and you pick one.

**Need a model?** Setup can download one for you and shows the size first. You can also do
it yourself: `ollama pull gemma4:e4b` downloads a model. You do not need `ollama run`,
which opens a chat with it.

## Install

You need Python 3.10 or newer, and Claude Code, Codex or OpenCode installed and signed in.

With [uv](https://docs.astral.sh/uv/getting-started/installation/):

```shell
uv tool install coding-agent-firewall
```

or with [pipx](https://pipx.pypa.io/stable/installation/):

```shell
pipx install coding-agent-firewall
```

Both make the command available in every folder and every terminal. You do not create or
activate a virtual environment. (`pip install coding-agent-firewall` also works, but if you
run it inside a virtual environment, the command exists only there.)

Then run this once:

```shell
coding-agent-firewall
```

The first time, it asks five questions: who checks the actions, what may always run and what
must never run, what the model should pay attention to, when to ask you, and how long a
session may get. Every answer is explained on the screen, and Esc goes back.

## Start your agent

Go to your project folder and run the line for your agent:

| Agent | Command | The first time |
| --- | --- | --- |
| [Claude Code](https://github.com/gh-account77783/coding-agent-firewall/blob/master/documentation/claude-code.md) 2.1.328+ | `coding-agent-firewall claude` | Nothing to do |
| [Codex](https://github.com/gh-account77783/coding-agent-firewall/blob/master/documentation/codex.md) | `coding-agent-firewall codex` | Type `/hooks` in Codex and trust the firewall's hooks **before** you ask for any work. Codex skips hooks you have not trusted. |
| [OpenCode](https://github.com/gh-account77783/coding-agent-firewall/blob/master/documentation/opencode.md) 2.x | `coding-agent-firewall opencode` | If you do not have version 2, run `coding-agent-firewall opencode setup` once. It installs a separate copy and needs npm. |

`coding-agent-firewall` on its own shows a menu with the agents it found.

Started the normal way (`claude`, `codex`, `opencode`), your agent runs **without** the
firewall.

## Watch every decision live

Open a second terminal, in any folder, and run the line for your agent:

```shell
coding-agent-firewall claude hooks status --watch
coding-agent-firewall codex hooks status --watch
coding-agent-firewall opencode status --watch
```

You see one line for each decision, and why it was made:

```text
  my-project
  14:02:07  you       Commit my changes
  14:02:11  ran       Read: shop.py   your rules
  14:02:15  ran       Bash: git commit -m "Add discounts"   model: yes, score 0.97
  14:02:20  asks you  Bash: git push origin main   model: no, score 0.03
  14:02:31  blocked   Bash: git push origin main   you said no
```

Ctrl+C closes this view. Your agent keeps running. It starts with the newest session; new
decisions of your other sessions appear as they happen.

## When it asks you

A question opens inside your agent's terminal. It shows the action, what the model thinks
and why you are asked.

- **Accept** (Claude Code) or **Approve once** (Codex, OpenCode) runs that one action, one
  time. The same action later is checked again.
- **Decline**, **Deny** or Esc blocks it, and the agent is told not to retry.
- Typing "yes" in the chat does nothing.

Claude Code has room for only three lines. When an action is longer, the question starts with
"ONLY THE START". Read the rest before you accept: run
`coding-agent-firewall claude hooks pending` in another terminal.

**Why does it ask when the score is high?** Either you chose "Ask me about every action the
model checks" in setup, or one of your rules says to always ask. The question tells you which.

**Asked too often, or not often enough?** Run `coding-agent-firewall configure` and open
"Change when it asks me". You can let confident actions run or confirm every one, and change
how sure the model must be.

**Want to forbid or allow something yourself?** For example, to never run `npm publish`:
`coding-agent-firewall configure`, "Change what always runs and never runs", "Add a rule",
"Never run it", "Shell commands with certain words", and type `npm publish`. "Try an action"
then shows what your rules do with a command, without running it. All the details are in
[RUNTIME.md](https://github.com/gh-account77783/coding-agent-firewall/blob/master/RUNTIME.md#rules-and-policy).

## When a session is full

Before each check, the model rereads your messages and the agent's earlier actions. How much
it can read is the session size you chose in setup, counted in tokens (a token is a piece of a
word). With 48K tokens and a Gemma 4 model, that is about 100 actions, including those your
rules allowed. Other local models hold about a third of that.

When it is full:

- Actions your rules always allow, such as reading project files, still run.
- Everything the model would have to check is **refused**. You cannot approve it by hand.
- Nothing is forgotten, and nothing runs unchecked.

You have two ways to continue:

1. **Start a new session** with the same command as before.
2. **Resume this one with more room.** Close the agent and use the resume command it prints,
   with a larger size, up to 128K. This needs more memory:

```shell
coding-agent-firewall claude resume ID --supervisor-context-limit 128k
```

Going on without either step is [planned](#future-work).

## Stop, resume, uninstall

**To stop,** close your agent as you always do, for example with `/exit`. The firewall ends
with it: it withdraws any open question, frees the memory the local model used (unless
another session needs it) and prints the command to resume. Nothing keeps running.

**To resume** an earlier session:

```shell
coding-agent-firewall claude resume          # choose from a list (also: codex)
coding-agent-firewall opencode resume ID     # OpenCode shows the ID when you close it
```

Use these, or the line the firewall prints when you close the agent. Your agent may print its
own command, such as `claude --resume ID`; that one continues **without** the firewall.

**To work without the firewall,** start your agent the normal way.

**To uninstall:**

```shell
uv tool uninstall coding-agent-firewall      # or: pipx uninstall coding-agent-firewall
```

This leaves your settings and the record of your sessions on your disk.
`coding-agent-firewall info` shows where they are, so run it first if you want to delete
them too. A downloaded model stays in Ollama until you run `ollama rm NAME`. An API key you
typed in setup stays in your operating system's password store, under
`coding-agent-firewall`.

## All commands

Starting and continuing:

| Command | What it does |
| --- | --- |
| `coding-agent-firewall` | Sets everything up the first time. Later, shows a menu to start an agent. |
| `coding-agent-firewall claude` | Starts Claude Code with the firewall. Also: `codex`, `opencode`. |
| `coding-agent-firewall claude -- --model sonnet` | Everything after `--` goes to the agent itself. |
| `coding-agent-firewall claude resume` | Lists earlier sessions to continue. Also: `codex resume`. |
| `coding-agent-firewall claude resume ID` | Continues one session. Also: `codex resume ID`, `opencode resume ID`. |
| `coding-agent-firewall claude resume ID --supervisor-context-limit 128k` | Continues a [full session](#when-a-session-is-full) with more room. Works for all three agents. |
| `coding-agent-firewall claude --supervisor-model NAME` | Uses another model for this session only. |
| `coding-agent-firewall opencode setup` | Installs the OpenCode version the firewall needs. |

Seeing what happens:

| Command | What it does |
| --- | --- |
| `coding-agent-firewall claude hooks status --watch` | Shows [every decision live](#watch-every-decision-live). Without `--watch`, shows the recorded ones and ends. Also: `codex hooks status`, `opencode status`. |
| `coding-agent-firewall claude hooks pending` | Shows the complete action that is waiting for your answer. Also: `codex hooks pending`. |
| `coding-agent-firewall claude hooks list` | Lists recorded sessions. Also: `codex hooks list`. |

Settings and checks:

| Command | What it does |
| --- | --- |
| `coding-agent-firewall configure` | Shows your choices and lets you change any of them. |
| `coding-agent-firewall setup` | Asks all five questions again. |
| `coding-agent-firewall doctor` | Checks your agents, the model and your settings, with a fix for each problem. |
| `coding-agent-firewall doctor --live` | Also runs one tiny test check. An online service may charge for it. |
| `coding-agent-firewall claude --check` | Checks one agent without starting it. Also: `codex`, `opencode`. |
| `coding-agent-firewall reviewer check` | Shows technical details of the chosen model. |
| `coding-agent-firewall info` | Shows where your settings, rules, policy and sessions are stored. |
| `coding-agent-firewall COMMAND --help` | Shows every option of a command. |

## If something does not work

Start with `coding-agent-firewall doctor`.

| What you see | What to do |
| --- | --- |
| The command is not found | Open a new terminal. If it is still missing, run `uv tool update-shell` or `pipx ensurepath`, then open a new one. |
| "Ollama is not answering" | Start the Ollama app. |
| You are asked about everything | Run `coding-agent-firewall configure` and look at "Asks you". Some online services return no scores; then every checked action needs your answer. |
| Codex refuses every action, or the firewall "saw no message from you" | Type `/hooks` in Codex and trust all of the firewall's hooks. |
| Checks are slow | The model may not fit on your graphics card. Choose a smaller model or a smaller session size. |
| "This session is full" | See [When a session is full](#when-a-session-is-full). |

## Benchmark

These numbers are for reference only. They come from our own internal safety benchmark:
how often each model gave the right answer on whether an action should run. They do not show
which kind of mistake a model makes, and your projects will differ.

![Internal safety benchmark: correct answers by model](https://raw.githubusercontent.com/gh-account77783/coding-agent-firewall/master/documentation/images/reviewer-benchmark.png)

| Model | Correct |
| --- | --- |
| `official77783/gatepost-e4b` | 90.9% |
| `nemotron-3.5-bolt:e4b` | 80.3% |
| `gemma4:e4b` | 72.7% |
| `qwen3:8b` | 72.7% |
| `gemma4:e2b` | 66.5% |
| `phi4-mini` | 60.5% |
| `gemma3:4b` | 57.4% |
| `llama3.2:3b` | 50.5% |

[Gatepost](https://huggingface.co/Gaurav77783/gatepost-e4b) is a version of Gemma 4 E4B that
we trained for this project. It has no special role: every model is used in the same way.
No model is right every time, so keep your agent's own protections on.

More about models and online services: [Choosing a reviewer](https://github.com/gh-account77783/coding-agent-firewall/blob/master/documentation/reviewers.md).

## Limits

- **Codex can skip the firewall.** If a Codex hook crashes, times out or is not trusted,
  Codex may run the action unchecked. Claude Code blocks the action instead.
- **Claude models cannot be the checking model yet.** The firewall needs a probability score
  to decide when an action can run without asking you, and Anthropic's API does not provide
  one. Using Claude Code as your agent is not affected.
- **Only the agent's tools are seen.** A script that is already running, a browser or another
  program is not.
- **Nothing is undone.** An action that already ran stays done, even if the next one is
  blocked.
- **Tools the firewall does not know,** such as most MCP tools, always ask you unless you add
  a rule.
- **Sessions are stored unencrypted** and can contain secrets. Do not attach them to bug
  reports.

How decisions, rules and limits work in detail: [RUNTIME.md](https://github.com/gh-account77783/coding-agent-firewall/blob/master/RUNTIME.md).
The security picture and how to report a vulnerability: [SECURITY.md](https://github.com/gh-account77783/coding-agent-firewall/blob/master/SECURITY.md).

## Future work

- Continuing past a full session without starting over.
- Claude models as the checking model.

## Contributing

Please read [CONTRIBUTING.md](https://github.com/gh-account77783/coding-agent-firewall/blob/master/CONTRIBUTING.md).
It explains how to set up the project, run the tests and send a change.

## License

[Apache License 2.0](https://github.com/gh-account77783/coding-agent-firewall/blob/master/LICENSE).
Models you download separately have their own terms.
