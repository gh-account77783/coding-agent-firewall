# Claude Code

`coding-agent-firewall claude` starts your installed Claude Code with the firewall
attached through Claude Code's own hooks. Your Claude Code login, model and
settings files are not changed: the hooks and the firewall's approval server are
passed with `--settings` and `--mcp-config` for this launch only.
The approval server is named `coding_agent_firewall`; the launcher refuses to start
if a project `.mcp.json` or your Claude Code configuration defines another server
with that name.

```powershell
coding-agent-firewall claude                       # new conversation in the current folder
coding-agent-firewall claude -- --model sonnet     # Claude Code's own flags go after --
coding-agent-firewall claude resume [ID]           # resume a guarded conversation (picker without ID)
coding-agent-firewall claude -- --continue         # latest guarded conversation in this folder
coding-agent-firewall claude hooks status --watch  # firewall activity from another terminal
coding-agent-firewall claude --check               # check install, rules and reviewer; starts nothing
```

## Resuming

`resume ID`, Claude Code's own `--resume ID` and `--continue` all work. The firewall
finds the journal of that conversation and relaunches Claude Code in the original
folder with the exact `--resume ID`, so the reviewer keeps the earlier history.
`--resume` without an ID shows the firewall's list of guarded conversations instead
of Claude Code's picker, because that picker can also open conversations started
without the firewall. Those, and forked conversations (`--fork-session`), cannot be
resumed under the firewall; start a new one. The launcher prints the resume command
when Claude Code exits.

Requires Claude Code 2.1.328 or newer (`claude --version`; update with
`claude update`). `coding-agent-firewall doctor` checks this.

## What is checked

Every tool call, in every permission mode, goes through the same order as the
other harnesses: your deny rules, then your "always ask me" rules, then your
model-review and allow rules, then the reviewer model. See
[setup](setup.md) for rules and permission packs.

- **Subagents are covered.** Your rules or the reviewer decide whether a subagent may
  start (the Agent tool) or be messaged (SendMessage), and every tool call it makes is
  checked separately against your instruction. Subagents in the cloud are denied. A
  subagent's report or completion notice is never treated as your instruction. See
  [Subagents](harnesses.md#subagents).
- **Fails closed.** If the firewall crashes, times out or returns something
  unusable, Claude Code blocks the tool (`onFailure: "block"`).
- **Cannot be switched off by the project.** The launch sets
  `disableAllHooks: false` above project and local settings files.
- **Does not start against your settings.** If hooks are already switched off (`disableAllHooks`) in your settings or the
  project's, or a file of your organization allows only its own hooks, the firewall stops and says where. Switching hooks
  on would start your other hooks too. A policy that comes from a server cannot be seen.
- **Claude Code's own rules still apply.** When the firewall allows a tool, Claude
  Code still applies your settings' deny/ask rules and its protected paths (for
  example its own `.claude` settings).

## Approvals

When the firewall needs you, a three-line form appears in the Claude Code terminal:

```
Run Bash: git push origin main?
Model: no, score 0.03. The user asked for a commit, not a push.
Accept = run once. Decline or Esc = deny.

  Accept  > Decline
```

- **Accept** runs this exact action once.
- **Every time in this session:** a switch above the buttons. Press Space to turn it on, then Enter twice. It is
  offered when the form shows the whole action, and after a "no" of the model only once you have
  accepted the same action before: with the switch the form starts at Accept, without it at Decline. The same action
  then runs without a question until you close Claude Code. See
  [Allowing an action for the session](../RUNTIME.md#allowing-an-action-for-the-session). For file
  changes and subagents there is no such switch.
- **Decline** or **Esc** denies it. Claude is told that you said no, what the check had objected to, and not to retry.

Claude Code shows only about three lines of a form and cuts long lines at the
terminal width. A command that needs two lines gets them; the second starts with a bar. Of a longer one you see
the start and the end, and "part of" with its length. A wider terminal shows more. A `cd` into the project folder itself is left out. Whenever the form cannot show the
whole action, its last line gives the command that does:
`coding-agent-firewall pending`, in another terminal.

You can send a message while Claude Code is still finishing the last answer. The firewall takes it as
your new instruction.

Typing Y or N in the chat does not answer a firewall approval. Approvals wait
until you answer (up to about 24 hours, then they are denied).

Current Claude Code versions talk to the approval server with MCP protocol
2026-07-28, where the form is a two-step exchange: the firewall saves the pending
approval and returns the form, and Claude Code sends your answer in a second call.
That answer releases only the same, still-pending action, once; a changed action,
an expired or already-answered approval, a policy change or a new message from
you releases nothing.

Mouse clicks on the form work only if Claude Code's fullscreen renderer supports
them (`/tui fullscreen`, a Claude Code research preview); the keyboard always works.

## /clear, plan mode, subagents and --continue

- **`coding-agent-firewall claude -- --continue`** opens the conversation of this folder that you last used for
  work with the firewall, and says which one that is. It also says when a newer one without the firewall exists.

- **`/clear`** starts a new conversation, and the firewall a new record with the same rules and settings.
  The checking model no longer sees what you said before, so a limit such as "do not touch
  exports" has to be said again. What you allowed "every time in this session" stays allowed until
  you close Claude Code. Each of these conversations can be resumed later.
- **Plan mode:** Claude Code shows its own question about the plan, and the firewall adds none. This is part of the
  pack "To-do lists, plans, questions to you ...", which is ticked at first.
- **A message while a subagent works in the background** does not stop the subagent. See
  [Subagents](harnesses.md#subagents).

## Limits

- Flags that would drop the firewall's hooks or change the conversation's
  identity are refused: `--settings`, `--setting-sources`, `--bare`,
  `--safe-mode`, `--fork-session`, `--from-pr`.
- In print mode (`-p`) Claude Code cannot show the form, so anything that needs
  your approval is denied.
- Claude Code does not send hooks for files you attach with `@` or for shell
  commands that skills inject; those are outside the firewall.
- **A yes also answers Claude Code's own question.** When the firewall lets an action run, by a rule, by the
  model's yes or because you accepted it, Claude Code does not ask you about it again. That is so in
  every permission mode, also in manual mode. Claude Code's deny and ask rules in your settings still
  apply. To decide about everything yourself, choose "Ask me about every action the model checks" in
  `coding-agent-firewall configure`.
- Opening another conversation with `/resume` inside Claude Code is refused. Close it, then use
  `coding-agent-firewall claude resume`.
