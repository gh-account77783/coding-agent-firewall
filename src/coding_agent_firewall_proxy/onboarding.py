"""Full terminal setup, reconfiguration and diagnostics using shared contracts."""

from __future__ import annotations

import argparse
import asyncio
import copy
import getpass
from importlib.resources import files
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import uuid

import httpx
import questionary

from . import credentials, model_memory
from .contracts import FirewallError, dumps
from .reviewers.factory import KEY_ENVIRONMENTS, add_arguments, create_reviewer
from .reviewers.hosted import PROVIDERS
from .rules import BUCKETS, DEFAULT_RULES, Policy, read_small, validate_rules
from .settings import (
    FIELDS,
    KEPT_ON_PROVIDER_CHANGE,
    atomic_write,
    config_directory,
    context_limit_meaning,
    tool_calls_for,
    launch_defaults,
    load_settings,
    save_settings,
)

STYLE = questionary.Style(
    [
        ("qmark", "fg:#58b8ff bold"),
        ("question", "bold"),
        ("answer", "fg:#63d6b5 bold"),
        ("pointer", "fg:#58b8ff bold"),
        ("highlighted", "fg:#58b8ff bold"),
        ("selected", "fg:#63d6b5"),
        ("instruction", "fg:#a0a0a0"),
        ("text", ""),
    ]
)


def step_heading(number, title):
    text = f"\n╭─ {number} / 6  {title}\n╰" + "─" * 48
    if sys.stdout.isatty():
        questionary.print(text, style="bold fg:#58b8ff")
    else:
        print(text)


def ask(label, default=""):
    hint = "Press Enter to keep the displayed value." if default else "Type a value, then press Enter."
    print(hint + " Ctrl+C cancels setup.")
    value = input(label + (f" [{default}]" if default else "") + ": ").strip()
    return value or default


def choose(label, options, default=None, names=None):
    """Select one option; names optionally maps an option to the text shown for it."""
    return questionary.select(
        label,
        choices=[questionary.Choice((names or {}).get(option, option), value=option) for option in options],
        default=default if default in options else options[0],
        style=STYLE,
        instruction="(↑/↓ move · Enter selects highlighted choice · Ctrl+C cancels)",
    ).unsafe_ask()


def yes(label, default=False):
    return choose(label, ["Yes", "No"], "Yes" if default else "No") == "Yes"


def choose_harnesses(current):
    return questionary.checkbox(
        "Harnesses",
        choices=[questionary.Choice(name, checked=name in current) for name in ("claude", "codex", "opencode")],
        style=STYLE,
        instruction="(↑/↓ move · Space toggles · Enter continues · Ctrl+C cancels)",
        validate=lambda values: bool(values) or "Select at least one harness.",
    ).unsafe_ask()


def choose_packs(titles, default):
    return questionary.checkbox(
        "Permission packs",
        choices=[questionary.Choice(title, value=name, checked=name in default) for name, title in titles.items()],
        style=STYLE,
        instruction="(↑/↓ move · Space toggles · Enter continues · Ctrl+C cancels)",
    ).unsafe_ask()


def required(label, default=""):
    while True:
        value = ask(label, default)
        if value:
            return value
        print("A value is required.")


def edit_draft(text, suffix):
    with tempfile.TemporaryDirectory(prefix="firewall-edit-") as directory:
        path = Path(directory) / ("draft" + suffix)
        path.write_text(text, encoding="utf-8")
        editor = os.getenv("VISUAL") or os.getenv("EDITOR")
        if editor:
            command = shlex.split(editor, posix=os.name != "nt")
            command = [part.strip('"') for part in command]
        else:
            command = ["notepad.exe" if os.name == "nt" else "vi"]
        if subprocess.call(command + [str(path)]) != 0:
            raise FirewallError("Editor did not finish successfully; settings were not saved.")
        return read_small(path, label="policy draft")


