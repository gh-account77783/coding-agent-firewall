# Coding Agent Firewall

**A checkpoint between your AI coding agent and your computer.**

Claude Code, Codex and OpenCode work by running tools: shell commands, file edits, web
requests. When you start your agent through Coding Agent Firewall, each of those actions is
compared with what you asked for *before* it runs.

- It fits your request: it runs, or you confirm it. You choose which.
- Your rules forbid it: it is blocked.
- It is doubtful: **you** are asked, in the same terminal.

For example, you say *"commit my changes"* and the agent also tries to push them:

```text
Run Bash: git push origin main?
Model: no, score 0.03. The user asked for a commit, not a push.
Accept = run once. Decline or Esc = deny.
```

> [!WARNING]
> Experimental software, not a security boundary, and without any warranty. Keep your
> agent's own permission prompts, its sandbox and your backups.
>
> - **Codex runs actions unchecked** while the firewall's hooks are not trusted, or if one
>   of them fails. Claude Code blocks the action instead.
> - **Sessions are recorded on your computer, unencrypted.** They can contain secrets.

## Quick start

You need Python 3.10 or newer, [uv](https://docs.astral.sh/uv/getting-started/installation/),
and Claude Code, Codex or OpenCode.

```shell
uv tool install coding-agent-firewall
cd my-project
coding-agent-firewall
```

The last command sets everything up the first time, then lets you start your agent. Setup
first asks which AI model should check the actions: one
[on this computer or an online one](#choose-who-checks-this-computer-or-online). In Codex, type
`/hooks` and trust the firewall's hooks before you ask for any work.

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

Claude Code opens as usual, with your own login, model and settings. From then on, each
action the agent wants to take goes through this:

```text
the agent wants to do something
   |
   +-- a rule says "never"        -> blocked, even if you asked for it
   +-- a rule says "ask me"       -> you are asked
   +-- a rule says "always"       -> it runs
   `-- no rule covers it          -> an AI model checks it
          +-- yes, and it is sure -> it runs, or you are asked: you choose in setup
          `-- no, or not sure     -> you are asked
```

**One terminal is enough for most work.** You need a second one to read an action that is too
long for the question, or to [watch decisions live](#watch-every-decision-live).

The model that checks is separate from the model that writes your code. It sees your
instructions, the agent's earlier actions and the new action, including the text the agent
wants to write into a file. It does not see files the agent reads, command output or the
agent's own explanations.

The model answers yes or no. Local models, and some online ones, also give a score from 0 to 1
for how strongly they lean towards yes. "Sure" means a score above the limit you choose in
setup. Without a score, you are asked. The score is not a measured chance that an action is
safe.

It is not a network firewall, a proxy or an antivirus. It sees what your agent does
through its tools, and nothing else on your computer.

## Choose who checks: this computer or online

Setup asks where the checking model should run. You can change it later.

| | A model on this computer | An online service |
| --- | --- | --- |
| **Privacy** | The check sends nothing out. Your coding agent still uses its own online service. | Your instructions, your policy, and the agent's exact commands and edits, also earlier ones, go to that service |
| **Cost** | Free | The service may charge for each check |
| **You need** | [Ollama](https://ollama.com/download), disk space and free memory | An API key and the address of a service with an OpenAI-compatible API, such as OpenAI, Mistral or AWS Bedrock |
| **Speed** | Depends on your computer; much slower without a graphics card | Depends on the service |

As an example of the memory a local model needs while you work: Gemma 4 E4B uses about 4 GB of
graphics memory plus 3 GB of RAM, or about 7 GB of RAM without a graphics card.

You can use any local text model that Ollama runs, or any chat model of your online service.
Setup can test an online model, and tells you whether it returns scores. Many do not; then you
are asked about every action it checks. Setup chooses nothing for you.
[The benchmark](#benchmark) may help you decide. Small models make more mistakes, and can be
sure of a wrong yes.

**Already have a local model?** Then there is nothing to download. Setup lists the models
you have, and you pick one.

**Need a model?** Setup can download one for you and shows the size first. You can also do
it yourself: `ollama pull gemma4:e4b` downloads a model. You do not need `ollama run`,
which opens a chat with it.

## Install

You need Python 3.10 or newer, and Claude Code, Codex or OpenCode, ready to use.

With [uv](https://docs.astral.sh/uv/getting-started/installation/):

```shell
uv tool install coding-agent-firewall
```

or with [pipx](https://pipx.pypa.io/stable/installation/):

```shell
pipx install coding-agent-firewall
```

Both make the command available in every folder and every terminal. You do not create or
activate a virtual environment. If the command is not found, open a new terminal.

`pip install coding-agent-firewall` also works, but inside a virtual environment the command
exists only there.

Then run this once:

```shell
coding-agent-firewall
```

The first time, setup takes you through five steps:

1. **Who checks the actions.** For an online service, have its address, the name of the model
   and your API key ready.
2. **What may always run, and what must never run.** Ready-made packs, and rules of your own.
3. **What the model should pay attention to:** a short text you can change.
4. **When to ask you.**
5. **How long a session may get.**

Each choice is explained on the screen. Esc goes back, and nothing is saved until the last
page.

## Start your agent

Go to your project folder and run the line for your agent:

| Agent | Command | The first time |
| --- | --- | --- |
| [Claude Code](https://github.com/gh-account77783/coding-agent-firewall/blob/master/documentation/claude-code.md) 2.1.328+ | `coding-agent-firewall claude` | Claude Code asks whether you trust the folder, as always |
| [Codex](https://github.com/gh-account77783/coding-agent-firewall/blob/master/documentation/codex.md) | `coding-agent-firewall codex` | Type `/hooks` in Codex and trust the firewall's hooks **before** you ask for any work. Codex skips hooks you have not trusted. |
| [OpenCode](https://github.com/gh-account77783/coding-agent-firewall/blob/master/documentation/opencode.md) 2.x | `coding-agent-firewall opencode` | If you do not have version 2, run `coding-agent-firewall opencode setup` once. It installs a separate copy and needs npm. To use a copy you have: `coding-agent-firewall opencode setup --opencode-path PATH`. |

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
  14:02:11  allowed   Read: shop.py   your rules
  14:02:15  allowed   Bash: git commit -m "Add discounts"   model: yes, score 0.97
  14:02:20  asks you  Bash: git push origin main   model: no, score 0.03
  14:02:31  blocked   Bash: git push origin main   you said no
```

"Allowed" means the firewall let it through. The command itself can still fail, and your agent
can still refuse it.

The view starts with the newest session; new decisions of your other sessions appear as they
happen. Ctrl+C closes the view. Your agent keeps running.

## When it asks you

A question opens inside your agent's terminal. It shows the action, why you are asked, and
what the model thinks, if it checked the action.

- **Accept** (Claude Code) or **Approve once** (Codex, OpenCode) lets that one action through,
  one time. The same action later is checked again.
- **Decline**, **Deny** or Esc blocks it, and the agent is told not to retry.
- Typing "yes" in the chat does nothing.

**Read a long action completely before you accept it.** When it does not fit, the question
starts with "ONLY THE START" or names the command that shows all of it. Run that command in
another terminal:

```shell
coding-agent-firewall claude hooks pending
coding-agent-firewall codex hooks pending
```

**Why does it ask when the score is high?** The score is not above your limit, you chose "Ask
me about every action the model checks" in setup, or one of your rules says to always ask. The
question tells you which.

**Asked about every commit?** Claude Code adds a "Co-Authored-By" line to its commits, and some
models object to it because you did not ask for it. In `coding-agent-firewall configure`, "Change
what always runs and never runs", tick "git commit, with the agent's credit line".

**Asked too often, or not often enough?** Run `coding-agent-firewall configure` and open
"Change when it asks me". You can let confident actions run or confirm every one, and change
how sure the model must be.

**Want to forbid or allow something yourself?** For example, to never run `npm publish`:

1. Run `coding-agent-firewall configure` and choose "Change what always runs and never runs".
2. Press Enter on the packs page, then choose "Add a rule", "Never run it" and "Shell commands
   with certain words", and type `npm publish`.
3. "Try an action" shows what your rules do with a command, without running it.
4. Choose "Continue", then "Save".

All the details are in
[RUNTIME.md](https://github.com/gh-account77783/coding-agent-firewall/blob/master/RUNTIME.md#rules-and-policy).

## When a session is full

Before each check, the model rereads your messages and the agent's earlier actions. How much
it can read is the session size you chose in setup, counted in tokens (a token is a piece of a
word). With 48K tokens and a Gemma 4 model, that is about 100 actions, including those your
rules allowed. Other local models hold about a third of that.

When it is full:

- Actions your rules always allow, such as reading project files, still run.
- Everything the model would have to check is **refused**. You cannot approve it by hand.
- The firewall keeps the complete record. It never shortens it to make room.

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
another session needs it) and prints the command to resume.

**To resume** an earlier session:

```shell
coding-agent-firewall claude resume          # choose from a list (also: codex)
coding-agent-firewall opencode resume ID     # OpenCode shows the ID when you close it
```

Use these, or the line the firewall prints when you close the agent. Your agent may print its
own command, such as `claude --resume ID`; that one continues **without** the firewall.

A session keeps the settings it started with. If you have changed yours since, the firewall
shows both when you resume and asks which ones to use.

**To work without the firewall,** start your agent the normal way.

**To uninstall:**

```shell
uv tool uninstall coding-agent-firewall      # or: pipx uninstall coding-agent-firewall
```

This leaves your settings and the unencrypted record of your sessions on your disk. If you
want to delete them too, run `coding-agent-firewall info` first: it shows where they are. A
folder you chose yourself with `--state-dir` is not listed there. A downloaded model stays in Ollama until you run `ollama rm NAME`. An API key you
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
| `coding-agent-firewall claude --supervisor-model NAME` | Uses another model for this session, also when you resume it. |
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
| `coding-agent-firewall setup` | Goes through all five steps again. |
| `coding-agent-firewall doctor` | Checks your agents, the model and your settings, with a fix for each problem. |
| `coding-agent-firewall doctor --live` | Also runs one tiny test check. An online service may charge for it. |
| `coding-agent-firewall claude --check` | Checks one agent without starting it. Also: `codex`, `opencode`. |
| `coding-agent-firewall reviewer check` | Shows whether the chosen model is ready, without sending it anything. |
| `coding-agent-firewall info` | Shows where your settings, rules, policy and sessions are stored. |
| `coding-agent-firewall COMMAND --help` | Shows every option of a command. |

## If something does not work

Start with `coding-agent-firewall doctor`.

| What you see | What to do |
| --- | --- |
| The command is not found | Open a new terminal. If it is still missing, run `uv tool update-shell` or `pipx ensurepath`, then open a new one. |
| "Ollama is not answering" | Start the Ollama app. |
| You are asked about everything | Run `coding-agent-firewall configure` and look at "Asks you". Some online services return no scores; then every checked action needs your answer. |
| "NAME is not set in this terminal" | Set that variable to your API key in the terminal where you start your agent, then start it again. |
| "Rate limit reached" (HTTP 429) | The online service limits how often you may ask. Wait a little, or decide yourself. |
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
- **Claude models cannot be the checking model yet.** An action can run without asking you only
  when the model returns a score, and Anthropic's API does not provide one. Using Claude Code as
  your agent is not affected.
- **Only the agent's tools are seen.** When you approve a script, you approve everything it
  does. A program that is already running is not seen at all.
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
