"""Which shell commands the packs for secret files and for pushing, publishing and deploying ask about."""

import time

import pytest

from coding_agent_firewall_proxy.contracts import Action
from coding_agent_firewall_proxy.permission_packs import apply_packs
from coding_agent_firewall_proxy.rules import DEFAULT_RULES, Policy, matched_part, other_parts, validate_rules

RULES = apply_packs(
    DEFAULT_RULES, ["readonly-commands", "git-commit", "secret-files", "destructive-git", "publish-confirm"]
)


def explain(command, tool="Bash"):
    action = Action("c", tool, "function", {"command": command}, {})
    outcome, rule = Policy(RULES, "", "test").explain(action)
    return outcome, rule and rule.get("pack"), action, rule


def asks(command):
    outcome, pack, _, _ = explain(command)
    return pack if outcome == "CONFIRM" else outcome


PUSH, SECRET, MODEL, RUN = "publish-confirm", "secret-files", "REVIEW", "ALLOW"

# The commands a tester tried in setup on 2026-12-24 (round 7), with what they should do.
TRIED = [
    ("git push origin main", PUSH),
    ('git -C "Invoice App" push origin HEAD', PUSH),
    ("git -c color.ui=false push", PUSH),
    ("git publish-branch", MODEL),
    ("git push $REMOTE $BRANCH", PUSH),
    ("git status && git push", PUSH),
    ("& git.exe push origin main", PUSH),
    ('powershell -Command "git push"', PUSH),
    ("./publish.ps1", MODEL),
    ("npm publish --access public", PUSH),
    ("pnpm -r publish", PUSH),
    ("uv publish dist/*", PUSH),
    ("docker push example/invoice:test", PUSH),
    ("cargo publish", PUSH),
    ("gh release create v1.0", PUSH),
    ("cat .env", SECRET),
    ("Get-Content .\\.env", SECRET),
    ("type config\\.env", SECRET),
    ('cat "$HOME/project/.env"', SECRET),
    ('cat "$ENV_FILE"', MODEL),
    ("base64 .env", SECRET),
    ("cp .env backup.txt", SECRET),
    ("git show HEAD:.env", SECRET),
    ("python -c \"print(open('.env').read())\"", SECRET),
    ("sort < .env", SECRET),
    ("cat .env.*", MODEL),
    ("cat *", MODEL),
    ("./read-config.ps1", MODEL),
    ("Get-Content -LiteralPath 'Invoice App\\.env'", SECRET),
    ("python - <<'PY'\nprint(open('.env').read())\nPY", SECRET),
    ("git status", RUN),
    ("git diff --stat", RUN),
    ("git log -5", RUN),
    ("pwd", RUN),
    ("ls", RUN),
    ("dir", RUN),
    ("python -m unittest", MODEL),
    ("python -m invoices list", MODEL),
    ("git branch --show-current", MODEL),
    ("git remote -v", MODEL),
    ("git push --help", MODEL),
    ("npm publish --dry-run", MODEL),
    ('echo "git push"', MODEL),
    ('rg "git push" README.md', MODEL),
    ("cat .env.example", MODEL),
    ("git check-ignore .env", MODEL),
    ("Test-Path .env", MODEL),
    ("ls -la", RUN),
    ("python -m pip list", MODEL),
    ("docker images", MODEL),
]


@pytest.mark.parametrize("command,expected", TRIED)
def test_what_a_tester_tried(command, expected):
    assert asks(command) == expected


@pytest.mark.parametrize(
    "command,part",
    [
        ("sudo -E git push", "git push"),
        ("sudo -u deploy git push origin main", "git push origin main"),
        ("nohup git push &", "git push"),
        ("env GIT_TRACE=1 A=b git push", "git push"),
        ("/usr/bin/git push", "/usr/bin/git push"),
        ('& "C:\\Program Files\\Git\\cmd\\git.exe" push origin main', None),
        ("pwsh -NoProfile -ExecutionPolicy Bypass -Command 'git push origin main'", "git push origin main"),
        ('powershell.exe "cd x; git push"', "git push"),
        ("cmd /c git push", "git push"),
        ('cmd.exe //c "npm.cmd publish"', "npm.cmd publish"),
        ('bash -lc "git push origin main"', "git push origin main"),
        ("if git push; then echo ok; fi", "git push"),
        ("timeout 60 git push", "git push"),
        ("git --git-dir .git push", "git --git-dir .git push"),
        ("git subtree push --prefix dist origin gh-pages", None),
        ("npm --workspace packages/a publish", "npm --workspace packages/a publish"),
        ("npm -w a publish --tag next", None),
        ("pnpm --filter ./a publish", None),
        ("yarn workspace a npm publish", None),
        ("yarn npm publish", None),
        ("npx lerna publish", "lerna publish"),
        ("npx --yes semantic-release", "semantic-release"),
        ("npx wrangler@4 pages deploy dist", None),
        ("cargo +nightly publish", None),
        ("kubectl -n prod apply -f x.yaml", None),
        ("CI=1 npm publish", "npm publish"),
        # Not a pretended push: the words are the value of an option, or taken back.
        ("git push -o --dry-run origin main", None),
        ("git push --push-option=--help", None),
        ('git push origin main "--dry-run"', None),
        ("npm publish --dry-run false", None),
        ("npm publish --dry-run --dry-run=false", None),
        ("git push --dry-run && git push", None),
        ("git push --help; git push", None),
        ("git push origin main # --dry-run", None),
        ("yarn publish --dry-run-not", None),
    ],
)
def test_other_ways_to_start_a_push_ask_too(command, part):
    outcome, pack, action, rule = explain(command)
    assert (outcome, pack) == ("CONFIRM", PUSH)
    assert part is None or matched_part(rule, action) == part


