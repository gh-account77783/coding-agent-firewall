# Codex

`coding-agent-firewall codex` starts your installed Codex with the firewall attached through
Codex's own hooks. Your login, model, sandbox and settings file are not changed, and the
firewall does not see the traffic between Codex and OpenAI.

> [!WARNING]
> **Codex runs an action unchecked** if a firewall hook crashes, times out or returns something
> Codex cannot read, or if you have not trusted the hooks. This is how Codex treats hooks, and
> the firewall cannot change it. Keep Codex's own permissions and sandbox on.

```shell
coding-agent-firewall codex                        # new session in the current folder
coding-agent-firewall codex -- -m MODEL            # Codex's own options go after --
coding-agent-firewall codex resume [ID]            # continue a session (a list without ID)
coding-agent-firewall codex hooks status --watch   # every decision, in a second terminal
coding-agent-firewall codex --check                # check the setup; starts nothing
```

Sign in to Codex with ChatGPT first (`codex login`). Signing in with an API key is not supported
yet.

If Codex is not found, add `--codex-path PATH`. The path is the Codex program, or `codex.js` of
the official npm package.

## Trust the hooks first

The first time, Codex says "Hooks need review". **Trust all and continue** trusts every hook that is waiting, not only
the firewall's. If you or your project have hooks of your own, choose "Review hooks" and look at those first.

Codex remembers your answer until the hooks change, for example after an update of the firewall.
Then it asks again. If you missed the question, type `/hooks` in Codex. Until you trust the
hooks, nothing is checked.

## When it asks you

The question opens in the Codex terminal. It shows the action, what the model thinks and why you
are asked. The question is made for the size of your window. Of a long action you see the start and the end;
`coding-agent-firewall pending` in another terminal shows all of it.

- **Approve once** runs this exact action one time.
- **Approve every time in this session** also runs exactly the same action again without asking,
  until you close Codex. See
  [Allowing an action for the session](../RUNTIME.md#allowing-an-action-for-the-session). It is not
  offered for file changes and subagents, and only when the question shows the whole action.
- **Deny** or Esc blocks it. The agent is told that you said no, what the check had objected to, and not to
  retry.
- Typing "yes" in the chat does nothing.

To start over, use `/clear`: the firewall goes on with a new record under the same rules and settings. A
conversation opened with `/new` or `/resume` inside Codex is refused, because the firewall cannot tell it
from a Codex that something else has started.

An answer counts only for the action you saw. It is withdrawn when you send a new instruction,
interrupt Codex or change your policy or rules. Codex may keep showing such an old question;
close it with Esc.

A question waits for almost 24 hours, and is then denied. If Codex is not allowed to show
questions, for example because your approval setting is `never`, the action does not run.

**Codex's own permission questions stay separate.** A yes from the firewall does not give an
action access outside the sandbox or to the network. With `approvals_reviewer="auto_review"`,
Codex answers its own questions automatically, but never the firewall's.

**When the firewall does not start.** It stops with a message if you have switched hooks off in Codex
(`features.hooks = false`), because switching them on would start your other hooks too; if you have an MCP server named
`coding_agent_firewall`; or if a file of your organization allows only its own hooks. A policy that does not come from
such a file cannot be seen.

## What is checked

Every shell command, patch and other tool call that Codex reports to its hooks, also inside Code
Mode and from [subagents](harnesses.md#subagents). Shell commands appear as `Bash` and patches as
`apply_patch`, so use these names in your rules. Actions are checked one at a time: an earlier
action may already have run when a later one is blocked.

A command may run in any subfolder of the project; the question then starts with the folder, such as
`[in src] Run Bash: npm test?`. A command that would run outside of the folder you started in is refused.

Not checked:

- Text that Codex types into a program that is already running (`write_stdin`).
- Tools that run on OpenAI's servers. The firewall turns off Codex's web search for this reason.
- Changes that another hook you trust makes to an action after the check.

## Resuming

`coding-agent-firewall codex resume` lists your sessions, and `resume ID` continues one. The
firewall returns to the original folder, with the settings the session started with. If you have
changed yours since, it asks which ones to use.

`codex resume`, without `coding-agent-firewall` in front, continues **without** the firewall. A
session that was started without the firewall cannot be continued with it.

## Options that are refused

These would take Codex around the firewall: `--remote`, `--oss`, `--local-provider`, `--search`,
`--image`, `--worktree`, `--dangerously-bypass-hook-trust`, and `-c` settings that change the
model provider, the login, web search or the hooks. Other Codex commands, such as `codex login`
or `codex mcp`, are run the normal way.

## Tested with

Codex 0.166.0, 0.167.0, 0.172.0 and 0.177.4 on Windows. Other versions work if they have the
hooks and question forms the firewall needs; the start checks for the hooks.
