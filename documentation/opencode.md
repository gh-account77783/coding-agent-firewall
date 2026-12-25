# OpenCode

`coding-agent-firewall opencode` starts OpenCode 2.x with the firewall attached as an OpenCode
plugin. Your providers, logins (`/connect`) and model stay in OpenCode, and the firewall does not
see the traffic to them.

```shell
coding-agent-firewall opencode                     # start in the current folder
coding-agent-firewall opencode resume ID           # continue a session
coding-agent-firewall opencode status --watch      # every decision, in a second terminal
coding-agent-firewall opencode --check             # check the setup; starts nothing
coding-agent-firewall opencode -- mini             # OpenCode's simpler interface
coding-agent-firewall opencode -- run "QUESTION"   # one task without a screen
```

With `run` there is nobody to ask, so an action that needs your answer does not run.

## Install OpenCode 2

If you have OpenCode 2, there is nothing to install. Version 1, the npm package `opencode-ai`,
does not work: its plugins are different.

```shell
coding-agent-firewall opencode setup                        # install a separate copy; needs npm
coding-agent-firewall opencode setup --opencode-path PATH   # or use a copy you have
```

The first line installs OpenCode 2.2.5 into the firewall's own folder. Your global OpenCode is
not changed. The firewall remembers which copy to use; `--opencode-path` at a later start selects
another one.

## When it asks you

The question opens in OpenCode. It shows the action, what the model thinks and why you are asked.
The question is made for the size of your window. Of a long action you see the start and the end. If you make the window
smaller while a question is open, answers can still slip out of sight, so make it larger again before you choose.

- **Show the whole action** appears when something is left out, also when it is only the end of the model's reason. It
  shows the model's whole reason and the whole action in parts. Enter goes to the next part; you can deny or approve from
  every part. `coding-agent-firewall pending` in another terminal shows the same.
- **Approve once** runs this exact action one time.
- **Approve every time in this session** also runs exactly the same action again without asking,
  until you close OpenCode. See
  [Allowing an action for the session](../RUNTIME.md#allowing-an-action-for-the-session). It is not
  offered for file changes and subagents, and only when the question shows the whole action.
- **Deny** or Esc blocks it. The agent is told that you said no, what the check had objected to, and not to
  retry.
- Typing "yes" in the chat does nothing.

The question waits until you answer, and other actions wait behind it. An answer counts only for
the action you saw. It is withdrawn when you send a new instruction or change your policy or
rules.

OpenCode's own permission questions stay separate. Choosing "Always" there does not answer the
firewall.

## What is checked

Every tool call before it runs, also from [subagents](harnesses.md#subagents). Use OpenCode's own
tool names in your rules, such as `shell`, `read` and `edit`. Actions are checked one at a time:
an earlier action may already have run when a later one is blocked.

- Tools the firewall does not know ask you, unless you have a rule for them. For tools from MCP
  servers you can [let the model decide](reviewers.md#tools-from-mcp-servers).
- **Code Mode.** OpenCode calls most MCP tools from a small script, which it runs with its `execute`
  tool. Each tool the script calls is checked as an action of its own, under its own name, such as
  `github_create_issue`. A script that only calls tools therefore runs without a question; the live
  view shows it as "every tool it calls is checked". A script that uses `fetch` or anything else that
  could reach out by itself is checked like other actions. A rule for `execute` comes before both.
- The tools `opencode`, `schedule`, `schedule_*` and `task` are always blocked. They start work
  the firewall cannot follow.
- Other OpenCode plugins run with the same rights as the firewall's. Install only plugins you
  trust.

Before your session starts, the firewall checks that its plugin loads. If not, OpenCode does not start. Then the
plugin has to confirm once more from the session itself, normally within two seconds:

- If the plugin fails there, or OpenCode works in another folder than the one that was checked, it blocks every action.
- If no confirmation comes, the firewall closes OpenCode and says so. With `run`, OpenCode begins to work at once, so an
  action may run unchecked in the first seconds before that.

One firewall process answers all events of an OpenCode server. If it ends, the action that is waiting
for it is blocked, and the next event starts a new one.

## Resuming

The firewall prints the command to continue when you close OpenCode:
`coding-agent-firewall opencode resume ID`. Run it in the same project folder. It keeps the settings it was
last started with, also when you used others for another session in this folder.

You can also continue a session that was started without the firewall. The firewall knows nothing
about its earlier actions, so send a new instruction first.

## Limits

- Only one firewall session at a time in each project folder.
- `--continue`, `--fork`, `--server` and `--auto` are refused. Run other OpenCode commands the
  normal way.

## Tested with

OpenCode 2.2.5 on Windows. Other 2.x versions work if they accept the plugin. The firewall builds
on OpenCode's [plugins](https://opencode.ai/v2/docs/build/plugins/server/),
[terminal plugins](https://opencode.ai/v2/docs/build/plugins/cli/) and
[permissions](https://opencode.ai/v2/docs/permissions/).

`coding-agent-firewall opencode status log`, run in the project folder, prints a technical log
for bug reports. It contains no commands or prompts.