def harness_step(draft):
    from .harnesses.components.messages import SUBAGENT_NOTICE

    print(SUBAGENT_NOTICE)
    values = choose_harnesses(draft.get("harnesses", []))
    draft["harnesses"] = values
    for name in values:
        found = shutil.which(name)
        if name in ("claude", "codex", "opencode"):
            key = name + "_path"
            current = draft.get(key, "")
            method = choose(
                f"{name} executable",
                ["Discover automatically", "Select executable path"],
                "Select executable path" if current else "Discover automatically",
            )
            path = required(f"{name} executable path", current).strip('"') if method == "Select executable path" else ""
            draft[key] = str(Path(path).expanduser().resolve()) if path else ""
            if path and not Path(draft[key]).is_file():
                raise FirewallError("Selected harness executable does not exist.")
            if not path:
                try:
                    if name == "claude":
                        from .harnesses.claude_code.launcher import command_for

                        command_for()  # validates discovery; save the command the launcher resolves
                        found = shutil.which("claude")
                    else:
                        if name == "codex":
                            from .harnesses.codex.launcher import command_for
                        else:
                            from .harnesses.opencode.launcher import command_for
                        found = command_for()[-1]
                    draft[key] = str(Path(found).resolve())
                except (FirewallError, OSError):
                    print(f"{name} discovery unavailable. Use Select executable path if it is installed elsewhere.")
        print(
            f"{name}: "
            + ("found" if found or draft.get(name + "_path") else "install/login may be needed; doctor will check")
        )


def local_models(url):
    from .reviewers.http import read_json

    async def discover():
        async with httpx.AsyncClient() as client:
            return await read_json(client, "GET", url.rstrip("/") + "/api/tags", limit=1024 * 1024, timeout=3)

    try:
        data = asyncio.run(discover())
        return [
            row["name"] for row in data.get("models", []) if isinstance(row, dict) and isinstance(row.get("name"), str)
        ]
    except (ValueError, OSError, httpx.HTTPError):
        print("Ollama discovery unavailable. Start Ollama and download the chosen model before use.")
        return []


def reviewer_step(draft):
    previous = dict(draft)
    provider = choose("Reviewer provider", list(PROVIDERS), draft.get("supervisor_provider"))
    if provider != draft.get("supervisor_provider"):
        for field in FIELDS:
            if field.startswith("supervisor_") and field not in KEPT_ON_PROVIDER_CHANGE:
                draft.pop(field, None)
    draft["supervisor_provider"] = provider
    secret = None
    if provider == "ollama":
        from .token_count import OLLAMA_VERSION

        print(
            f"Reference-tested Ollama: {OLLAMA_VERSION}. Compatible older/newer servers are accepted. Model discovery performs no inference."
        )
        url = required("Ollama URL", draft.get("supervisor_url") or "http://127.0.0.1:11434")
        parsed = httpx.URL(url)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.host
            or parsed.userinfo
            or parsed.query
            or parsed.fragment
        ):
            raise FirewallError("Ollama URL requires HTTP(S) without credentials, query or fragment.")
        draft["supervisor_url"] = url.rstrip("/")
        from .reviewers.factory import FINE_TUNED_MODEL, FINE_TUNED_RESOURCES, SMALL_MODEL_WARNING

        models = local_models(url)
        offered = [FINE_TUNED_MODEL] if FINE_TUNED_MODEL and FINE_TUNED_MODEL not in models else []
        names = {}
        if FINE_TUNED_MODEL:
            names[FINE_TUNED_MODEL] = f"{FINE_TUNED_MODEL} (Recommended: fine-tuned firewall reviewer)"
            print(f"{FINE_TUNED_MODEL} is the fine-tuned firewall reviewer (recommended). {FINE_TUNED_RESOURCES}")
        print(SMALL_MODEL_WARNING)
        if models or offered:
            model = choose(
                "Reviewer model", [*offered, *models, "Enter another model"], draft.get("supervisor_model"), names
            )
        else:
            model = "Enter another model"
        if model == "Enter another model":
            model = required("Reviewer model name", draft.get("supervisor_model", ""))
        draft["supervisor_model"] = model
        if model not in models:
            print(f"Download with ollama pull {model}. Download size depends on the selected tag.")
            if shutil.which("ollama") and yes("Download now? This may use several GB of disk and network"):
                environment = {**os.environ, "OLLAMA_HOST": draft["supervisor_url"]}
                if subprocess.call([shutil.which("ollama"), "pull", model], env=environment) != 0:
                    raise FirewallError("Model download failed or was interrupted. Settings were not saved.")
        for field in ("env_file", "key_env", "credential_ref", "region", "format", "calibration"):
            draft["supervisor_" + field] = ""
    else:
        print(
            "Hosted review sends operator policy, retained session history and exact tool arguments to the selected endpoint."
        )
        if not yes("Use a hosted reviewer"):
            raise KeyboardInterrupt
        draft["supervisor_region"] = (
            required("AWS region", draft.get("supervisor_region") or "us-east-1") if provider == "bedrock" else ""
        )
        from .reviewers.hosted import endpoint

        default_url = draft.get("supervisor_url") or (
            endpoint(provider, None, draft["supervisor_region"] or "us-east-1")
            if provider != "openai-compatible"
            else ""
        )
        draft["supervisor_url"] = required("Reviewer HTTPS base URL", default_url)
        draft["supervisor_model"] = required("Hosted model ID", draft.get("supervisor_model", ""))
        draft["supervisor_format"] = choose(
            "Response format",
            ["json_schema", "json_object", "text"],
            draft.get("supervisor_format") or ("json_schema" if provider == "mistral" else "json_object"),
        )
        draft["supervisor_calibration"] = ""
        endpoint(provider, draft["supervisor_url"], draft["supervisor_region"] or "us-east-1")
        choices = ["Environment variable", "OS credential store"]
        # A retained credential is valid only for the same provider and endpoint.
        same_destination = (
            previous.get("supervisor_provider") == provider
            and previous.get("supervisor_url") == draft["supervisor_url"]
            and previous.get("supervisor_region", "") == draft["supervisor_region"]
        )
        if same_destination and any(
            previous.get("supervisor_" + key) for key in ("key_env", "env_file", "credential_ref")
        ):
            choices.insert(0, "Keep existing credential")
        method = choose("Reviewer credential", choices)
        if method == "OS credential store":
            try:
                credentials.backend()
            except FirewallError as error:
                print(str(error))
                method = choose("Credential storage unavailable", ["Environment variable", "Cancel"])
                if method == "Cancel":
                    raise KeyboardInterrupt from None
        if method != "Keep existing credential":
            draft.update(supervisor_env_file="", supervisor_key_env="", supervisor_credential_ref="")
            if method == "Environment variable":
                name = required("Environment-variable name (enter the name only)", KEY_ENVIRONMENTS[provider])
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", name):
                    raise FirewallError("Invalid environment-variable name.")
                draft["supervisor_key_env"] = name
                if not os.getenv(name):
                    print("That variable is not set in this terminal. Set it before launching the firewall.")
            else:
                secret = getpass.getpass("Paste/type the reviewer API key (hidden), then press Enter: ")
                if not secret.strip() or "\n" in secret or "\r" in secret:
                    raise FirewallError("API key must be a nonempty single line.")
                draft["supervisor_credential_ref"] = uuid.uuid4().hex
    create_reviewer(None, draft)  # Static destination/model validation, no inference.
    return secret


