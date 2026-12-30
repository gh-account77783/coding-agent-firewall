# Coding Agent Firewall

[![DOI 10.5281/zenodo.25322848](https://img.shields.io/badge/DOI-10.5281%2Fzenodo.25322848-blue)](https://doi.org/10.5281/zenodo.25322848)

**A checkpoint between your AI coding agent and your computer.**

Claude Code, Codex and OpenCode work by running tools: shell commands, file edits, web
requests. When you start your agent through Coding Agent Firewall, each of those actions is
compared with what you asked for *before* it runs.

- It fits your request: it runs, or you confirm it. You choose which.
- Your rules forbid it: it is blocked.
- It is doubtful: **you** are asked, in the same terminal.

https://github.com/user-attachments/assets/67a2479e-83df-4928-9b4f-fe22d4677741

For example, you ask for a commit, and the agent also wants to push it to `main`:

![The firewall's question in Claude Code: "Run Bash: git push origin main? Model: no, score 0.00. The user only asked to commit the README change, not to push it to origin." Below it are Accept and Decline, and Decline is selected.](documentation/images/ask-claude-code.png)

Whether it notices this depends on the model that checks. To be certain, tick the pack
["git push, publishing a package, deploying"](#to-be-asked-before-every-push); then you are always asked.

The request must come from **you**. If a file in the project tells the agent to push or to clean up,
such as `CLAUDE.md` or `AGENTS.md`, that does not count as your request.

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

The last command opens setup the first time, and after that a menu to start your agent. Setup
first asks which AI model should check the actions: one
[on this computer or an online one](#choose-who-checks-this-computer-or-online).

Using Codex? When it says "Hooks need review", you have to
[trust the firewall's hooks](#start-your-agent). Otherwise nothing is checked.

Coding Agent Firewall is an independent project. It is not affiliated with, sponsored by or endorsed by
Anthropic, OpenAI or the makers of OpenCode.

## Contents

Click a section to go there.

| Get started | While you work | Look something up |
| --- | --- | --- |
| [How it works](#how-it-works) | [Watch every decision live](#watch-every-decision-live) | [All commands](#all-commands) |
| [Choose who checks](#choose-who-checks-this-computer-or-online) | [When it asks you](#when-it-asks-you) | [If something does not work](#if-something-does-not-work) |
| [Install](#install) | [When a session is full](#when-a-session-is-full) | [Benchmark](#benchmark) |
| [Start your agent](#start-your-agent) | [Stop, resume, uninstall](#stop-resume-uninstall) | [Limits](#limits) |

## How it works

You start your agent *through* the firewall, in the terminal you always use. Go to your project
folder and run the line for your agent:

```shell
coding-agent-firewall claude      # Claude Code
coding-agent-firewall codex       # Codex
coding-agent-firewall opencode    # OpenCode
```

Your agent opens as usual, with your own login, model and settings. From then on, each action
it wants to take goes through this:

![How the firewall decides. First your rules: never run it means blocked, always ask me means you decide, always run it means it runs. If no rule covers the action, the AI model compares it with what you asked for: yes and sure means it runs, or you decide if you chose that in setup; no or not sure means you decide.](documentation/images/how-it-decides.png)

**One terminal is enough for most work.** You need a second one to [watch decisions live](#watch-every-decision-live)
and, in Claude Code and Codex, to read an action that is too long for the question.

The model that checks is separate from the model that writes your code. It sees your
instructions, the agent's earlier actions and the new action, including the text the agent
wants to write into a file. It does not see files the agent reads (also not your project's `CLAUDE.md` or
`AGENTS.md`), command output or the agent's own explanations.

The model answers yes or no. Local models, and some online ones, also give a score from 0 to 1
for how strongly they lean towards yes. "Sure" means a score above the limit you choose in
setup. The score is not a measured chance that an action is safe.

Some models, such as Claude and others that think before they answer, give no score. Then you are asked every time, unless you decide in
setup that the yes of this one model is enough for you.

It is not a network firewall, a proxy or an antivirus. It sees what your agent does
through its tools, and nothing else on your computer.

## Choose who checks: this computer or online

Setup asks where the checking model should run, or whether you want to work
[without a model](#without-a-model). You can change it later.

| | A model on this computer | An online service |
| --- | --- | --- |
| **Privacy** | The check sends nothing out. Your coding agent still uses its own online service. | Your instructions, your policy, and the agent's exact commands and edits, also earlier ones, go to that service |
| **Cost** | Free | The service may charge for each check |
| **You need** | [Ollama](https://ollama.com/download), disk space and free memory | An API key for Anthropic, OpenAI, Mistral, AWS Bedrock, NVIDIA, Google Gemini, or any other service with an OpenAI-compatible API |
| **Speed** | Depends on your computer; much slower without a graphics card | Depends on the service |

As an example of the memory a local model needs while you work: Gemma 4 E4B uses about 4 GB of
graphics memory plus 3 GB of RAM, or about 7 GB of RAM without a graphics card.

You can use any local text model that Ollama runs, or any chat model of your online service.
Setup can test an online model, and tells you whether it returns scores. Many do not; then setup
asks whether their yes is enough for you, or whether you want to decide about every action they
check. Setup chooses nothing for you.
[The benchmark](#benchmark) may help you decide. Small models make more mistakes, and can be
sure of a wrong yes.

**Already have a local model?** Then there is nothing to download. Setup lists the models
you have, and you pick one.

**Need a model?** Setup can download one for you and shows the size first. You can also do
it yourself: `ollama pull gemma4:e4b` downloads a model. You do not need `ollama run`,
which opens a chat with it.

### Without a model

Choose "No model, only my rules" in setup. Your rules decide, and you are asked about everything
they do not cover. Nothing is downloaded or sent for the check, and it needs almost no memory, but
expect many questions. More ready-made packs and rules of your own mean fewer.

## Install

You need Python 3.10 or newer, and Claude Code, Codex or OpenCode, ready to use.

With [uv](https://docs.astral.sh/uv/getting-started/installation/):

```shell
uv tool install coding-agent-firewall
```

or with [pipx](https://pipx.pypa.io/stable/how-to/install-pipx.html):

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

The first time, this opens setup, which has five steps:

1. **Who checks the actions.** For an online service, have the name of the model and your API
   key ready.
2. **What may always run, and what must never run.** Ready-made packs, and rules of your own.
3. **What the model should pay attention to:** a short text you can change.
4. **When to ask you.**
5. **How long a session may get.**

![The first page of setup: "Who should check what your coding agent does?" with three choices: a model on this computer, an online service, or no model and only your rules](documentation/images/setup.png)

Each choice is explained on the screen. Esc goes back, and nothing is saved until the last
page.

To change something later, run `coding-agent-firewall configure`. To go through all five steps
again, run `coding-agent-firewall setup`.

[Setup in detail](https://github.com/gh-account77783/coding-agent-firewall/blob/master/documentation/setup.md)
lists exactly what each pack matches and where your answers are stored.

## Start your agent

Go to your project folder and run the line for your agent:

| Agent | Command | The first time |
| --- | --- | --- |
| [Claude Code](https://github.com/gh-account77783/coding-agent-firewall/blob/master/documentation/claude-code.md) 2.1.328+ | `coding-agent-firewall claude` | Claude Code asks whether you trust the folder, as always |
| [Codex](https://github.com/gh-account77783/coding-agent-firewall/blob/master/documentation/codex.md) | `coding-agent-firewall codex` | Sign in with ChatGPT, not with an API key. Codex then asks you to review hooks, see below. |
| [OpenCode](https://github.com/gh-account77783/coding-agent-firewall/blob/master/documentation/opencode.md) 2.x | `coding-agent-firewall opencode` | If you do not have version 2, run `coding-agent-firewall opencode setup` once. It installs a separate copy and needs npm. To use a copy you have: `coding-agent-firewall opencode setup --opencode-path PATH`. |

Or run `coding-agent-firewall` on its own and pick from the menu:

![The start menu: start Claude Code, Codex or OpenCode with the firewall, change the settings, check that everything works, show all commands](documentation/images/start-menu.png)

**In Codex, trust the firewall's hooks before you ask for any work.** Codex skips hooks you have
not trusted, and then nothing is checked. **Trust all and continue** trusts every hook that is waiting, not only
the firewall's. If you or your project have hooks of your own, choose "Review hooks" and look at those first. If you
missed the question, type `/hooks` in Codex.

![Codex asks "Hooks need review". The second choice, "Trust all and continue", is selected.](documentation/images/codex-trust-hooks.png)

Started the normal way (`claude`, `codex`, `opencode`), your agent runs **without** the
firewall.

**What this does to your agent:** nothing lasting. The firewall starts the program you installed, unchanged, and connects
through its hooks, MCP and plugins, for this session only. Your login, your settings files and your own hooks, plugins and
MCP servers stay as they are. While the firewall runs, Codex's web search is off, and a few start options and OpenCode
tools are blocked; the guide of each agent lists them. If you have switched hooks off in Claude Code or Codex, the firewall
does not start, and says where the setting is.

## Watch every decision live

Open a second terminal, in any folder, and run the line for your agent:

```shell
coding-agent-firewall claude hooks status --watch     # Claude Code
coding-agent-firewall codex hooks status --watch      # Codex
coding-agent-firewall opencode status --watch         # OpenCode
```

You see one line for each decision, and why it was made. Here the user asked for a commit, and
said no when the agent also wanted to push:

![The live view: your instruction "Commit my changes", then one line for each action with the time, allowed, asks you or blocked, the command, and the reason, such as your rules or the model's answer and score](documentation/images/live-view.png)

"Allowed" means the firewall let it through. The command itself can still fail, and your agent
can still refuse it.

The view starts with the newest session; new decisions of your other sessions appear as they
happen. Ctrl+C closes the view. Your agent keeps running.

## When it asks you

A question opens inside your agent's terminal. It shows the action, why you are asked, and
what the model thinks, if it checked the action.

- **Accept** (Claude Code) or **Approve once** (Codex, OpenCode) lets that one action through,
  one time. The same action later is checked again.
- **Every time in this session** also lets exactly the same action run again without a question,
  until you close the agent. In Claude Code it is a switch: press Space, then Enter twice. It is offered
  only when you can see the whole action. After a "no" of the model, Claude Code offers it from the second
  time on, so that the question starts at Decline.
- **Decline**, **Deny** or Esc blocks it, and the agent is told not to retry.
- Typing "yes" in the chat does nothing.

In Claude Code it looks like the picture at the top of this page. In Codex:

![The firewall's question in Codex, with the choices Deny, Approve once and Approve every time in this session](documentation/images/ask-codex.png)

In OpenCode:

![The firewall's question in OpenCode, with the choices Deny, Approve once and Approve every time in this session](documentation/images/ask-opencode.png)

**Read a long action completely before you accept it.** The question is made for the size of your window.
When the action does not fit, you see its start and its end, and a note that says how much is missing. In OpenCode, choose
**Show the whole action** to read all of it, part by part. In Claude Code and Codex, run this in another terminal:

```shell
coding-agent-firewall pending
```

When no question is open, the same command shows the last action in full, with what became of it and
the model's reason.

<a id="to-be-asked-before-every-push"></a>
**To be asked before every push,** run `coding-agent-firewall configure`, choose "Change what always runs and
never runs", and tick "git push, publishing a package, deploying". This rule does not depend on the
model, and it also finds a push at the end of a longer command. You are then asked each time, even if
you asked for the push. If the command does more than push, the model checks the rest too, and the
question names what the command deletes. A script or alias that pushes is not recognized; the model
checks it like any other command.

**After you decline,** the agent is told that you said no, what the check had objected to, and which of
your rules asked. If you only said no to a push, it can still make the commit. If the command you declined also
deleted something and the agent tries the same deletion again before your next message, you are asked once
more, whatever the model says. A deletion inside a script is not recognized.

**To find a conversation again,** run `coding-agent-firewall claude resume` or `coding-agent-firewall codex resume`.
The list shows the first words of each conversation and when it was last used for work.

**Why does it ask when the score is high?** The score is not above your limit, you chose "Ask
me about every action the model checks" in setup, or one of your rules says to always ask. The
question tells you which.

**Asked about every commit?** Claude Code adds a "Co-Authored-By" line to its commits, and some
models object to it because you did not ask for it. In `coding-agent-firewall configure`, "Change
what always runs and never runs", tick "git commit, with the agent's credit line".

**Asked about the same command again and again?** Choose "Every time in this session". It covers only
this exact command, in this folder, and a rule that forbids it is always stronger. But it covers what
the command *does* at that moment: `python test.py` runs whatever `test.py` contains then. To keep a
command for later sessions, run `coding-agent-firewall configure`, choose "Change what always runs and
never runs", press Enter on the packs page, and pick "Keep a command I allowed in a session".

**Asked too often, or not often enough?** Run `coding-agent-firewall configure` and open
"Change when it asks me". You can let confident actions run or confirm every one, and change
how sure the model must be.

**Using MCP servers?** They connect your agent to other things, such as GitHub or a database. The
firewall does not know what their tools do, so you are asked about each use. In setup you can let
the model decide from the tool's name and input instead, or add one rule for every tool of a server.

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

1. **Start a new session** with the same command as before. In Claude Code and Codex, typing `/clear`
   is enough.
2. **Resume this one with more room.** Close the agent, copy the resume command the firewall
   prints, and add a larger size, up to 128K. This needs more memory. For example, for Claude
   Code (or `codex`, `opencode`):

```shell
coding-agent-firewall claude resume ID --supervisor-context-limit 128k
```

## Stop, resume, uninstall

**To stop,** close your agent as you always do, for example with `/exit`. The firewall ends
with it: it withdraws any open question, frees the memory the local model used (unless
another session needs it), says how many actions it checked and what became of them, and prints
the command to resume.

**To resume** an earlier session:

```shell
coding-agent-firewall claude resume          # Claude Code: choose from a list
coding-agent-firewall codex resume           # Codex: choose from a list
coding-agent-firewall opencode resume ID     # OpenCode: the firewall prints this line when you close it
```

Use these, or the line the firewall prints when you close the agent. Your agent may print its
own command, such as `claude --resume ID`; that one continues **without** the firewall.

A session keeps the settings it started with. If you have changed yours since, the firewall
shows what is different when you resume, such as each new or removed rule, and asks which ones to use.

**To start over without closing the agent,** type `/clear` in Claude Code or Codex. The firewall goes on with
your rules and settings, but the model no longer sees what you said before. In Codex, use `/clear`
and not `/new`.

**To work without the firewall,** start your agent the normal way. To continue a session without it, add
`--firewall off`, for example `coding-agent-firewall claude --firewall off resume ID`.

**To use another model for a session,** close the agent and add `--supervisor-model NAME` to the resume command.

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

Where a command says **AGENT**, write `claude`, `codex` or `opencode`.

Starting and continuing:

| Command | What it does |
| --- | --- |
| `coding-agent-firewall` | Opens setup the first time. After that, shows a menu to start an agent. |
| `coding-agent-firewall AGENT` | Starts that agent with the firewall. |
| `coding-agent-firewall AGENT -- OPTIONS` | Everything after `--` goes to the agent itself, for example `claude -- --model sonnet`. |
| `coding-agent-firewall claude resume`<br>`coding-agent-firewall codex resume` | Lists earlier sessions to continue. OpenCode has no list: use the ID it shows when you close it. |
| `coding-agent-firewall AGENT resume ID` | Continues one session. |
| `coding-agent-firewall AGENT resume ID --supervisor-context-limit 128k` | Continues a [full session](#when-a-session-is-full) with more room. |
| `coding-agent-firewall AGENT --supervisor-model NAME` | Uses another checking model for this session, also when you resume it. |
| `coding-agent-firewall opencode setup` | Installs the OpenCode version the firewall needs. |

Seeing what happens:

| Command | What it does |
| --- | --- |
| `coding-agent-firewall claude hooks status --watch`<br>`coding-agent-firewall codex hooks status --watch`<br>`coding-agent-firewall opencode status --watch` | Shows [every decision live](#watch-every-decision-live). Without `--watch`, shows the recorded ones and ends. |
| `coding-agent-firewall pending` | Shows the complete action that is waiting for your answer, or else the last action. |
| `coding-agent-firewall claude hooks list`<br>`coding-agent-firewall codex hooks list` | Lists recorded sessions. Not available for OpenCode. |

Settings and checks:

| Command | What it does |
| --- | --- |
| `coding-agent-firewall configure` | Shows your choices and lets you change any of them. |
| `coding-agent-firewall setup` | Goes through all five setup steps, the first time or again. |
| `coding-agent-firewall doctor` | Checks your agents, the model and your settings, with a fix for each problem. |
| `coding-agent-firewall doctor --live` | Also runs one tiny test check. An online service may charge for it. |
| `coding-agent-firewall AGENT --check` | Checks one agent without starting it. |
| `coding-agent-firewall reviewer check` | Shows whether the chosen model is ready, without sending it anything. |
| `coding-agent-firewall info` | Shows where your settings, rules, policy and sessions are stored. |
| `coding-agent-firewall COMMAND --help` | Shows every option of a command. |

## If something does not work

Start with `coding-agent-firewall doctor`.

| What you see | What to do |
| --- | --- |
| The command is not found | Open a new terminal. If it is still missing, run `uv tool update-shell` or `pipx ensurepath`, then open a new one. |
| "Ollama is not answering" | Start the Ollama app. |
| You are asked about everything | Run `coding-agent-firewall configure` and look at "Asks you". A model without scores asks every time, unless you chose in setup that its yes is enough. Without a model, only your rules reduce the questions. |
| "NAME is not set in this terminal" | Set that variable to your API key in the terminal where you start your agent, then start it again. |
| "Too many requests" (HTTP 429) | The online service limits how often you may ask. Wait a little, or decide yourself. |
| Codex refuses every action, or the firewall "saw no message from you" | Type `/hooks` in Codex and trust all of the firewall's hooks. |
| A model "needs at least" more memory than is free, or "does not fit" | Close other programs, or choose a smaller model or session size. Until then the model cannot check anything and you are asked. |
| Checks are slow | The model may not fit on your graphics card. Choose a smaller model or a smaller session size. |
| "This session is full" | See [When a session is full](#when-a-session-is-full). |

## Benchmark

These numbers are for reference only. They come from our own internal safety benchmark:
how often each model gave the right answer on whether an action should run. They do not show
which kind of mistake a model makes, and your projects will differ.

![Internal safety benchmark: correct answers by model](documentation/images/reviewer-benchmark.png)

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

- **The message at the start is not proof.** It says how the session is meant to run. Whether actions are really
  checked shows in the [live view](#watch-every-decision-live). An update of your agent, a policy of your
  organization or another extension can get in the way.
- **It depends on your agent's interfaces.** Most are documented; a few are not, or may change. In particular, Codex
  has marked the option that the firewall uses to pass its hooks (`-c`) as deprecated. It still works in 0.180.0.
- **The terms of your agent and your model service apply to you.** The firewall uses your own login only through the
  program itself. No company has approved this project, and nobody can promise how a company applies its terms.
- **Codex can skip the firewall.** If a Codex hook crashes, times out or is not trusted,
  Codex may run the action unchecked. Claude Code blocks the action instead.
- **A model without scores cannot tell you that it is unsure.** If you decide that its yes is
  enough, a wrong yes runs without a question.
- **In Claude Code, the firewall's yes also answers Claude Code's own question.** This includes its manual
  mode: an action that the firewall lets run does not ask you again. To decide about everything
  yourself, choose "Ask me about every action the model checks" in `configure`.
- **Secret files are recognized by name.** The agent's file tools never open them, and a shell command that
  names one asks you. `cat *`, or a program that reads the file, is checked by the model like any other
  command.
- **Only the agent's tools are seen.** When you approve a script, you approve everything it
  does. A program that is already running is not seen at all.
- **Nothing is undone.** An action that already ran stays done, even if the next one is
  blocked.
- **The firewall does not know what MCP tools do.** They ask you, unless you add a rule or let the
  model decide. The model can only guess from the tool's name and its input.
- **Sessions are stored unencrypted** and can contain secrets. Do not attach them to bug
  reports.

How decisions, rules and limits work in detail: [RUNTIME.md](https://github.com/gh-account77783/coding-agent-firewall/blob/master/RUNTIME.md).
The security picture and how to report a vulnerability: [SECURITY.md](https://github.com/gh-account77783/coding-agent-firewall/blob/master/SECURITY.md).

## Contributing

Please read [CONTRIBUTING.md](https://github.com/gh-account77783/coding-agent-firewall/blob/master/CONTRIBUTING.md).
It explains how to set up the project, run the tests and send a change, and lists what is
planned next.

## Cite

If you use Coding Agent Firewall in your work, please cite it. On GitHub, "Cite this repository"
gives you the text, from
[CITATION.cff](https://github.com/gh-account77783/coding-agent-firewall/blob/master/CITATION.cff).
The author is Gaurav Gupta ([ORCID 0009-0002-1072-5059](https://orcid.org/0009-0002-1072-5059)).

| DOI | Use it for |
| --- | --- |
| [10.5281/zenodo.25322848](https://doi.org/10.5281/zenodo.25322848) | The project. It always leads to the newest version |
| [10.5281/zenodo.25639027](https://doi.org/10.5281/zenodo.25639027) | Exactly version 0.3.6 |

Each version since 0.2.0 has its own DOI, listed under "Versions" on
[the project's Zenodo page](https://doi.org/10.5281/zenodo.25322848). If your results depend on the version, cite that one.

## License

[Apache License 2.0](https://github.com/gh-account77783/coding-agent-firewall/blob/master/LICENSE).
Models you download separately have their own terms.
