# Harness ownership

The package under `src/coding_agent_firewall_proxy/` has one rule matcher,
authoritative journal, compact-history projection, reviewer and token accountant.
Each native client integration has its own folder.

| Client | Owned under `harnesses/` | Active boundary |
| --- | --- | --- |
| Claude Code | `claude_code/` launcher and hook settings | Native tool hooks (fail closed, subagents covered) and one-step elicitation forms |
| Codex | `codex/` launcher and lifecycle hook overrides | Native tool hooks and standard elicitation forms; installed CLI/login stay native |
| OpenCode | `opencode/` launcher, server/TUI plugins and reviewer bridge | V2 native before-tool hooks (2.2.5 reference) and native question forms; full TUI by default, optional `mini` |
| Shared | `components/`: native hook adapter, MCP approval server, hook session catalog/CLI, launch helpers, text helpers and locks | Exact action contracts, rules, persistence, model review and token accounting |

No launcher intercepts subscription or coding-provider HTTP traffic. The earlier
HTTP provider proxy and the old Codex and OpenCode integrations were removed from
the repository; earlier versions remain in the Git history.

Compatibility exports retain one implementation. Native client quirks remain in
their client folder. The native adapters reuse `ReviewService`, `Policy`, `Store`,
the supervisor and common effect contracts; they do not copy the classifier.
Reviewer-specific Ollama capabilities live under `reviewers/`, alongside shared
parent-package services. Selected local/hosted reviewers reuse the
same rules, journal and human-approval paths; see [reviewer modes](reviewers.md).
OpenCode's verified V2 argument shapes are adapted only for effect lookup: native
identity and full arguments stay unchanged for rule matching, display and audit.

Use one supported conversation/launcher at a time within its configured scope.
Subagents are covered in all three agents; see [Subagents](#subagents) below.
The integrations gate individual tools and do not undo earlier sibling actions. Native permissions remain enabled. These are
trusted-harness integrations, not system-wide interception or verified execution.

## Subagents

A subagent is a helper agent that the main agent starts for part of a task. The
firewall treats it like this:

- **Starting or instructing a subagent is an ordinary action.** Rules apply first:
  the pack "Starting subagents", ticked at first, allows it (see below). Without
  that pack, the reviewer sees it as a delegation and judges whether that task fits
  what you asked, then you decide if needed.
- **Every tool call the subagent makes is checked like the main agent's.** Rules
  first, then the reviewer, then you. It is judged against **your** latest
  message in the main conversation (see the next point), never against the task text the main agent
  wrote for the subagent. It is recorded in the main conversation's journal with
  the subagent's identity.
- **A subagent belongs to the message it was started for.** It may act only if a
  delegation was released under that message. You can send another message while it works:
  it goes on, and each of its actions is judged by the message it was started for, with your
  newer messages beside it. If one of them stops or limits that work, the model should say no.
  From then on "always run" rules cover only its reading; everything else is checked. Small
  models such as Gatepost tend to say no once there is a newer message, so you are asked.
  To be certain that a subagent stops, stop it in the agent. When the main agent instructs
  that same subagent again, it belongs to the new message. (Codex can name a subagent by its task name, which its hooks
  do not link to an identity; there, instructing a subagent by task name re-admits the
  older ones too. Their actions are still checked.)
- **Agent messages are never your instructions.** This covers the task the main agent
  gives a subagent and, in Claude Code, a subagent's report, a background subagent's
  completion notice and messages from other sessions, which arrive as prompts. They
  never replace your instruction and never cancel a pending approval. If you paste
  such a report into Claude Code and add your own words after it, the message is
  refused: send your words separately. A withheld subagent can still hand its report
  back, but cannot stop other subagents or tasks.
- **Approval forms say who is asking**, for example
  `[subagent general-purpose] Run Bash: ...?`. In OpenCode the form opens in the main
  session you are looking at.

| Agent | Starts or instructs a subagent | Notes |
| --- | --- | --- |
| Claude Code | `Agent` (`Task`); `SendMessage` to a subagent this conversation started | A subagent in the cloud (`isolation: "remote"`) is always denied: these hooks do not exist on that machine. `SendMessage` to anything else, such as another Claude session, needs your approval: the firewall cannot follow that session. |
| Codex | `spawn_agent`, `followup_task`, `send_message` (and the older `send_input`, `resume_agent`) | Codex passes the instructions to a subagent encrypted, so the reviewer judges the task name and your instruction. Waiting for, listing or stopping subagents has no effect of its own. |
| OpenCode 2.x | `subagent` (`sessionID` continues an existing one) | The `opencode`, `schedule` and `schedule_*` tools and the older `task` tool are denied: they start work the firewall cannot follow or that was never verified. |

Two packs, both ticked in a first setup, cover subagents:
- **Starting subagents** allows the tools in the table (except Claude Code
  `SendMessage`) without review. The subagent's own actions are still checked.
  Untick it if you want to approve each delegation yourself.
- **To-do lists, plans, and waiting for or stopping subagents** allows the tools that only wait for, list or stop subagents
  and the session's background tasks.

Rerun `coding-agent-firewall configure` to add them to saved packs. Without the
first pack, starting a subagent goes to the reviewer like any other call.

See [Claude Code usage](claude-code.md), [Codex usage](codex.md), [OpenCode usage](opencode.md),
[how decisions work](../RUNTIME.md) and [security boundaries](../SECURITY.md).