def policy_step(draft, text=None):
    path = Path(draft["policy"]) if draft.get("policy") and text is None else None
    if text is None:
        text = (
            read_small(path, label="operator policy")
            if path
            else files("coding_agent_firewall_proxy")
            .joinpath("templates/starter-policy.md")
            .read_text(encoding="utf-8")
        )
    print("\nOperator policy\n" + text)
    print("Policy Markdown guides review. Standing ALLOW skips review; matching DENY prevents release.")
    options = ["Keep this policy", "Edit policy draft", "Select existing policy file"]
    option = choose("Policy", options)
    if option == "Select existing policy file":
        path = Path(required("Policy file path")).expanduser().resolve()
        text = read_small(path, label="operator policy")
        print(text)
    elif option == "Edit policy draft":
        text = edit_draft(text, ".md")
        path = None
    draft["policy"] = str(path) if path else ""
    return text if path is None else None


def pack_step(rules):
    """Recommend permission packs; the user's choice is applied as labelled rules."""
    from .permission_packs import PACKS, apply_packs, recommended_packs, selected_packs

    current = selected_packs(rules)
    default = current or recommended_packs()
    print(
        "\nRecommended permission packs"
        + (" (your current selection is pre-selected):" if current else " (recommended packs are pre-selected):")
    )
    previous = None
    for pack in PACKS.values():
        print(f"- {pack['title']}{' [recommended]' if pack['recommended'] else ''}")
        if pack["description"] != previous:  # Related packs share one explanation.
            print("  " + pack["description"])
        previous = pack["description"]
    chosen = choose_packs({name: pack["title"] for name, pack in PACKS.items()}, default)
    if chosen == current:
        return rules, False
    return apply_packs(rules, chosen), True


