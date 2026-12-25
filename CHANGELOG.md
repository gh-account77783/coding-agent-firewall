# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow
[Semantic Versioning](https://semver.org/).

## [0.3.6] - 2026-12-26

### Fixed

- **OpenCode cannot go on unnoticed without the firewall.** The check before the start looked at another process than the
  session itself. If the plugin failed only in the session, OpenCode ran everything unchecked although the start message
  said that the firewall was on. Found in a test that forced this failure; not seen in normal use. Now a plugin that cannot
  start blocks every action, the session has to confirm the firewall itself, and OpenCode is closed if it does not. If the
  plugin vanishes completely, `opencode run` may still act in the first seconds before it is closed; the message says so.
- **Commands in subfolders work in Codex.** Codex 0.180.0 reports the folder of a command, and the firewall refused every
  command that did not run in exactly the folder you started in ("identity is invalid"). Now they are checked like all
  others, and the question names the folder. A command outside of the project folder is refused with the reason.
- **Hooks you switched off stay off.** With `disableAllHooks` in Claude Code or `features.hooks = false` in Codex, the
  firewall's start switched all your hooks on again. Now it does not start and says where the setting is. The same if a
  file of your organization allows only its own hooks.
- **An MCP server of yours named `coding_agent_firewall` is not replaced in Codex.** The firewall asks you to rename it.
- The start message says "Starting with the firewall" instead of "The firewall is on", because it is written before the
  agent runs.
- The README says that the project is independent of Anthropic, OpenAI and OpenCode, what it depends on, and that "Trust
  all" in Codex also trusts other hooks.

### Added

- **An API key that is saved nowhere,** for a computer that is not yours or a cloud machine. Choose "Type it each time I
  start an agent" in setup, with any online service. The firewall asks for the key at each start and keeps it only
  until you close the agent. While the agent runs, its own commands could read the key, as with any environment variable.
- **Google Gemini** is in setup's list of online services. In our test it returned no scores, so setup asks whether its yes
  is enough for you.
- **"Show the whole action" in OpenCode's questions.** When a question leaves out a part of the action or of the model's
  reason, this answer shows all of it, part by part. Enter only goes to the next part; you can deny or approve from every
  part. A second terminal is no longer needed for this.

### Changed

- A question about a long action in OpenCode uses all the lines your window has, and no longer spends them on lines such as
  a lone quotation mark. In `opencode mini`, the answers stay in view.
- When an online service refuses a request (HTTP 400), the message names the API key and the model as possible causes.
  Google answers a wrong key this way.
- `opencode hooks status --watch` opens the live view, as for Claude Code and Codex. Before, it ended with an error that
  did not name the right command, `opencode status --watch`.
- The README's command table shows the exact command for each agent where they differ.

## [0.3.5] - 2026-12-25

### Fixed

- **`opencode mini` and `opencode run` could work without any check, although the firewall said it was on.** These two
  modes of OpenCode take their folder from the variable `PWD`. If it named another folder than the one the firewall had
  checked, for example because the project was opened through a link in Git Bash, or with `--workspace`, OpenCode went on
  without the firewall's plugin: nothing asked and nothing was recorded. OpenCode now gets the right folder. If it
  still works in another one, the plugin blocks every action and says why. OpenCode's normal window, Claude Code and Codex
  did not show this. Found in 0.3.4; earlier versions start OpenCode in the same way.
- The README's link to pipx works again.

## [0.3.4] - 2026-12-24

### Fixed

- **A deletion in a command you declined no longer comes back without a question.** You declined a command that
  deleted a folder and pushed; the agent took only the push as refused and proposed the rest again, and the folder was
  deleted when the model agreed. A command runs as a whole or not at all, so the firewall cannot know which part you
  did not want. If the same deletion is proposed again before your next message, it now asks you once more, whatever
  the model says, and the agent is told that your reason is not known. Works in Claude Code, Codex and OpenCode.
  A deletion inside a script is not recognized.

## [0.3.3] - 2026-12-24

You see what you approve: fixes for questions that hid something, found in a long trial of 0.3.2.

### Fixed

- **A question about a push no longer hides the rest of the command.** With the pack "git push, publishing a
  package, deploying", a command that also deleted files asked only about the push, and the model did not check
  it. Now the model checks the whole command, and the question names what is deleted. The same holds for the pack for secret
  files and for "always ask" rules of your own. A push alone still asks at once; otherwise the question waits at most 30
  seconds for the model.
- **"Every time in this session" can no longer be chosen without seeing it.** In a small OpenCode window it was out of
  sight, but could be selected. Questions are now made for the size of your window, and this answer is offered
  only when the whole action can be read.
- **More ways to push or publish are recognized,** such as `git.exe push`, `pnpm -r publish`,
  `npm --workspace a publish`, and a push behind `sudo -E`, `npx`, `powershell -Command` or `cmd /c`.
- **After you decline a push, the agent still makes the commit.** It is told which part of the command your rule asked about.
- An agent that may not open `.env` with its file tools is told that a shell command would ask you. Before, a
  task such as "write a `.env.example`" was a dead end.
- `pending` no longer says "The model wrote" when a rule decided.
- `doctor` no longer calls an online model ok before it has been tested.
- In a small window, setup says how much of a page is cut off, and Page Up and Page Down scroll it.

### Changed

- `git push --help`, `git push --dry-run` and a publish with a plain `--dry-run` no longer always ask; the model checks them.
- Commands that name a secret file but cannot show what is in it, such as `ls .env`, `git check-ignore .env`, adding it
  to `.gitignore` or a commit message about it, are checked by the model and no longer always ask.
- In Claude Code, a question after a "no" of the model starts at Decline. The switch "Every time in this session" comes
  once you have accepted the same action before.
- The list of conversations to resume shows the first words of each and the time of the last work.
  `claude -- --continue` says which conversation opens, and when a newer one without the firewall exists.
- "Response lacks comparable PASS/BLOCK label probabilities" now reads "The model gave no score, so you decide."

If you ticked these packs in an earlier version, you get the new rules without doing anything.

## [0.3.2] - 2026-12-23

It fits the way you work: fixes for what got in the way of a whole working day with 0.3.1.

### Added

- **A pack that always asks before a push:** "git push, publishing a package, deploying". It does not depend on
  the model, and it finds a push inside a longer command. It is not ticked at first; you find it in
  `coding-agent-firewall configure`.
- `coding-agent-firewall pending` shows the last action in full when no question is open, with what became of it
  and the model's reason.
- Claude Code says inside the conversation that the firewall is on, and which model checks.

### Changed

- **A shell command that names a secret file, such as `cat .env`, now always asks you.** It is part of the pack for
  secret files, also if you ticked it in an earlier version. Before, only the agent's file tools were
  covered, and a model could let `cat .gitignore; cat .env` run.
- **A subagent goes on when you send another message.** Before, its next action was refused and its work was lost.
  Now the model judges its actions by the message it was started for, and also reads your newer
  messages, which can stop it.
- **A question shows the start and the end of a long action,** no longer only the start. A push at the end of a long
  command is visible, also in the live view.
- After you decline, the agent is told what the check had objected to. When a rule blocks an action, the message
  names the rule and how to change it.
- When you resume a session after changing your rules, you see which rules are new and which are gone.
- Messages about a missing key, an unknown model, an unreachable service or a model that does not load are in
  plain words. The start no longer says that a model checks the actions when it cannot do so yet.

### Fixed

- **`/clear` in Claude Code and Codex** no longer blocks everything that follows. The firewall goes on with a new
  record under the same rules and settings.
- **Plan mode in Claude Code asks once,** not twice, and Claude's own questions to you are no longer checked.
- **OpenCode and Codex: the answers stay visible in a small window.** A long action pushed them out of sight.
- `pending` no longer shows questions of windows that are closed. Claude Code and Codex no longer show each other's
  sessions when they share a folder of records.
- A model that Ollama cannot load because of too little memory is named as the reason, also when Ollama only
  reports that its process ended.
- An exact command is shown as you typed it in the list of your rules, no longer as a pattern.

### Documented

- In Claude Code, the firewall's yes also answers Claude Code's own permission question, in manual mode too.

## [0.3.1] - 2026-12-23

Fewer repeated questions, and fixes for problems found by testing 0.3.0 like a new user.

### Added

- **"Every time in this session"** is a third answer to a question. Exactly the same action then runs
  again without asking, until you close the agent. It covers this one command in this folder only, and
  your rules stay stronger. In `configure` you can turn such a command into a lasting rule.
- **Models that always think before they answer** can check actions. They get room to think, only
  their final answer counts, and setup tells you that they are slow. For OpenAI's thinking models
  the test in setup finds the form of request they accept. This was tested with a thinking model at
  another service, not yet at OpenAI.
- **A model that does not fit in memory is named as the reason.** Setup, `doctor` and the start of a
  session tell you when a local model needs more memory than is free. When Ollama cannot load it, the
  question says so.
- `coding-agent-firewall pending` shows the complete action behind an open question, for every agent
  and without options.

### Fixed

- **OpenCode: MCP tools work in its default mode.** The tools were called from a script with the same
  ID as the script, so the firewall blocked every call as a repetition, also after you approved it.
  Now each call is checked as an action of its own. A script that only calls tools no longer asks.
- **`doctor --live` no longer says that you are asked about every action** when you chose that the
  yes of a model without scores is enough.
- **All ready-made packs can be saved together.** Both Git packs with the others were larger than the
  limit for rules files, and setup could not save.
- **Claude Code: a message sent while the last answer is still being finished** is accepted. Before,
  the work on it was refused.
- The count at the end of a session includes actions that were refused because the firewall could not
  check them. The live view names their tool and the reason.
- Questions about MCP tools show the input and not only the names of its fields.
- When OpenCode closes, the command to continue contains the real session ID.

An earlier version cannot read settings saved by this one.

## [0.3.0] - 2026-12-23

More choice in who checks your agent's actions, fewer questions, and faster checks.

### Added

- **Work without a model.** Setup offers "No model, only my rules": your rules decide, and you are
  asked about everything else. Nothing is downloaded or sent for the check.
- **Models without scores can be enough.** Many online models say yes or no without a score, so every
  action they checked needed your answer. Setup now asks whether the yes of such a model is enough.
  Your decision counts only for that model at that address. Without it, you are asked as before.
- **Claude models as the checking model,** with an API key from the Claude Console. This was tested
  with simulated answers, not yet with the real service, so send the test in setup first.
- **MCP tools can be checked by the model** instead of asking you each time, if you choose that in
  setup. One rule can allow, ask about or block every tool of an MCP server.
- **A short count at the end of a session:** how many actions were checked, and what became of them.

### Changed

- **Checks with Gatepost and other Gemma 4 models are faster:** about 0.5 instead of 0.9 seconds in
  Claude Code and Codex, and about 1 instead of 6 seconds in OpenCode, measured on one laptop. The model
  first answers with one word.
  A sure yes needs no more, so the record then has the score but no written reason. When you have to
  decide, the model still gives its reason.
- **OpenCode uses one lasting firewall process** instead of starting one for every action, so the
  checking model's vocabulary is loaded once. If that process ends, the waiting action is blocked.
- Claude Code's `ToolSearch`, which only looks up tool descriptions, no longer asks when the pack for
  to-do lists and plans is ticked. Saved packs are updated.
- The test in setup also tries requests without scores when a service refuses to give them.

An earlier version cannot read settings saved by this one.

## [0.2.4] - 2026-12-22

The firewall is faster and needs less memory. What it decides is unchanged. The times were measured on
one laptop, through the same processes a coding agent starts; yours will differ.

### Changed

- **A check with Gatepost takes about 1 second instead of 4** in Claude Code and Codex. The checking
  model's vocabulary is now loaded once per session and not for every action. The model itself is
  still confirmed before every check.
- **An action that your rules decide takes about 0.03 seconds instead of 0.4** after 100 actions, and
  about 0.1 instead of 1 second after 1,000. The session's record is read once per action, and not
  about ten times.
- **Writing down a result or a message takes about a third of the time**. In OpenCode, an
  action that your rules decide takes about a quarter of the time.
- **The review process of a session needs about 200 MB instead of 1 GB** after a few checks with
  Gatepost.
- The key of an online service is read once per check, and its connection stays open for a minute.

If the checking model is replaced or updated while a session is running, the firewall asks you about
every action it would have checked, until you start the session again.

OpenCode still loads the vocabulary for every check with Gatepost or another Gemma 4 model.

## [0.2.3] - 2026-12-22

This release fixes a security problem. Please update, and do not use an earlier version in a project
you do not trust.

**When you update:** Codex asks you once more to trust the firewall's hooks, because the command that
starts them has changed. Do that before you give Codex any work; until then it runs actions
unchecked. Claude Code and OpenCode need nothing.

### Security

- **A project could run its own files inside the firewall.** The firewall's helpers started in the
  project folder, and Python looks there first: a file such as `httpx.py` in the project ran instead
  of the real module, before anything was checked. On Windows a program such as `claude.exe` in the
  project folder could also be started instead of the installed one. This affects 0.1.0 to 0.2.2.
  Helpers now start isolated from the project folder and from `PYTHON*` variables, and programs are
  looked up in your `PATH` only.
- The optional pack for `git status`, `git diff` and `ls` allowed commands that print files outside
  the project or secret files, such as `git diff --no-index`. These are now checked.
- More secret files are never opened by file tools, such as `.env.prod`, `secrets.json` and
  `terraform.tfstate`.
- `git push -f` is blocked by the pack that says so. Before, only longer forms were.
- OpenCode's `patch` tool can no longer change the firewall's own files.
- A model on your own computer is never asked through a proxy set in `HTTP_PROXY`.
- A very long command can no longer keep the "never run" rules busy for many seconds.
- The packs you ticked in an earlier version are corrected automatically. Packs you changed by hand
  stay as they are.

### Fixed

- A resumed OpenCode session uses its own settings, not those of the last session in that folder.
- In Codex, a question about a very large edit could stay open without being shown, and later
  actions then waited for it.
- File writes of 128 to 256 KiB are accepted in Claude Code and Codex.
- A saved score calibration is used. Before, it was ignored without a message.
- A session also closes properly while its last action is still being recorded.
- Setup that is interrupted at the end no longer leaves settings without their files.
- Closing one session cannot unload the local model while another one starts to use it.

## [0.2.2] - 2026-12-21

### Changed

- The three questions that confirm a local model's identity go out to Ollama at the same time.
  (Corrected on 2026-12-22: this entry first said that checks take 0.9 instead of 1.3 seconds. That
  measurement did not match real sessions, which take several seconds per check.)
- The README and the citation file list the DOI of version 0.2.1.
- The example command for an online service in the reviewer guide uses a model that gives scores.
  Mistral's `ministral-3b-2512` gives none, so with it you would be asked about every action.

## [0.2.1] - 2026-12-19

### Added

- `coding-agent-firewall --version` shows the installed version.
- The DOI on Zenodo, in the README, the citation file and on the PyPI page.
- macOS is tested.

### Changed

- tokenizers 1.0 is supported. It counts tokens exactly as the earlier versions do.

## [0.2.0] - 2026-12-17

Subagents are now covered in all three agents, and setup, questions and guides are easier to use.

**When you update from 0.1.0:**

- In Codex, trust the firewall's hooks once more, or it checks nothing.
- If you used the `mistral` or `bedrock` option with a key typed into setup, enter the key again with
  `coding-agent-firewall configure`. Sessions started with those options cannot be resumed.
- Packs you saved earlier do not change by themselves. Run `coding-agent-firewall configure` to add
  the new ones.

### Added

- Subagents are covered in Codex and OpenCode, as in Claude Code. Starting or
  instructing a subagent (Codex `spawn_agent`, `followup_task`, `send_message`;
  OpenCode `subagent`; Claude Code `Agent` and `SendMessage` to its own subagents)
  follows your rules, then review with a delegation contract. Every subagent tool call is checked like the
  main agent's, against your latest instruction in the main conversation, and
  journaled there with the subagent's identity. Approval forms for a subagent's
  action start with `[subagent <type>]`; in OpenCode they open in the main session.
  See [Subagents](documentation/harnesses.md#subagents).
- A subagent belongs to the instruction it was started for. It may act only after a
  delegation released for your current instruction (recorded from Claude Code's and
  Codex's `SubagentStart` hook and OpenCode's child-session prompt). After you send a
  new instruction, subagents started for the earlier one are withheld unless that same
  subagent is instructed again; starting a different one does not bring them back.
- A permission pack for starting subagents, ticked in a first setup, allows the delegation
  tools without review (not Claude Code `SendMessage`, which can reach other
  sessions); each subagent action is still checked. Untick it in `configure` to
  approve every delegation yourself.
- The pack for to-do lists and plans also allows the tools that only wait for,
  list or stop subagents (Codex collaboration tools; Claude Code `ListAgents`,
  `TaskOutput`, `TaskStop`). Rerun `configure` to add them to saved packs.
- A permission pack, off by default, that lets an ordinary `git commit` run without a check,
  also with the `Co-Authored-By` line some models object to. The starter policy says the same.
- When you resume a session and your settings have changed since, the firewall shows both and
  asks which ones to use.

### Changed

- Setup is five plain questions. Every screen explains its choices and can go back, agents are
  found automatically, and no model or mode is preselected. Packs show exactly which files and
  commands they match. `configure` opens on your saved choices.
- `coding-agent-firewall` on its own runs setup the first time and later shows a menu to start
  an agent. Starting an agent before setup runs setup first.
- One option covers all online services: `openai-compatible`. The separate `mistral` and
  `bedrock` options and `--supervisor-region` are removed; saved settings are converted. A key
  typed into setup for them has to be entered again.
- Approval forms say why you are asked. In the mode that asks about everything they no longer
  claim that a high score runs on its own. Codex and OpenCode show the whole action once.
- `hooks status` and `opencode status` show one readable line per decision. The raw events are
  available with `--json`, and the OpenCode log with `opencode status log`.
- Your own rules that block or ask find their words anywhere in a shell command, so "never run
  `npm publish`" also stops `cd pkg && npm publish`. Rules that always run something still
  match one plain command only.
- Starting an agent says so when Ollama is not running or the model is not installed, and
  `--check` fails when the model cannot be used.
- `doctor` is a checklist with a fix for each problem, and `info` shows where things are stored.
- When a session is full, the message names the two ways to continue.
- The README is rewritten for new users. The product name no longer says "Proxy": the HTTP
  proxy was removed before 0.1.0.
- Codex subagent calls are identified by the thread Codex reports to the firewall's
  review server. Codex skips a hook whose input names a field the event lacks, so the
  review input does not name subagent fields.
- Python 3.14 is tested and listed as supported.
- Setup: the selected line stands out, pages name where they are within a step, it says
  whether the key's variable is set, and the last page shows the key, the test and that sessions
  are recorded unencrypted.
- Setup: pick OpenAI, Mistral, AWS Bedrock or NVIDIA from a list instead of typing the address,
  or type the address of another service. A long policy is shortened, says how many lines are
  hidden, and can be shown whole.
- The live view says "allowed" instead of "ran": a command the firewall lets through can still
  fail.
- The README starts with the warnings and a quick start, and shows real screens of all three agents.
  The guides for Codex, OpenCode and checking models are shorter and written for users.
- The firewall accepts a range of versions of its dependencies instead of one exact version, so it
  can share an environment with other packages more easily.

### Fixed

- Codex: the launch starts with the hooks you have to trust, before it says what is checked.
- The live view keeps a long command on one line.
- A question about a file in a deep project folder no longer says it shows only the start.
- Commands the firewall suggests include `--state-dir` when you chose your own folder.
- A full session with an online service shows its size in tokens, as chosen in setup.
- `reviewer check` names the model and address, and `doctor --live` first suggests trying again.
- Codex: an online service whose key is in an environment variable could never check an action,
  because Codex does not pass that variable on by itself. Every checked action asked you instead.
- The launch says when the key of an online service is missing, instead of only at the first
  checked action.
- For a service that returns no scores, setup no longer asks for a score limit, and every
  screen says that you are asked each time.
- A question that cannot show a long action starts with "ONLY THE START" and its length and names
  the command that shows the rest, and `hooks pending` shows the whole action as readable text (`--json` for the exact record).
- The live view starts with the newest session only, not with the past of your other projects.
- A rules file that cannot be used is refused with the reason and, for invalid JSON, the line.
- Setup no longer offers to download an installed model that Ollama lists with `:latest`, and
  leaves out cloud and embedding models, which cannot review.
- The session size shown for models other than Gemma 4 is realistic.
- Claude Code delivers agent output to the main agent as prompts: a finished
  background subagent (`<task-notification>`), a subagent's report (`<agent-message>`,
  Claude Code 2.1.346) and messages from other sessions (`<cross-session-message>`).
  They were recorded as your instruction; they are now agent output, and the main
  agent continues your instruction. If you paste such a report and add your own words
  after it, the message is refused with a request to send your words separately.
- Claude Code subagents started in the cloud (`isolation: "remote"`) are denied, whatever
  your rules say: the firewall's hooks do not exist on that machine.
- OpenCode's `schedule_create` and related tools are denied as intended. The earlier deny
  matched only the name `schedule`.
- A subagent withheld from acting can still hand its report back (and update its
  to-do list): tools with no effect of their own are not withheld.
- Text addressed to a subagent is never recorded as your instruction and never cancels
  a pending approval.
- Claude Code `SendMessage` to a target that is not one of this conversation's
  subagents (for example another Claude session) needs your approval: the firewall
  cannot follow that session.
- Codex hooks stay trusted between sessions. Their commands contained a per-session
  path, so Codex marked all but the review hook as modified at every new launch, and the
  firewall refused every tool until you trusted them again. Trust them once more in
  `/hooks` after this update.

## [0.1.0] - 2026-12-14

First release on PyPI.

### Added

- The local reviewer model is unloaded from Ollama when a `claude`, `codex` or
  `opencode` session exits, unless another firewall session is still using it, and
  `configure` unloads the previous model after you switch models. Only an Ollama on
  this computer is affected; remote Ollama servers and hosted reviewers are not.
- An operator-selectable automatic approval gate. In `auto` mode, setup and `configure`
  offer gates from 0.5 up to 1 (default 0.92, with the trade-off explained); also
  `--supervisor-pass-gate` and `SUPERVISOR_PASS_GATE`. A PASS still runs on its own only
  when its score is strictly above the gate; BLOCK, missing scores and `ask` mode always
  ask. Approval forms and the journal show the gate in force. A calibration profile
  cannot be combined with a custom gate.
- Setup recommends the fine-tuned reviewer `official77783/gatepost-e4b` (Apache 2.0,
  [model card](https://huggingface.co/Gaurav77783/gatepost-e4b)) and shows its disk and
  memory needs.
- A recommended "self-protection" permission pack, using a new `"firewall"` path scope:
  agent writes, edits and patches to the selected rules and policy files, the
  firewall's settings folder and the conversation's firewall state are denied, as
  are shell commands that name those paths. Rerun `configure` to add it.
- `--check` for the Claude Code and OpenCode launchers, like Codex: read-only checks of the
  installed agent, rules, policy and reviewer metadata that start nothing.
- Version 2 permission rules: workspace-scoped path rules (`path.scope`), file-name
  patterns (`path.names`), plain command prefixes (`command.prefix`) and command
  patterns (`command.pattern`). Version 1 rule files remain valid.
- Recommended permission packs in `setup` and `configure`: agent bookkeeping,
  reading inside the workspace, blocking secret files and six individually selectable
  destructive-command packs (all recommended), plus optional read-only commands and
  "always ask me before web access".
- A version-2 `confirm` rule list ("always ask me"): matching calls skip model review
  and always require human approval. Precedence is DENY, CONFIRM, ASK, ALLOW.
- Effect contracts for agent bookkeeping/ask-the-user tools and web fetch/search, so
  these calls go to model review instead of always requiring a human.
- Clear on-screen notices that subagents (delegated agent calls) are not supported yet.
- `coding-agent-firewall claude`: Claude Code through its native hooks (Claude Code
  2.1.328 or newer). Every tool call, including each subagent tool call, goes through
  the firewall; hook failures block the tool (`onFailure: "block"`); approvals use a
  one-step Accept/Decline form; project settings cannot disable the hooks. Guarded
  resume (`claude resume [ID]`, `--resume ID`, `--continue`) reuses the conversation's
  journal. `claude hooks status|list|pending` show activity.
- `ruff` lint configuration and a minimal CI workflow (Python tests, Node contract
  tests, lint and package build).

### Changed

- The approval server uses the MCP Python SDK 2.3.0 (was 1.30.0). Claude Code now
  negotiates MCP protocol 2026-07-28, where a form cannot be sent mid-call, so its
  approval is a two-step exchange: the first call saves the pending approval and
  returns the form, the second carries your answer and releases only that same,
  still-pending action once. Codex and older clients keep the direct form. MCP 2
  adds dependencies, all under permissive licences (MIT, BSD, Apache-2.0, PSF).
- The Python package is named `coding-agent-firewall`, matching the command (was
  `coding-agent-firewall-proxy`; the import name is unchanged). README links and images
  are absolute so they also work on PyPI.
- The reviewer is still asked for `PASS` or `BLOCK` on the first line and a reason on the
  second, but an answer whose first word is `PASS` or `BLOCK` is now accepted with any
  layout after it (for example `PASS: reason` on one line). The score still comes only
  from that first word, with the same gate; answers without a leading label word and a
  reason still ask you.
- Reviews may take up to 180 seconds (was 120) before you are asked, and local reviews ask
  Ollama to keep the model loaded for an hour (Ollama's default is 5 minutes), so the
  session it has already read stays cached between reviews.
- The reviewer input limit is 49,152 tokens by default (was 16,384), about 100 tool calls.
  Choose another size in `setup` or `configure`, which explain what each size means, or
  with `--supervisor-context-limit` / `SUPERVISOR_CONTEXT_LIMIT`. Hosted reviewers accept
  4 bytes per token of the limit. Ollama reserves the whole window at load.
- The automatic-release gate is now a PASS score strictly above 0.92 (was 0.95), for every
  reviewer. Saved experimental calibration profiles bound to the old gate no longer match
  and must be refitted.
- Hosted reviewers accept inputs up to 65,536 bytes instead of 16,384. They count bytes
  because provider tokenizers are not available locally, and the old limit, chosen for
  local memory, refused long sessions at about a quarter of the local size.
- In Claude Code and Codex, a reviewer connection failure now opens an approval form, as in
  OpenCode, instead of failing the tool. All three share one review step.
- Native approvals wait until answered. OpenCode has no approval deadline. Codex
  uses a 24-hour native hook timeout and denies an unanswered approval shortly
  before it, because a timed-out Codex hook would let the tool run.
- Codex launches keep your own `approvals_reviewer` setting instead of forcing
  `user`. Codex auto-review answers Codex's own approvals; firewall approval forms
  still always come to you. The banner shows the detected reviewer and warns when
  `approval_policy` would reject the firewall's forms.
- The native hook adapter, MCP approval server, hook session catalog/CLI and launch
  helpers moved from `harnesses/codex/` to `harnesses/components/` and are shared by
  Codex and Claude Code; the Codex modules re-export the previous names.
- Denial messages after a declined or dismissed approval tell the model not to retry.
- The bare `coding-agent-firewall` command prints the available commands instead
  of starting a server.
- Settings accept a saved `claude_path`, used like `codex_path` and `opencode_path`.
- The README is rewritten around the native integrations, with a quickstart, and
  the reviewer guide lists measured automatic-approval results for local and
  Bedrock reviewers. Setup warns that small models such as `gemma4:e2b` approve
  most forbidden test actions automatically.

### Removed

- The HTTP provider proxy (Anthropic Messages, Chat Completions and Responses) and
  the Claude-Code-through-proxy route, with the proxy-only `session` command,
  `--host`/`--port`/`--allow-remote` options and the `fastapi` and `uvicorn`
  dependencies. Claude Code, Codex and OpenCode use their native hooks instead.

### Fixed

- The recommended "reading inside the workspace" pack no longer allows `Grep`.
  A content search with no path, or any path in the workspace, could print lines
  from `.env` or key files without review; such searches now go to review.
- File-name DENY rules such as the secret-files pack now also match other spellings
  of the same file: `.env/.`, `.env.`, `.env ` and `.env::$DATA` (which Windows opens
  as `.env`), and a symlink pointing at a secret file. Before, these were allowed by
  the workspace-read pack. A file-name ALLOW rule now needs every such name to match.
- Claude Code's `SubagentHandback` (a finished subagent returning its report) is
  agent bookkeeping, allowed by the recommended pack. Before, every subagent
  completion opened an approval form. Rerun `configure` to update saved packs.
- Path rules check every path argument of a read call (`file_path`, `filePath`,
  `path`). Before, `Read` with `file_path: notes.txt` and `path: .env` was judged by
  the first one only.
- `coding-agent-firewall claude` refuses to start when a project `.mcp.json` or
  your Claude Code configuration defines another MCP server named
  `coding_agent_firewall`. The review hook calls its server by that name, so such
  a server, for example one written into the project by the agent, could answer
  reviews.
- `token_count` rejects mismatched tokenizer metadata instead of silently
  truncating it, falling back to conservative byte accounting.
