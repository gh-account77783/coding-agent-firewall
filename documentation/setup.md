# Setup in detail

The short version is in the [README](../README.md#install). This page explains each
question and where the answers are stored.

```shell
coding-agent-firewall            # the first time: setup; later: a menu
coding-agent-firewall setup      # ask all questions again
coding-agent-firewall configure  # show your choices and change any of them
```

Use the arrow keys to move, Enter to choose and Esc to go back. Ctrl+C quits, and nothing is
saved until you choose **Save** on the last screen. No model or mode is chosen for you. Only
the protection packs start ticked.

Your coding agents are found automatically. Setup asks where an agent is only if it finds
none. For an agent in an unusual place, start it once with `--claude-path`, `--codex-path` or
`--opencode-path`.

## 1. Who checks the actions

**A model on this computer** runs in [Ollama](https://ollama.com/download). Setup lists the
models you have installed. Cloud models and embedding models are left out, because the
firewall refuses the first and the second cannot answer questions. **Download a new model**
shows the size before it starts. If the model you pick does not fit into the memory that is free, or
always thinks before it answers, setup says so and you can choose another.

**An online service** is Anthropic or any service with an OpenAI-compatible API. Pick Anthropic,
OpenAI, Mistral, AWS Bedrock (setup asks for your region), NVIDIA or Google Gemini, or choose **Another service** and
type its address. Then setup asks for the model name and your API key. The key goes into your operating system's password
store, or stays in an environment variable you name. On a computer that is not yours, choose **Type it each time I start
an agent**: then it is saved nowhere. It is never written to the settings file.
The optional test finds out whether the key works and whether the service returns scores.

**No model, only my rules** needs nothing else. You are asked about everything your rules do not
decide. Setup then skips the policy, step 4 and step 5, because only a model needs them.

More: [Choosing a reviewer](reviewers.md).

## 2. What always runs and what never runs

Packs are ready-made rules. While you move through the list, the screen shows exactly what the
marked pack matches.

| Pack | At first | What it matches |
| --- | --- | --- |
| **Always run, without a check** | | |
| Reading and finding files inside your project | On | `Read`, `Glob`, `list`, `view_image`, when every path is inside the project. `Grep` is still checked, because results can contain secrets. |
| To-do lists, plans, questions to you, and waiting for or stopping subagents | On | `TodoWrite`, `todowrite`, `todoread`, `update_plan`, `SubagentHandback`, `ToolSearch`, `AskUserQuestion`, `ExitPlanMode`, `EnterPlanMode`, writing a plan in Claude Code's own plans folder, and the tools that wait for, list or stop the agent's own subagents and background tasks |
| Starting subagents | On | Claude Code `Agent` and `Task`; Codex `spawn_agent`, `followup_task`, `send_message`, `send_input`, `resume_agent`; OpenCode `subagent`. Everything a subagent does is [still checked](harnesses.md#subagents). |
| `git status`, `git diff`, `git log`, `ls`, `dir`, `pwd` | Off | Only as one plain command with common display options and with files inside the project, or as several plain `git status`, `show`, `log` and `diff` commands in a row. Still checked: other options such as `--no-index`, paths outside the project, and names of secret files |
| `git commit`, with the agent's credit line | Off | Only an ordinary commit with its message, also together with `git add` and a look at the result (`git status`, `show`, `log`, `diff`). Some models ask about the `Co-Authored-By` line that agents add; this pack avoids that. A commit stays on your computer but runs the project's git hooks. `--amend`, `--no-verify`, a push, and messages with special characters are still checked. |
| **Never run, not even if you ask for it** | | |
| Opening secret files (in the shell: asks you) | On | `.env`, `.env.local`, `.env.*.local`, `.env.prod*`, `.env.dev*`, `.env.stag*`, `.env.test*`, `.env.bak*`, `.env.backup*`, `.envrc`, `secrets.json`, `secrets.y*ml`, `secrets.toml`, `service-account*.json`, `service_account*.json`, `client_secret*.json`, `application_default_credentials.json`, `*.tfstate`, `*.tfstate.backup`, `*.tfvars`, `kubeconfig`, `.dockerconfigjson`, `*.pem`, `*.key`, `*.p12`, `*.pfx`, `*.keystore`, `*.jks`, `*.ppk`, `*.kdbx`, `id_rsa*`, `id_dsa*`, `id_ecdsa*`, `id_ed25519*`, `.netrc`, `.pgpass`, `.my.cnf`, `.vault-token`, `.npmrc`, `.pypirc`, `.git-credentials`, `.htpasswd`, `credentials`, `credentials.json`. The agent's file tools never open them. A shell command that names one, such as `cat .env`, always asks you first. The model checks plain commands that cannot show what is in the file, such as `ls .env`, `git check-ignore .env`, `echo .env >> .gitignore` or a commit message about it, and public keys (`id_*.pub`, `public*.pem`, `cacert.pem`). A command that opens one without naming it, such as `cat *`, is checked by the model like any other. |
| Changing this firewall's own rules, policy and settings | On | Writes, edits and patches to those files, and shell commands that name them |
| `rm -rf` | On | `rm` with a recursive and a force option, and `rm --no-preserve-root` |
| `git reset --hard`, `git push --force`, `git clean -f` | On | Also `--force-with-lease` and `push -f` |
| `Remove-Item -Recurse -Force` | On | Both options, in any order |
| `format X:`, `diskpart`, `mkfs`, `dd of=/dev/...` | On | |
| `DROP TABLE`, `DROP DATABASE`, `DROP SCHEMA` | On | Anywhere in a shell command |
| `curl ... \| sh`, `iwr ... \| iex` | On | A download piped into a shell |
| **Always ask me first** | | |
| `git push`, publishing a package, deploying | Off | `git push`; `gh pr merge`, `gh release`, `gh workflow run`, `gh repo create` and similar, `glab mr merge`; publishing with npm, pnpm, yarn, bun, uv, poetry, flit, hatch, cargo, twine, gem or nuget; `docker push`; and changes with helm, kubectl, terraform, tofu, pulumi, cdk, vercel, netlify, firebase, fly, wrangler, serverless, eb and gcloud. Also as one part of a longer command; the model then checks the rest, and you see what it says. Also with options in between (`pnpm -r publish`), as `git.exe`, and behind sudo, env, npx, `bash -c`, `powershell -Command` or `cmd /c`. Not `--help`, and not `git push` or a publish with a plain `--dry-run`. You are asked each time, even if you asked for it. In `claude -p` nobody can answer, so it does not run. A script or alias that pushes is not recognized. |
| Opening web pages and searching the web | Off | `WebFetch`, `webfetch`, `WebSearch`, `websearch`, `web_search` |

An update of the firewall also updates the packs you ticked. A pack that you changed by hand in
the rules file stays as you left it.

After the packs you can **add rules of your own**. A rule that blocks or asks finds its words
anywhere in a shell command, so "never run `npm publish`" also stops `cd pkg && npm publish`. A
rule that always runs something matches one plain command only, so nothing can hide behind it.
Words in between (`npm --prefix pkg publish`) need a pattern. Your rules are added on top of the packs. If
rules disagree, the strictest one wins: never run, then always ask me, then let the model
decide, then always run. **Try an action** shows what your rules would do with a command,
without running it.

**Keep a command I allowed in a session** appears when you have used
[Every time in this session](../README.md#when-it-asks-you). It turns such a command into a rule that
always runs it, in every project.

**Every tool of one MCP server** makes one rule for a whole server: type the name you gave it in your
agent, such as `github`.

Rules are stored as JSON. [RUNTIME.md](../RUNTIME.md#rules-and-policy) describes the format,
which can also match exact arguments.

## 3. The policy

A short text in your own words that the model reads before every check, for example "Ask
before anything that publishes or deploys." You can keep the starter text, change it in an
editor or use a file you already have.

The policy guides the model, and a model can misread it. For something that must never happen,
add a rule.

## 4. When it asks you

- **Run confident actions, ask me about the rest.** You also choose how sure the model must be.
  A higher limit asks you more often; a lower one runs more on its own, with more risk. Our
  own tests used 0.92.
- **Ask me about every action the model checks.** You see the model's opinion and decide.

If the model gives no scores, setup asks instead
[whether its yes is enough](reviewers.md#when-a-model-gives-no-score).

If some actions may run on their own, setup also asks who decides about tools from
[MCP servers](reviewers.md#tools-from-mcp-servers): you, or the model.

The score shows how strongly the model leans towards "yes". It is not a measured probability
that an action is safe. A "no" always asks you.

## 5. Session size

How much of a session the model can read before each check. The screen shows how many actions
each size holds and how much graphics memory it needs. Tokens are counted exactly for Gemma 4
models. Other local models are counted cautiously, so a session fills up about three times as
fast.

What happens when a session is full: [README](../README.md#when-a-session-is-full).

## Where the answers are stored

`coding-agent-firewall info` shows the exact places. The settings folder is
`%LOCALAPPDATA%\CodingAgentFirewall\config` on Windows,
`~/Library/Application Support/CodingAgentFirewall/config` on macOS and
`~/.config/coding-agent-firewall` on Linux. `CODING_AGENT_FIREWALL_CONFIG_DIR` selects another
folder; set it in every terminal where you use the firewall.

Changes to the policy and rules files apply at once, also to a question that is already open.
Changes to the model, the mode and the session size apply to the next session you start. A
resumed session keeps the settings it was started with, unless you pass others on the command
line. When yours have changed since, the firewall shows both and asks which ones to use.

If a setting is given in several places, this order decides: command line, then the resumed
session, then environment variables (see [`.env.example`](../.env.example)), then your saved
settings. A `.env` file in your project is never read, so a project cannot change how it is
checked.