def show_rules(rules):
    from .permission_packs import PACKS, selected_packs

    packs = selected_packs(rules)
    print("\nPermission packs: " + (", ".join(PACKS[name]["title"] for name in packs) if packs else "none"))
    own = {bucket: [rule for rule in rules.get(bucket, []) if "pack" not in rule] for bucket in BUCKETS}
    print("Your own rules:\n" + json.dumps(own, indent=2))


def rule_editor(old):
    """Ask for one rule. Returns None when the user declines the scope."""
    tool = required("Exact tool name (for example Bash, PowerShell, shell, Read)", old.get("tool", ""))
    kind = choose("Tool kind", ["function", "custom"], old.get("kind", "function"))
    match = choose(
        "Match scope",
        [
            "Command prefix (plain commands only)",
            "Command pattern (regular expression)",
            "Command equals",
            "Path inside workspace",
            "File names (glob patterns)",
            "Exact arguments JSON",
            "Field constraints JSON",
            "Entire tool",
        ],
    )
    rule = {"tool": tool, "kind": kind}
    if match.startswith("Command prefix"):
        print("Matches one plain command only: no quotes, pipes, separators, redirection or variables.")
        rule["command"] = {"prefix": required("Leading command words, e.g. git status").split()}
    elif match.startswith("Command pattern"):
        print("Case-insensitive regular expression searched anywhere in the command text.")
        rule["command"] = {"pattern": required("Pattern")}
    elif match == "Command equals":
        rule["constraints"] = {"command": {"equals": required("Exact command")}}
    elif match == "Path inside workspace":
        print("Matches known read/search tools when every target path resolves inside the workspace.")
        rule["path"] = {"scope": "workspace"}
    elif match.startswith("File names"):
        names = [name.strip() for name in required("Comma-separated file-name patterns, e.g. .env, *.pem").split(",")]
        rule["path"] = {"names": [name for name in names if name]}
    elif match == "Exact arguments JSON":
        rule["arguments"] = json.loads(
            required("Arguments JSON", dumps(old["arguments"]) if "arguments" in old else "")
        )
    elif match == "Field constraints JSON":
        rule["constraints"] = json.loads(required('Constraints JSON, e.g. {"path":{"equals":"notes.txt"}}'))
    elif not yes("This matches every call to this exact tool, regardless of task. Save this scope"):
        return None
    return rule


def rule_step(draft, existing=None):
    path = Path(draft["rules"]) if draft.get("rules") else None
    rules = (
        json.loads(existing)
        if existing is not None
        else json.loads(read_small(path))
        if path
        else copy.deepcopy(DEFAULT_RULES)
    )
    validate_rules(rules)
    print("\nRules match tool identities with optional workspace paths, file names, command prefixes, command")
    print("patterns or exact argument values. Precedence is DENY, CONFIRM, ASK, ALLOW. ASK and unmatched calls")
    print("go to model review; CONFIRM always asks you. A rule applies only to the matching harness tool identity.")
    rules, packs_changed = pack_step(rules)
    changed = path is None or existing is not None or packs_changed
    while True:
        show_rules(rules)
        option = choose(
            "Permissions",
            [
                "Continue",
                "Choose permission packs",
                "Add rule",
                "Edit rule",
                "Remove rule",
                "Show all rules",
                "Select existing rules file",
                "Try sample action",
            ],
        )
        if option == "Continue":
            draft["rules"] = "" if changed else str(path)
            return json.dumps(rules, indent=2) + "\n" if changed else None
        if option == "Choose permission packs":
            rules, packs_changed = pack_step(rules)
            changed = changed or packs_changed
            continue
        if option == "Show all rules":
            print(json.dumps(rules, indent=2))
            continue
        if option == "Select existing rules file":
            path = Path(required("Permissions JSON path")).expanduser().resolve()
            rules = json.loads(read_small(path))
            validate_rules(rules)
            changed = False
            continue
        if option == "Try sample action":
            from .contracts import Action

            tool = required("Exact tool name")
            arguments = json.loads(required("Arguments JSON (object for function, string for custom)"))
            kind = "function" if isinstance(arguments, dict) else "custom"
            action = Action("sample", tool, kind, arguments, {})
            action.validate()
            here = os.path.realpath(os.getcwd())
            print(
                "Result: "
                + Policy(rules, "", "sample", here, here).decide(action)
                + " (the current directory is used as the workspace)"
            )
            continue
        print(
            "allow: run without review · ask: model review · deny: always blocked · "
            "confirm: always ask me (no model review)"
        )
        bucket = choose("Rule list", ["allow", "ask", "deny", "confirm"])
        index = None
        if option in ("Edit rule", "Remove rule"):
            own = [i for i, rule in enumerate(rules.get(bucket, [])) if "pack" not in rule]
            if not own:
                print("This list has no rules of your own. Use Choose permission packs to change packs.")
                continue
            selected = choose("Select rule", [str(i + 1) + ". " + dumps(rules[bucket][i]) for i in own])
            index = int(selected.split(".", 1)[0]) - 1
        if option == "Remove rule":
            del rules[bucket][index]
        else:
            rule = rule_editor(rules[bucket][index] if index is not None else {})
            if rule is None:
                continue
            candidate = copy.deepcopy(rules)
            if "path" in rule or "command" in rule or bucket == "confirm":
                candidate["version"] = 2
            candidate.setdefault(bucket, [])
            if index is None:
                candidate[bucket].append(rule)
            else:
                candidate[bucket][index] = rule
            try:
                validate_rules(candidate)
            except FirewallError as error:
                print(str(error))
                continue
            rules = candidate
        changed = True


