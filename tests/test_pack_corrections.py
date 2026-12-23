"""The packs do what their titles say, quickly, also for people who saved them with an earlier release."""

import copy
import json
import time

import pytest

from coding_agent_firewall_proxy.contracts import Action
from coding_agent_firewall_proxy.permission_packs import (
    PACKS,
    SECRET_READ_TOOLS,
    SHELL_TOOLS,
    apply_packs,
    current_packs,
    recommended_packs,
)
from coding_agent_firewall_proxy.rules import DEFAULT_RULES, Policy, _compiled


def decide(rules, workspace, name, **arguments):
    workspace = str(workspace.resolve())
    return Policy(rules, "", "v", workspace, workspace).decide(Action("c", name, "function", arguments, {}))


@pytest.mark.parametrize(
    "command",
    ["git status -sb", "git diff --stat HEAD~1", "git diff main..HEAD -- src/a.py", "git log --oneline -5"]
    + ["git log", "ls -la src", "dir -Recurse", "pwd", "git status && git diff --stat"],
)
def test_ordinary_looks_at_the_project_run_without_a_check(tmp_path, command):
    assert decide(apply_packs(DEFAULT_RULES, ["readonly-commands"]), tmp_path, "Bash", command=command) == "ALLOW"


@pytest.mark.parametrize(
    "command",
    ["git diff --no-index /dev/null .env", "git diff --no-index a b", "git diff .env", "git log -p -- .env"]
    + ["git diff conf/secrets.yaml", "git diff .ENV", "git diff ../other", "git diff a/../../b", "git diff /etc/passwd"]
    + ["git diff C:/x y", "git diff --ext-diff", "git diff --textconv", "git log --output=x", "ls ..", "ls C:/Users"]
    + ["ls /", "ls ~", "git diff\nrm x", "ls -la; rm x"],
)
def test_a_look_that_could_print_other_files_is_checked(tmp_path, command):
    assert decide(apply_packs(DEFAULT_RULES, ["readonly-commands"]), tmp_path, "Bash", command=command) == "REVIEW"


@pytest.mark.parametrize(
    "name", [".env.prod", ".envrc", "secrets.json", "secrets.yml", "service-account-dev.json", "terraform.tfstate"]
)
def test_more_secret_files_are_never_opened(tmp_path, name):
    rules = apply_packs(DEFAULT_RULES, recommended_packs())
    assert decide(rules, tmp_path, "Read", file_path=str(tmp_path / name)) == "DENY"
    assert decide(rules, tmp_path, "Read", file_path=str(tmp_path / ".env.example")) == "ALLOW"


@pytest.mark.parametrize("command", ["git push -f", "git push origin main -f", "git push --force-with-lease"])
def test_every_short_form_of_a_forced_push_is_denied(tmp_path, command):
    assert decide(apply_packs(DEFAULT_RULES, ["destructive-git"]), tmp_path, "Bash", command=command) == "DENY"


def test_opencode_patches_to_the_firewalls_files_are_denied(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    workspace = tmp_path / "project"
    workspace.mkdir()
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps(apply_packs(DEFAULT_RULES, ["self-protection"])))
    policy = Policy.load(rules, None, workspace=workspace, cwd=workspace, protect=(str(state),))
    for target, outcome in ((state / "hook-config.json", "DENY"), (workspace / "a.py", "REVIEW")):
        patch = f"*** Begin Patch\n*** Update File: {target}\n*** End Patch"
        assert policy.decide(Action("c", "patch", "function", {"patchText": patch}, {})) == outcome


@pytest.mark.parametrize("word", ["rm ", "rm -a ", "git push ", "git clean ", "curl |", "dd ", "Remove-Item ", "; "])
def test_a_long_repeated_command_is_decided_quickly(word):
    text = word * (120_000 // len(word))
    started = time.perf_counter()
    for pack in PACKS.values():
        for rule in pack.get("deny", []) + pack.get("allow", []):
            if rule["tool"] == "Bash" and "pattern" in rule.get("command", {}):
                _compiled(rule["command"]["pattern"]).search(text)
    assert time.perf_counter() - started < 5  # It took over a minute before 0.2.3.


# What 0.1.0 to 0.2.2 saved.
OLD_SECRETS = [".env", ".env.local", ".env.*.local", ".env.production", ".env.development", ".env.staging", ".env.test"]
OLD_SECRETS += ["*.pem", "*.key", "*.p12", "*.pfx", "*.keystore", "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*"]
OLD_SECRETS += [".netrc", ".npmrc", ".pypirc", ".git-credentials", ".htpasswd", "credentials", "credentials.json"]


def saved_by_an_earlier_release():
    shell = [{"tool": tool, "kind": "function"} for tool in SHELL_TOOLS]
    prefixes = [["git", "status"], ["git", "diff"], ["git", "log"], ["ls"], ["dir"], ["pwd"]]
    label = {"pack": "readonly-commands"}
    return {
        "version": 2,
        "allow": [{**rule, "command": {"prefix": prefix}, **label} for rule in shell for prefix in prefixes]
        + [{"tool": "Bash", "kind": "function", "command": {"prefix": ["make"]}}],
        "ask": [{**rule, "command": {"pattern": r"(^|\s)--output"}, **label} for rule in shell],
        "deny": [
            {"tool": tool, "kind": "function", "path": {"names": OLD_SECRETS}, "pack": "secret-files"}
            for tool in SECRET_READ_TOOLS
        ],
        "confirm": [],
    }


def test_saved_packs_are_read_as_their_current_version(tmp_path):
    path = tmp_path / "rules.json"
    path.write_text(json.dumps(saved_by_an_earlier_release()))
    policy = Policy.load(path, None, workspace=tmp_path, cwd=tmp_path)

    def outcome(name, **arguments):
        return policy.decide(Action("c", name, "function", arguments, {}))

    assert outcome("Bash", command="git diff --no-index /dev/null x") == "REVIEW"
    assert outcome("Bash", command="cat .gitignore; cat .env") == "CONFIRM"  # Since 0.3.2.
    assert outcome("Bash", command="git status") == "ALLOW"
    assert outcome("Bash", command="make") == "ALLOW"  # The user's own rule is kept.
    assert outcome("Read", file_path=str(tmp_path / "secrets.json")) == "DENY"


def test_a_pack_changed_by_hand_is_left_alone():
    rules = saved_by_an_earlier_release()
    rules["allow"] = [rule for rule in rules["allow"] if rule["command"].get("prefix") != ["git", "log"]]
    updated = current_packs(copy.deepcopy(rules))
    assert [r for r in updated["allow"] if r.get("pack")] == [r for r in rules["allow"] if r.get("pack")]
    assert updated["deny"] != rules["deny"]  # The untouched pack is still corrected.


def test_current_packs_need_no_update():
    rules = apply_packs(DEFAULT_RULES, list(PACKS))
    assert current_packs(rules) is rules
