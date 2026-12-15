# Guided configuration

After installing the Python package, run the full setup in an interactive terminal.

```powershell
coding-agent-firewall setup
```

Each setup reviews these choices in order.

Numbered screens show progress. Menus explain arrow keys and Enter; the highlighted
choice is selected with Enter. Yes/No confirmations use the same controls. Harness
selection also uses Space to toggle choices. Text prompts explicitly say when
Enter keeps a displayed value. Ctrl+C cancels before saving.
Text entry is used for custom values such as endpoints, model IDs and file paths.

1. Use arrow keys to move between `claude`, `codex` and `opencode`, Space to toggle each harness, then Enter to continue. Executable discovery is the default; select a custom path for installations outside PATH.
2. Select a local Ollama reviewer or a supported hosted provider. Explicitly choose the model; for Ollama, setup lists `official77783/gatepost-e4b`, the fine-tuned firewall reviewer, first as Recommended, with its disk and memory needs. Local discovery lists downloaded models without loading them. An optional download asks for consent and may require several GB of disk and network capacity. Hosted setup asks for the endpoint, model, response format and provider-specific region where needed.
3. Preview the starter `policy.md`, edit a temporary draft in your editor, or select an existing policy file.
4. Review standing permissions. The initial ALLOW, ASK and DENY lists are empty. The editor can add, edit, remove and try rules against a sample action without executing it.
5. Choose `ask` or `auto` for reviewed actions. `ask` requires human confirmation after model review. `auto` permits PASS strictly above the automatic approval gate, chosen next (default 0.92; a lower gate asks less and risks more) when an actual response supplies usable comparable label probabilities. Missing data requires confirmation; unevaluated models or unfamiliar runtime versions alone do not disable automation. BLOCK and uncertain results request confirmation.
6. Choose the reviewer context limit: how much of a session the reviewer can read. The default, 48K tokens, holds about 100 tool calls and needs about 4 GB of GPU memory for a Gemma 4 E4B reviewer. Setup shows what each size means; when a session no longer fits, guarded work stops and you start a new session.
7. Preview the complete configuration, including active environment overrides. Select `Save configuration`, revisit any earlier screen through `Change ...`, or cancel. Unsaved policy and permission drafts survive revisiting screens. An invalid path, JSON value or endpoint offers `Retry this step` without discarding earlier completed screens.