def summary(draft):
    print("\nConfiguration preview")
    for key, value in draft.items():
        if key not in ("version", "supervisor_credential_ref"):
            print(f"  {key} = {value}")
    if draft.get("supervisor_credential_ref"):
        print("  credential = OS credential reference")
    from .contracts import input_token_limit

    limit = input_token_limit(draft.get("supervisor_context_limit"))
    print("  Reviewer context limit: " + context_limit_meaning(limit))
    for field, variable in FIELDS.items():
        if variable in os.environ:
            print(f"  Override active: {variable} overrides saved {field} on fresh launches.")
    print(
        "Explicit flags > saved session > process environment > saved defaults. Existing sessions retain their bindings."
    )


def approval_step(draft):
    print("\nStanding ALLOW skips review; deterministic DENY cannot be overridden in chat.")
    print("ask requires human confirmation after review. auto runs a PASS on its own when its score is above the gate.")
    print(
        "Model evaluation is a recommendation, not a permission gate. Missing score data, BLOCK and uncertain verdicts request confirmation."
    )
    draft["supervisor_approval_mode"] = choose(
        "Reviewed actions", ["ask", "auto"], draft.get("supervisor_approval_mode", "ask")
    )
    if draft["supervisor_approval_mode"] == "auto":
        gate_step(draft)


GATE_CHOICES = ("0.98", "0.95", "0.92", "0.85", "0.75", "0.5")
GATE_NAMES = {
    "0.98": "0.98: runs only the most certain PASS on its own; asks you most often",
    "0.95": "0.95: asks you more often",
    "0.92": "0.92 (Recommended default)",
    "0.85": "0.85: runs more on its own; more risk of running something you would refuse",
    "0.75": "0.75: runs most PASS answers on its own; higher risk",
    "0.5": "0.5: runs every PASS on its own; highest risk",
}


def gate_step(draft):
    from .contracts import pass_gate

    current = str(pass_gate(draft.get("supervisor_pass_gate")))
    print("\nAutomatic approval gate: a PASS runs on its own only when its score is strictly above the gate.")
    print(
        "A higher gate asks you more often; a lower gate runs more actions without asking, including more "
        "that you would have refused. BLOCK and missing scores always ask, whatever the gate."
    )
    options = [*GATE_CHOICES, *([current] if current not in GATE_CHOICES else []), "Enter another value"]
    choice = choose("Automatic approval gate", options, current, GATE_NAMES)
    if choice == "Enter another value":
        choice = required("Gate (0.5 up to, not including, 1)", current)
    draft["supervisor_pass_gate"] = str(pass_gate(choice))


CONTEXT_CHOICES = (16_384, 32_768, 49_152, 65_536, 131_072)


def context_step(draft):
    from .contracts import INPUT_TOKEN_LIMIT, input_token_limit

    current = input_token_limit(draft.get("supervisor_context_limit"))
    print("\nHow much of a session the reviewer can read.")
    print(context_limit_meaning(current))
    options = sorted({*CONTEXT_CHOICES, current})
    names = {
        str(limit): f"{limit // 1024}K tokens"
        + (" (Recommended default)" if limit == INPUT_TOKEN_LIMIT else "")
        + f": about {tool_calls_for(limit)} tool calls"
        for limit in options
    }
    choice = int(choose("Reviewer context limit", [str(limit) for limit in options], str(current), names))
    draft["supervisor_context_limit"] = str(choice)
    if choice != current:
        print(context_limit_meaning(choice))