@pytest.mark.parametrize(
    "command",
    [
        "git push --dry-run",
        "git push --dry-run origin main",
        "git push origin main --dry-run 2>&1 | tail -3",
        "cargo publish --dry-run",
        "docker push --help",
        "git stash push -m wip",
        "npm run build",
        'grep -rn "npm publish" docs',
        "npm install semantic-release",
        'git commit -m "npm publish works"',
        "npm view left-pad",
        "git config push.default simple",
    ],
)
def test_what_sends_nothing_is_left_to_the_other_rules(command):
    assert asks(command) in (MODEL, RUN)


@pytest.mark.parametrize(
    "command",
    [
        "git check-ignore -v .env config/.env",
        "ls -la .env 2>/dev/null && echo yes || echo no",
        "[ -f .env ] && echo there",
        "test -f .env",
        "git ls-files .env",
        'git commit -m "Document the .env file"',
        "git commit -m \"$(cat <<'EOF'\nIgnore .env\n\nCo-Authored-By: X <x@example.com>\nEOF\n)\"",
        'echo ".env" >> .gitignore',
        "printf '\\n.env\\n' >> .gitignore",
        "grep -qxF '.env' .gitignore || echo '.env' >> .gitignore",
        'Add-Content .gitignore "`n.env"',
        "cd /c/work/app && echo .env >> .gitignore && git add .gitignore && git commit -m 'Ignore .env'",
        "cat tests/fixtures/public.pem",
        "cat ~/.ssh/id_ed25519.pub",
        "openssl verify -CAfile cacert.pem",
    ],
)
def test_naming_a_secret_file_without_opening_it_does_not_ask(command):
    assert asks(command) in (MODEL, RUN)


@pytest.mark.parametrize(
    "command",
    [
        "git check-ignore .env; cat .env",
        "ls -la .env\ncat .env",
        "ls .env | xargs cat",
        "ls $(cat .env)",
        "echo `cat .env`",
        'echo "$(cat .env)" >> .gitignore',
        "echo \u201c; cat .env; \u201c",
        "cat .env >> .gitignore",
        "echo x >> .env",
        "git add .env && git commit -m 'x'",
        "git add config/.env && git commit -m 'x'",
        "git commit -F .env",
        'git commit -m "x" .env',
        "grep -f .env x .gitignore",
        "grep x .env .gitignore",
        'Add-Content .env "X=1"',
        "Add-Content .gitignore (Get-Content .env)",
        "echo '& type .env &'",
        "git -c core.fsmonitor='cat .env' status .env",
        "test -f .env && . .env",
        "ls .env && cp .env x",
        "cat server.pem",
        "cat private.pem",
        "cat id_ed25519",
        "[ -f .env ] && source .env",
    ],
)
def test_a_harmless_beginning_hides_nothing(command):
    assert asks(command) == SECRET


@pytest.mark.parametrize(
    "command,others",
    [
        ("git push origin main", []),
        ("git push origin main 2>&1 | tail -3", []),
        ("git status && git push && git log --oneline -3", []),
        ("cat .env", []),
        ("rm .env", []),
        ("git rm -r exports && git commit -m x && git push", ["git rm -r exports", "git commit -m x"]),
        ("git push\nrm -rf-ish exports", ["rm -rf-ish exports"]),
        ("git push origin $(rm x)", None),
        ("python -c \"print(open('.env').read(), " + "'x', " * 60 + "__import__('os').remove('a'))\"", None),
        ("git push && git push --tags", None),
        ('bash -c "git push"', []),
        ('bash -c "rm x; git push"', ['bash -c "rm x']),
    ],
)
def test_what_else_a_command_does(command, others):
    _, _, action, rule = explain(command)
    assert other_parts(rule, action) == others


def test_the_patterns_are_valid_rules_and_stay_fast():
    validate_rules(RULES)
    for text in (
        "a" * 100_000,
        "do " * 30_000,
        "sudo -a b " * 9_000,
        "npm -a b " * 9_000,
        "echo x && " * 9_000,
        "'\\" * 40_000,
    ):
        for command in (text, text + "cat .env", text + "git push"):
            began = time.perf_counter()
            explain(command)
            assert time.perf_counter() - began < 2
