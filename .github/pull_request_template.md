## What this changes

<!-- One or two sentences, and the issue it fixes if there is one. -->

## How you tested it

<!-- For example: python -m pytest -q, node --test tests/contracts/*.test.mjs, or a manual run with a named coding agent. -->

## Checklist

- [ ] Every commit is signed off (`git commit -s`), see CONTRIBUTING.md.
- [ ] Tests cover the change, and `python -m pytest -q` and `ruff check` pass.
- [ ] No API keys, private logs, session journals or personal data are included.
- [ ] Approval and denial behavior is not weakened: deterministic DENY stays final, automatic release still needs PASS strictly above the operator's gate (default 0.92), and approvals stay bound to the exact action.
- [ ] Documentation and CHANGELOG.md are updated if users will notice the change.