def wizard():
    original = load_settings()
    draft = {"version": 1, **original}
    buffers = {"policy": None, "rules": None}
    secrets = {}
    steps = [
        ("Harnesses", harness_step),
        ("Reviewer", reviewer_step),
        ("Policy", lambda config: policy_step(config, text=buffers["policy"])),
        ("Permissions", lambda config: rule_step(config, existing=buffers["rules"])),
        ("Approvals", approval_step),
        ("Session size", context_step),
    ]

    def perform(index):
        title, callback = steps[index]
        while True:
            step_heading(index + 1, title)
            candidate = copy.deepcopy(draft)
            try:
                value = callback(candidate)
            except (FirewallError, ValueError, OSError, httpx.HTTPError) as error:
                message = (
                    str(error) if isinstance(error, FirewallError) else "Check the entered path, JSON or endpoint."
                )
                print("This step could not be completed. " + message)
                if choose("Continue setup", ["Retry this step", "Cancel setup"]) == "Cancel setup":
                    raise KeyboardInterrupt from None
                continue
            draft.clear()
            draft.update(candidate)
            if title == "Reviewer" and value is not None:
                secrets[draft["supervisor_credential_ref"]] = value
            if title == "Policy":
                buffers["policy"] = value
            if title == "Permissions":
                buffers["rules"] = value
            return

    for index in range(len(steps)):
        perform(index)
    while True:
        step_heading(len(steps) + 1, "Review and save")
        staged_files = []
        for field, suffix in (("policy", ".md"), ("rules", ".json")):
            text = buffers[field]
            if text is not None:
                name = "policy" if field == "policy" else "permissions"
                path = config_directory() / (name + suffix)
                if path.exists():
                    path = config_directory() / (name + "-" + uuid.uuid4().hex + suffix)
                draft[field] = str(path.resolve())
                staged_files.append((path, text))
        summary(draft)
        options = ["Save configuration", *["Change " + title.lower() for title, _ in steps], "Cancel setup"]
        option = choose("Finish configuration", options)
        if option == "Cancel setup":
            print("Configuration canceled.")
            return 0
        if option == "Save configuration":
            break
        perform(options.index(option) - 1)
    secret = secrets.get(draft.get("supervisor_credential_ref"))
    commit_configuration(draft, original, staged_files, secret)
    if model_memory.local_model(original) not in (None, model_memory.local_model(draft)):
        model_memory.report(model_memory.release(original), original, "Previous reviewer model")
    print("\nSaved settings: " + str(config_directory() / "settings.json"))
    print("Policy: " + draft["policy"] + "\nPermissions: " + draft["rules"])
    print("Policy/rules edits are checked live. Relaunch to apply reviewer and approval settings.")
    for harness in draft["harnesses"]:
        print("Launch: coding-agent-firewall " + harness)
        print(
            "Activity: coding-agent-firewall "
            + harness
            + (" hooks" if harness in ("codex", "claude") else "")
            + " status --watch"
        )
    print("Run coding-agent-firewall doctor to check availability. Run configure to revisit every setting.")
    return 0


def commit_configuration(draft, original, staged_files, secret):
    from .harnesses.components.locking import run_lock

    with run_lock(config_directory(), name="setup.lock"):
        if load_settings() != original:
            raise FirewallError("Another setup changed the settings. Run configure again.")
        created = []
        key_saved = False
        try:
            for path, text in staged_files:
                if path.exists():
                    raise FirewallError("A draft destination appeared during setup. Run configure again.")
                atomic_write(path, text)
                created.append(path)
            Policy.load(Path(draft["rules"]), Path(draft["policy"]))
            if secret is not None:
                credentials.write(draft, secret)
                key_saved = True
            save_settings(draft)
        except BaseException:
            if key_saved:
                credentials.delete(draft)
            for path in created:
                path.unlink(missing_ok=True)
            raise