Standing ALLOW rules skip model review and grant permission regardless of the current task. Deterministic DENY rules withhold the action and cannot be overridden through chat. ASK routes to review. CONFIRM ("always ask me") skips model review and always asks you. Matching precedence is DENY, then CONFIRM, then ASK, then ALLOW. A whole-tool rule covers every call to that exact tool. Rules can also match workspace paths, file names, plain command prefixes and command patterns ([syntax](../RUNTIME.md#version-2-rules-paths-file-names-and-commands)); argument constraints support exact `equals` and `one_of` values. Tool identities can differ between harnesses, so review each rule's exact name and arguments.

The Permissions step first recommends permission packs, pre-selected on first setup and showing your current choice on configure:

| Pack | Default | Effect |
| --- | --- | --- |
| Start and instruct subagents | Recommended | Allow Claude Code `Agent`/`Task`, Codex `spawn_agent`, `followup_task`, `send_message`, `send_input` and `resume_agent`, and OpenCode `subagent` without review. Every tool call a subagent makes is still checked. Claude Code `SendMessage` stays with review because it can reach other sessions, and subagents in the cloud are always denied. |
| Agent bookkeeping | Recommended | Allow to-do/plan tools (`TodoWrite`, `todowrite`, `todoread`, `update_plan`), Claude Code's `SubagentHandback`, which returns a subagent's report, and the tools that only wait for, list or stop subagents (Codex collaboration tools; Claude Code `ListAgents`, `TaskOutput`, `TaskStop`, which also stops the session's background tasks). Starting or instructing a subagent is the separate pack above. |
| Reading inside the workspace | Recommended | Allow `Read`, `Glob`, `list`, `view_image` when every target is inside the workspace. `Grep` content searches still go to review, because their results can include lines from secret files. |
| Block secret files | Recommended | Deny file-tool reads of `.env` files, private keys and credential files. |
| Protect the firewall | Recommended | Deny agent writes, edits and patches to your rules and policy files, the firewall's settings folder and the conversation's firewall state, and shell commands that name those paths. Edit them yourself. |
| Block recursive force delete | Recommended | Deny `rm` with recursive and force flags, `rm --no-preserve-root`. |
| Block history-destroying git | Recommended | Deny `git reset --hard`, `git push --force`/`-f`, `git clean -f`. |
| Block PowerShell force delete | Recommended | Deny `Remove-Item -Recurse -Force`. |
| Block disk formatting | Recommended | Deny `format X:`, `diskpart`, `mkfs`, `dd of=/dev/...`. |
| Block SQL DROP | Recommended | Deny `DROP TABLE`/`DATABASE`/`SCHEMA` in commands. |
| Block download piped into a shell | Recommended | Deny `curl ... \| sh`, `iwr ... \| iex` and similar. |
| Read-only commands | Off | Allow plain `git status`/`diff`/`log`, `ls`, `dir`, `pwd`; `--output` still goes to review. |
| Always ask me before web access | Off | Web fetch/search always need your approval instead of model review. |

Each destructive-command pack can be turned on or off on its own. Web fetch/search and ask-the-user tools are not allowed by a pack; they go to model review unless you choose the web pack above or add your own `confirm` rule. Packs never change rules you wrote yourself.

The Markdown policy guides the reviewer. For example, “Ask before publishing” gives the reviewer an instruction. A deterministic DENY rule for an exact publishing action prevents its release. The rule editor shows the stored JSON and can test sample matches. Version 2 rules also match file names, workspace paths and command patterns; see [rule syntax](../RUNTIME.md#version-2-rules-paths-file-names-and-commands).

## Reconfiguration

```powershell
coding-agent-firewall configure
```

This runs the entire wizard again, showing the saved choices. Press Enter to keep a displayed value. Switching reviewers preserves the policy and permissions and asks for the new model and credentials. Choosing an existing file uses that file as the source. Editing a policy draft or modifying rules saves a new managed file so the original remains available. Ctrl+C cancels before Save. A failed save rolls back newly generated files and a newly created credential entry. The previous settings remain usable.

Edit the active policy or permissions file directly for live changes. Pending approvals are revalidated against the changed policy. Relaunch for reviewer and approval-mode changes. Existing resumed conversations retain their recorded configuration; a fresh launch uses the saved defaults. Explicit launcher flags can override a resumed configuration.

## Credentials and saved files

Hosted review sends operator policy, retained history and exact tool arguments to the selected endpoint. Hosted setup requires confirmation of this choice.

Select an environment-variable name or enter a key with hidden input for the OS credential store. Secure storage uses `keyring==25.7.0` through its Windows, macOS, Secret Service or KWallet backend. Settings contain only a credential reference bound to the provider and endpoint. When an OS store is unavailable, choose an environment variable. An API key is never saved in `settings.json`.

Changing credentials creates a new entry. Previous entries are retained for existing conversations. Review and remove obsolete entries using your OS credential manager when they are no longer needed.

Setup prints the exact settings, policy and permissions paths. The default settings directory is `%LOCALAPPDATA%\CodingAgentFirewall\config` on Windows, `~/Library/Application Support/CodingAgentFirewall/config` on macOS and `$XDG_CONFIG_HOME/coding-agent-firewall` or `~/.config/coding-agent-firewall` on Linux. `CODING_AGENT_FIREWALL_CONFIG_DIR` selects a different operator-owned directory.

Resolution follows explicit launcher flags, saved conversation configuration, process environment, then saved user defaults. A fresh launch has no saved conversation configuration. Launchers do not load a coding workspace's `.env`.

## Diagnostics and launch

Run `coding-agent-firewall info` to see the settings directory, policy and permissions
paths, reviewer/model selection, approval behavior, credential storage method,
session locations and usage commands. It reads configuration and performs no
network requests, credential-store reads or model generation. It works before setup
and shows where settings will be saved. Use doctor to check actual availability.

```powershell
coding-agent-firewall doctor
```

Doctor shows effective settings, active environment overrides, policy/rule validity, reviewer metadata or credential availability, and selected harness checks. It performs no model generation. For an explicitly requested synthetic review, use `coding-agent-firewall doctor --live`. This can load a local model or incur hosted charges. These diagnostics do not qualify reviewer accuracy or verify native hook coverage.

Start the selected harness after setup.

```powershell
coding-agent-firewall codex
coding-agent-firewall opencode
```

Keep using the harness's existing login and coding-model configuration. OpenCode requires the supported executable described in its guide. Codex requires the supported CLI version and ChatGPT login described in its guide. For Claude Code, run `coding-agent-firewall claude` (Claude Code 2.1.328 or newer); see [Claude Code usage](claude-code.md).

See the [Codex guide](codex.md), [OpenCode guide](opencode.md), and [reviewer modes](reviewers.md). Windows credential storage and installed-package flows have been exercised. macOS/Linux credential integration still needs native platform validation.
