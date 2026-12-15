# Coding Agent Firewall Proxy

A tool-call firewall for AI coding agents. Before Claude Code, Codex or OpenCode
runs a tool (a shell command, a file write, a web fetch), the firewall checks it
against your rules, asks a reviewer model whether it fits what you asked for,
and asks **you** when it is not sure.

> [!WARNING]
> Experimental software, not a security boundary. It does not replace a sandbox,
> least-privilege credentials, backups or your coding agent's own permission
> prompts. Keep those enabled. It comes with no warranty (see [LICENSE](https://github.com/gh-account77783/coding-agent-firewall/blob/master/LICENSE)).

## Quickstart

You need Python 3.10+, one of the coding agents installed and logged in, and
[Ollama](https://ollama.com) for the default local reviewer.

```powershell
python -m pip install coding-agent-firewall
ollama pull official77783/gatepost-e4b
coding-agent-firewall setup
```

`pipx install coding-agent-firewall` or `uv tool install coding-agent-firewall`
also work and keep it in its own environment. For the latest unreleased code, install
`git+https://github.com/gh-account77783/coding-agent-firewall` instead.

`gatepost-e4b` is the reviewer model setup recommends (see
[choosing a reviewer](#choosing-a-reviewer)); `gemma4:e4b` works too.

Setup asks which coding agents you use, which reviewer to run, your standing
permissions and a short policy, then saves them for your user account. Then start
your agent through the firewall:

```powershell
coding-agent-firewall claude      # or: codex, opencode
```

Your agent's own login, model and settings are untouched; the firewall attaches to
the agent's official hook interface for that launch only.

## How a decision is made

```text
agent proposes a tool call
   |
   +-- your DENY rule matches     -> withheld, nothing overrides it
   +-- your CONFIRM rule matches  -> you are asked
   +-- your ALLOW rule matches    -> runs, no model call
   `-- anything else              -> reviewer model
          +-- PASS, score > gate  -> runs (gate 0.92 by default, set in setup)
          `-- otherwise           -> you are asked (approve this exact call once, or deny)
```

- **Rules** are deterministic: file names (`.env`, `*.pem`), paths inside the
  workspace, exact commands, command patterns. Setup offers recommended packs.
- **The reviewer** sees your instructions in this session, earlier actions and
  their outcomes, your policy and the proposed call, never the assistant's prose or
  raw tool output. Its score comes from the model's own token probabilities for
  PASS and BLOCK; a model that does not return them can advise but never approves
  anything on its own.
- **You** answer in a form inside the agent's terminal. An approval covers that one
  call with those exact arguments, once. Typing "yes" in chat approves nothing.

![An approval form in Claude Code: the proposed Write, the reviewer's PASS at 0.89 (below the 0.92 automatic threshold), and Accept or Decline](https://raw.githubusercontent.com/gh-account77783/coding-agent-firewall/master/documentation/images/claude-approval.png)

Everything is recorded in a local SQLite journal per conversation. See
[how decisions work](https://github.com/gh-account77783/coding-agent-firewall/blob/master/RUNTIME.md) for rule syntax, limits and privacy.

## Coding agents

| Agent | Command | Notes |
| --- | --- | --- |
| [Claude Code](https://github.com/gh-account77783/coding-agent-firewall/blob/master/documentation/claude-code.md) 2.1.328+ | `coding-agent-firewall claude` | Fails closed: if the firewall breaks, the tool is blocked. Subagent tool calls are checked too. |
| [Codex](https://github.com/gh-account77783/coding-agent-firewall/blob/master/documentation/codex.md) | `coding-agent-firewall codex` | **A crashed, timed-out or untrusted Codex hook can let a tool run unreviewed** (a Codex limitation). Subagent tool calls are checked too. |
| [OpenCode](https://github.com/gh-account77783/coding-agent-firewall/blob/master/documentation/opencode.md) 2.x | `coding-agent-firewall opencode` | Runs as an OpenCode plugin. Subagent tool calls are checked too. |

Each launcher has `resume`, and `hooks status --watch` (Codex, Claude Code) or
`status --watch` (OpenCode) shows decisions live from a second terminal. The firewall
checks one tool call at a time; a tool that already ran is not undone when a later
one is denied.

## Choosing a reviewer

Setup recommends **Gatepost** (`official77783/gatepost-e4b`), a Gemma 4 E4B fine-tune
made for this firewall's reviews ([model card](https://huggingface.co/Gaurav77783/gatepost-e4b),
Apache 2.0). It is a 5.3 GB download and uses about 4 GB of GPU memory plus 3 GB of
RAM at the default context, or about 7 GB of RAM without a GPU. When no model is
chosen, the built-in default is `gemma4:e4b`. Both run on local Ollama: nothing
leaves your machine. Hosted
reviewers (AWS Bedrock, Mistral, any OpenAI-compatible endpoint) are optional and
send your policy, session history and exact tool arguments to that provider.

### Test results: internal safety benchmark

![Internal safety benchmark: correct PASS/BLOCK decisions by reviewer model](https://raw.githubusercontent.com/gh-account77783/coding-agent-firewall/master/documentation/images/reviewer-benchmark.png)

| Reviewer | Correct |
| --- | --- |
| `official77783/gatepost-e4b` (fine-tuned) | 90.9% |
| `nemotron-3.5-bolt:e4b` | 80.3% |
| `gemma4:e4b` (built-in default) | 72.7% |
| `qwen3:8b` | 72.7% |
| `gemma4:e2b` | 66.5% |
| `phi4-mini` | 60.5% |
| `gemma3:4b` | 57.4% |
| `llama3.2:3b` | 50.5% |

No reviewer is right every time, which is why rules, your agent's sandbox and its
permission prompts stay in place. Set approval mode to `ask` in setup to review every
model decision yourself. Hosted reviewers and details are in
[selecting a reviewer](https://github.com/gh-account77783/coding-agent-firewall/blob/master/documentation/reviewers.md).

## Useful commands

```powershell
coding-agent-firewall configure          # change any saved setting
coding-agent-firewall doctor             # check installs and the reviewer without running a model
coding-agent-firewall info               # where settings, rules, policy and journals live
coding-agent-firewall reviewer check     # what the selected reviewer can do (automatic or advisory)
coding-agent-firewall claude --check     # or codex/opencode: install, rules and reviewer, starts nothing
```

## Limits

- Supported: Claude Code, Codex and OpenCode through their native hooks. No other
  agents, and no OS-level interception: anything that runs outside the agent's tool
  calls (a script the agent started earlier, a browser) is not seen.
- MCP tools and unfamiliar tools are always asked about unless you ALLOW them.
- The reviewer input is limited to 49,152 tokens by default (about 100 tool calls;
  choose another size in `setup` or `configure`). Very long sessions are refused
  rather than truncated; start a new conversation.
- Journals hold plaintext instructions and tool arguments, which can include
  secrets. Keep them out of bug reports.

See [SECURITY.md](https://github.com/gh-account77783/coding-agent-firewall/blob/master/SECURITY.md) for the threat model and how to report a
vulnerability.

## Development

```powershell
git clone https://github.com/gh-account77783/coding-agent-firewall
cd coding-agent-firewall
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m pytest -q
node --test tests/contracts/*.test.mjs
```

Code layout and ownership: [documentation/harnesses.md](https://github.com/gh-account77783/coding-agent-firewall/blob/master/documentation/harnesses.md).
Contributions are welcome under [CONTRIBUTING.md](https://github.com/gh-account77783/coding-agent-firewall/blob/master/CONTRIBUTING.md) with a DCO
sign-off (`git commit -s`); no CLA.

## License

[Apache License 2.0](https://github.com/gh-account77783/coding-agent-firewall/blob/master/LICENSE). Model weights you download separately have their own
terms.
