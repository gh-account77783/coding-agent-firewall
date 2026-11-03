# OpenCode first-pass integration

Use OpenCode **1.19.5** with its bundled `@ai-sdk/openai-compatible` provider.
OpenCode owns the agent loop, tools, sessions, permission prompts and execution.
The proxy reuses its common Chat Completions parser, rules, SQLite journal,
supervisor and saved approvals. No OpenCode source is vendored or forked.

This is a bounded primary-conversation profile. Delegation, automatic compaction,
attachments/imports, MCP, external plugins and concurrent conversations are outside
this first pass. Full TUI/distribution acceptance remains pending. Keep native
permissions enabled; they can independently refuse an action approved by the proxy.

## Install and configure

Install the Python package as described in the [README](../README.md). Install
OpenCode separately, pinned to 1.19.5; the CLI is not a Python runtime dependency.
For Windows x64, obtain the official
[release archive](https://github.com/anomalyco/opencode/releases/download/v1.19.5/opencode-windows-x64.zip).
Verify SHA256 before extracting/running:

```powershell
(Get-FileHash .\opencode-windows-x64.zip -Algorithm SHA256).Hash
```

Expected: `09a6e693157f0887e504f2cf4357a8cbddc5ead5d0dffb9a269dcc47c48640f5`.
Keep downloaded binaries outside versioned source. The upstream
[OpenCode v1.19.5 repository](https://github.com/anomalyco/opencode/tree/v1.19.5)
is MIT licensed; retain upstream notices with any separately redistributed CLI.
This project does not redistribute it or install the SDK/plugin packages.

Copy [the configuration example](../config/harnesses/opencode.example.json) to a
private working file. Set the **real** coding-model ID in `model`, `small_model`
and `provider.firewall.models`. Model IDs influence OpenCode's tool inventory.
The example uses a coding upstream named `gemma4:31b-cloud`, separate from the
local `gemma4:e4b` supervisor. Configure `UPSTREAM_OPENAI_URL` in the proxy's `.env`
for that upstream. The example's API key is a placeholder for local keyless use;
keep real credentials out of JSON committed to Git.

For an isolated trial, use a disposable project and set these in its OpenCode
terminal before launching. Replace the configuration path with your private copy.
Do not overwrite an existing user's OpenCode configuration:

```powershell
$env:OPENCODE_CONFIG = (Resolve-Path .\opencode.json).Path
$env:OPENCODE_CONFIG_DIR = "$PWD\.opencode-local\config"
$env:XDG_CONFIG_HOME = "$PWD\.opencode-local\xdg-config"
$env:XDG_DATA_HOME = "$PWD\.opencode-local\xdg-data"
$env:XDG_CACHE_HOME = "$PWD\.opencode-local\xdg-cache"
$env:XDG_STATE_HOME = "$PWD\.opencode-local\xdg-state"
$env:OPENCODE_DISABLE_AUTOUPDATE = "1"
$env:OPENCODE_DISABLE_PROJECT_CONFIG = "1"
$env:OPENCODE_DISABLE_CLAUDE_CODE = "1"
$env:OPENCODE_DISABLE_DEFAULT_PLUGINS = "1"
$env:OPENCODE_DISABLE_LSP_DOWNLOAD = "1"
```

`OPENCODE_CONFIG` alone does not isolate merged global/project settings. Review
native permissions and effective configuration. Empty `mcp`/`plugin` fields do
not erase inherited entries by themselves. The proxy does not sandbox the CLI.

## Run and continue

In the activated Python environment, create a firewall session and start the
proxy with the same state directory:

```powershell
coding-agent-firewall session new opencode-01 --state-dir .firewall\opencode
coding-agent-firewall --state-dir .firewall\opencode --rules permissions.example.json --policy policy.example.md
```

Use the pinned `opencode` executable in the other terminal:

```powershell
opencode run --format json --title "Firewall trial" --model firewall/gemma4:31b-cloud "Read fixture.txt and report its contents. Do not modify anything."
```

JSON events contain a native `sessionID`. For every subsequent instruction,
including an approval answer, resume **that same native session**:

```powershell
opencode run --format json --session ses_REPLACE_ME --model firewall/gemma4:31b-cloud "Y"
```

Only send Y after reviewing a real saved firewall question. N cancels it.
Another instruction cancels the pending proposal. A deterministic DENY cannot
be overridden with Y. Default firewall rules are empty, so unmatched calls are
reviewed; unavailable/incompatible supervisors fall back to a human question.
Automatic model approval still requires the validated deployment profile in
[RUNTIME.md](../RUNTIME.md#validated-local-deployment).

The native root ID is bound in the journal on first accepted use. A different
root or a parent/child header is refused. Start a new **firewall session and native
session together** for a new conversation. Headers are routing hints under the
trusted-harness assumption, not authentication. Returned tools must exactly match
the declared names, before ALLOW or review, because OpenCode can repair mis-cased
tool names. Arguments and saved approvals use the common exact-action machinery.
