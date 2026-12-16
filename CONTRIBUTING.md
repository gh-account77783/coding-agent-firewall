# Contributing to Coding Agent Firewall

Thank you for helping improve this research project. Contributions are open to everyone, subject to the licensing, provenance, and review requirements below.

## Project status

Coding Agent Firewall is an independent experimental research prototype. It is not represented as a production security boundary, and its release does not depend on any proposed paper. Experimental results, limitations, and failed approaches must be reported accurately.

## Ways to contribute

Contributions may include:

- Bug fixes and security hardening.
- Tests and reproducibility improvements.
- Provider and tool-call normalization.
- Deterministic policy and state-ledger work.
- Evaluation cases, baselines, and statistical analysis.
- Documentation and threat-model corrections.

Discuss substantial architectural changes before implementation. Maintainers may accept, request changes to, decline, modify, or later remove a contribution based on the project's research scope and security requirements.

## Future work

Planned, and open to contributions:

- Continuing past a full session without starting over.
- Claude models as the checking model. An action can run without a question only when the model
  returns a probability score, and Anthropic's API does not provide one yet.

## Licence of contributions

The project's source code is licensed under the Apache License, Version 2.0. Unless explicitly agreed otherwise in writing, every contribution intentionally submitted for inclusion in the project is submitted under Apache-2.0 in accordance with Section 5 of that licence.

Contributors retain copyright in their original contributions while granting the copyright and patent licences stated in Apache-2.0. Contributing does not grant ownership of the project as a whole, maintainer status, repository administration, release authority, architectural decision-making authority, trademark rights, or any other governance right. Contributors and maintainers receive the same Apache-2.0 rights to use the publicly licensed code as every other recipient.

The project does not currently require a Contributor License Agreement or copyright assignment. A future change to that policy would be prospective and documented; it would not retroactively transfer copyright in an existing contribution.

## Developer Certificate of Origin

Every contribution commit submitted after adoption of this policy must be signed off under the [Developer Certificate of Origin 1.1](https://developercertificate.org/). The sign-off certifies that you created the contribution, received it under an appropriate licence, or otherwise have the right to submit it under the project's licence. Commits already present before this policy was adopted are grandfathered and are not represented as DCO-signed.

Create a signed-off commit with:

```bash
git commit -s
```

This adds a line in the following form to the commit message:

```text
Signed-off-by: Your Name <your.email@example.com>
```

Use your own identity and an email address you are authorized to use. Do not add another person's sign-off.

## Copyright and third-party material

Submit only material that you have the right to contribute. Do not copy code, documentation, prompts, datasets, model outputs, or other material from another source unless its licence permits inclusion and all required attribution and notices are provided.

Generated or AI-assisted material remains the contributor's responsibility. Review it for correctness, security, copied material, and licence compatibility before submission.

## Data and model contributions

Apache-2.0 on the source repository does not automatically determine the licence of every dataset or model weight. Any proposed dataset, benchmark, checkpoint, or model-derived artifact must identify:

- Its original source and stable revision.
- Its applicable licence and required attribution.
- Whether modification, redistribution, and model training are permitted.
- The transformations performed and retained provenance.
- Any upstream data incorporated into an aggregate dataset.

Do not submit AgentHarm-derived training data, the removed blended supervisor datasets, the retired supervisor weights, or data whose provenance cannot be established. Project-authored evaluation sets must not be used for training.

## Quality and security expectations

- Add or update tests for behavior changes.
- Keep security-relevant parsing and enforcement fail-closed.
- Do not place secrets, credentials, private data, or `.env` contents in commits, issues, tests, logs, or examples.
- Keep trusted policy and authorization separate from agent-controlled or tool-supplied text.
- Document limitations and unexpected or negative experimental results.
- Keep changes focused; unrelated modifications may be requested as separate contributions.
- Report suspected vulnerabilities according to `SECURITY.md`; do not place exploitable details or real credentials in a public issue.

## Setting up the project

You need Python 3.10 or newer and, for the OpenCode plugin tests, Node.js.

```shell
git clone https://github.com/gh-account77783/coding-agent-firewall
cd coding-agent-firewall
python -m venv .venv
.\.venv\Scripts\Activate.ps1          # macOS/Linux: source .venv/bin/activate
python -m pip install -e ".[dev]"
```

Run these before you open a pull request. They need no model, no API key and no coding agent:

```shell
python -m pytest -q
node --test tests/contracts/*.test.mjs
python -m ruff check src tests
python -m ruff format --check src tests
```

[documentation/harnesses.md](documentation/harnesses.md) explains the code layout, and
[RUNTIME.md](RUNTIME.md) how a decision is made. To try unreleased code as a user would:
`uv tool install git+https://github.com/gh-account77783/coding-agent-firewall`.

## Submitting a change

1. Open or reference an issue for a substantial change.
2. Work in a focused branch.
3. Run the relevant tests and record the commands and results.
4. Review the diff for secrets, generated artifacts, unrelated files, and licensing problems.
5. Sign off every new contribution commit with `git commit -s`.
6. Open a pull request explaining the purpose, security impact, testing, data/model provenance if applicable, and known limitations.

Acceptance of a contribution means that it may be incorporated into the Apache-2.0 project. It does not guarantee authorship on a research paper. Paper authorship will be determined separately according to actual scholarly contribution and the applicable venue's authorship standards.