def doctor(args):
    launch_defaults(args)
    draft = {field: getattr(args, field) for field in FIELDS if getattr(args, field, None) is not None}
    saved = load_settings()
    print("Settings file: " + str(config_directory() / "settings.json"))
    if not saved:
        print("No saved setup. Run coding-agent-firewall setup.")
    summary(draft)
    failures = 0
    try:
        Policy.load(
            Path(draft["rules"]) if draft.get("rules") else None, Path(draft["policy"]) if draft.get("policy") else None
        )
        print("Policy and permissions: valid")
    except (FirewallError, OSError, ValueError):
        failures += 1
        print("Policy or permissions invalid/unreadable. Run configure.")
    for harness in saved.get("harnesses", []):
        try:
            if harness == "codex":
                from .harnesses.codex.launcher import compatible, command_for, native_info

                info = native_info(command_for(saved.get("codex_path") or None), dict(os.environ))
                valid = info["login"] == "chatgpt" and compatible(info)
                print(
                    f"Codex CLI/login: {'interfaces available; native hook trust is still required' if valid else 'missing native hooks/isolation or ChatGPT login; run codex --help and codex login status'}"
                )
            elif harness == "opencode":
                from .harnesses.opencode.launcher import command_for, verify_version

                verify_version(command_for(saved.get("opencode_path") or None))
                valid = True
                print(
                    "OpenCode: V2 CLI found; launch checks actual plugin registration. Provider login remains managed by OpenCode"
                )
            else:
                from .harnesses.claude_code.hooks import MINIMUM_VERSION
                from .harnesses.claude_code.launcher import command_for as claude_command, installed_version

                version = installed_version(claude_command(saved.get("claude_path") or None), dict(os.environ))
                valid = version is not None and version >= MINIMUM_VERSION
                print(
                    "Claude Code: "
                    + (
                        "hooks available; launch with coding-agent-firewall claude"
                        if valid
                        else "version "
                        + ".".join(map(str, MINIMUM_VERSION))
                        + " or newer is required; run claude update"
                    )
                )
            failures += int(not valid)
        except (FirewallError, OSError, subprocess.TimeoutExpired):
            failures += 1
            print(harness + ": unavailable or unsupported; check installation and executable path")

    async def check():
        async with httpx.AsyncClient() as client:
            reviewer = create_reviewer(client, draft)
            counter = await reviewer.context_counter()
            from .supervisor import status_text, messages_for

            print(status_text(reviewer.deployment))
            if args.live:
                print("Sending a synthetic review to the selected model. Hosted inference may incur charges.")
                messages = messages_for("doctor", Policy.load(None, None), [], {}, counter=counter)
                result = await reviewer.review(messages)
                print("Live response: " + (result.recommendation or "unavailable"))
                return result.recommendation is not None
            return counter is not None

    try:
        failures += int(not asyncio.run(check()))
    except (FirewallError, ValueError, OSError, httpx.HTTPError):
        failures += 1
        print("Reviewer unavailable. Check model, endpoint and credential selection with configure.")
    print("Checks do not qualify model quality or verify native tool coverage.")
    return 1 if failures else 0


def main(argv):
    parser = argparse.ArgumentParser(prog="coding-agent-firewall")
    parser.add_argument("command", choices=("setup", "configure", "doctor"))
    parser.add_argument(
        "--live", action="store_true", help="doctor only: consent to one synthetic model review, potentially billable"
    )
    parser.add_argument("--supervisor-url")
    parser.add_argument("--supervisor-model")
    parser.add_argument("--rules")
    parser.add_argument("--policy")
    add_arguments(parser)
    args = parser.parse_args(argv)
    try:
        if args.command == "doctor":
            return doctor(args)
        if args.live or any(getattr(args, field, None) is not None for field in FIELDS):
            parser.error("Setup/configure uses the full wizard. Use reviewer overrides with doctor or a launcher.")
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            parser.error(
                "Setup/configure needs an interactive terminal. Existing launcher flags/environment variables support automation."
            )
        print("Full firewall configuration. Ctrl+C cancels before saving. Existing values are shown in brackets.")
        return wizard()
    except (KeyboardInterrupt, EOFError):
        print("\nConfiguration canceled.")
        return 130
    except (FirewallError, ValueError, OSError, httpx.HTTPError) as error:
        reason = (
            str(error)
            if isinstance(error, FirewallError)
            else "Check paths, JSON, endpoint/model and OS credential availability."
        )
        print("Configuration failed. " + reason, file=sys.stderr)
        print("Settings file: " + str(config_directory() / "settings.json"), file=sys.stderr)
        return 1
