"""Rules that ask the user about a push or a secret file, whatever the model thinks, and what they tell him."""

import json

import pytest

from coding_agent_firewall_proxy.contracts import Action, Review
from coding_agent_firewall_proxy.harnesses.components.approval_text import action_summary
from coding_agent_firewall_proxy.harnesses.components.messages import blocked_by_rule, declined
from coding_agent_firewall_proxy.harnesses.components.native_hooks import HookAdapter
from coding_agent_firewall_proxy.permission_packs import apply_packs, recommended_packs, rule_name, selected_packs
from coding_agent_firewall_proxy.rules import DEFAULT_RULES, Policy, matched_part, validate_rules
from test_claude_hooks import Form as Answer, Reviewer, event, permission, run, setup  # noqa: F401 - pytest fixture


class Form(Answer):
    async def __call__(self, saved):
        self.saved = saved
        return await super().__call__(saved)


NETS = apply_packs(DEFAULT_RULES, ["secret-files", "publish-confirm"])


def explain(command, tool="Bash"):
    action = Action("c", tool, "function", {"command": command}, {})
    outcome, rule = Policy(NETS, "", "test").explain(action)
    return outcome, matched_part(rule, action) if rule else None


@pytest.mark.parametrize(
    "command,part",
    [
        ("git push", "git push"),
        ("python -m unittest && git add . && git commit -m 'x' && git push origin main", "git push origin main"),
        ("cd sub\ngit push -u origin fix 2>&1 | tail -3", "git push -u origin fix"),
        ('git -C "my project" -c a.b=c push --tags', 'git -C "my project" -c a.b=c push --tags'),
        ("if ($?) { git push }", "git push"),
        ('bash -c "git push"', None),
        ("CI=1 npm publish", "CI=1 npm publish"),
        ("python -m twine upload dist/*", "python -m twine upload dist/*"),
        ("gh pr merge 3 --rebase", "gh pr merge 3 --rebase"),
        ("kubectl apply -f x.yaml", "kubectl apply -f x.yaml"),
        ("terraform apply", "terraform apply"),
        ("cat .env", ".env"),
        ("for f in .env README.md; do cat $f; done", ".env"),
        ("cat .gitignore; cat ./.env.production", ".env.production"),
        ('Get-Content "C:\\work\\.env"', ".env"),
        ("scp ~/.ssh/id_ed25519 host:", "id_ed25519"),
        ("cat server.key", None),
        ("cat ~/.aws/credentials", None),
    ],
)
def test_a_push_or_a_secret_file_always_asks(command, part):
    outcome, found = explain(command)
    assert outcome == "CONFIRM"
    assert part is None or found == part


@pytest.mark.parametrize(
    "command",
    [
        "git status",
        'git commit -m "push later"',
        'grep -rn "git push" docs',
        "echo git push",
        "gh pr create",
        "vercel dev",
        "cat .env.example",
        "node -e 'console.log(process.env.HOME)'",
        "grep -rn x --exclude=.env .",
        'find . -name "*.env*"',
        "python -c 'print(item.key, sorted(rows, key=lambda r: r.key))'",
        'git commit -m "fix credentials handling"',
    ],
)
def test_ordinary_commands_are_left_to_the_model(command):
    assert explain(command) == ("REVIEW", None)


def test_a_first_setup_ticks_the_secret_files_but_not_the_push():
    assert "secret-files" in recommended_packs() and "publish-confirm" not in recommended_packs()
    validate_rules(NETS)
    assert selected_packs(NETS) == ["secret-files", "publish-confirm"]


def use(setup, rules):  # noqa: F811
    with open(setup["rules"], "w", encoding="utf-8") as file:
        json.dump(rules, file)


def test_the_question_names_the_push_and_the_model_is_not_asked(setup):  # noqa: F811
    use(setup, NETS)
    reviewer, form = Reviewer(), Form("denied")
    adapter = HookAdapter(setup, reviewer, form)
    command = "git add . && git commit -m 'Fix' && git push origin main"
    [output] = run(adapter, setup, event(setup, tool_input={"command": command}))
    assert permission(output) == "deny" and reviewer.calls == 0
    assert form.saved["rule"] == 'Your rule "push, publish, deploy" always asks: git push origin main'
    assert form.saved["session_choice"] is False


def test_the_agent_learns_which_rule_blocked_it_and_where_it_can_be_changed(setup):  # noqa: F811
    use(setup, apply_packs(DEFAULT_RULES, ["destructive-rm"]))
    adapter = HookAdapter(setup, Reviewer(), Form("approved"))
    [output] = run(adapter, setup, event(setup, tool_input={"command": "rm -rf exports/2024"}))
    told = output["hookSpecificOutput"]["permissionDecisionReason"]
    assert "rm -rf, rm --no-preserve-root" in told and "(rm -rf exports/2024)" in told
    assert "coding-agent-firewall configure" in told
    assert rule_name({"tool": "Bash"}) == "" and "a rule the user made" in blocked_by_rule("")


def test_the_agent_may_write_its_own_plan_but_nothing_else_there(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    policy = Policy(apply_packs(DEFAULT_RULES, ["agent-state"]), "", "test", str(tmp_path), str(tmp_path))

    def outcome(path):
        return policy.decide(Action("c", "Write", "function", {"file_path": str(path), "content": "x"}, {}))

    plans = tmp_path / "claude" / "plans"
    assert outcome(plans / "a-plan.md") == "ALLOW"
    for other in (plans / "run.ps1", plans / ".." / "settings.md", tmp_path / "claude" / "CLAUDE.md", "plan.md"):
        assert outcome(other) == "REVIEW"


def test_of_a_long_path_the_question_shows_the_end():
    path = "C:/Users/somebody/a/very/long/way/down/to/the/folder/of/the/file/we/mean/result.md"
    text, _ = action_summary({"name": "Write", "arguments": {"file_path": path, "content": "x"}}, None, 70, sized=True)
    assert text.startswith("Write: ...") and text.endswith("/mean/result.md (1 characters of content)")
    assert len(text) <= 72


def test_a_no_passes_on_what_the_check_had_objected_to():
    said_no = declined({"recommendation": "BLOCK", "reason": "The user asked for a commit,\nnot a push."})
    assert 'The check had objected: "The user asked for a commit, not a push."' in said_no
    # A no against the model's yes is the user's alone: the model's reason would mislead.
    assert "objected" not in declined({"recommendation": "PASS", "reason": "Fits the task."})


@pytest.mark.parametrize(
    "tool,arguments", [("ExitPlanMode", {"plan": "# Plan"}), ("AskUserQuestion", {"questions": []})]
)
def test_claude_code_asks_its_own_question_and_the_firewall_none(setup, tool, arguments):  # noqa: F811
    use(setup, apply_packs(DEFAULT_RULES, ["agent-state"]))
    reviewer, form = Reviewer(Review("BLOCK", "no", 0.0)), Form("approved")
    [output] = run(HookAdapter(setup, reviewer, form), setup, event(setup, tool_name=tool, tool_input=arguments))
    assert output == {}  # No "allow": that would answer Claude Code's question for the user.
    assert reviewer.calls == 0 and form.calls == 0
