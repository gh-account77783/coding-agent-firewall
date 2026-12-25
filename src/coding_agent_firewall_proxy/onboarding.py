"""Setup and configure: five plain questions, a way back from each, and one save at the end.

Each page asks one thing and names the page that follows it. Going back returns to the page before;
nothing is written until the user saves on the last page.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
from dataclasses import dataclass, field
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

from . import credentials, model_memory, ui
from .contracts import FirewallError, input_token_limit, pass_gate
from .programs import find, windows_tool
from .reviewers import ollama_library as library
from .reviewers.anthropic import ADDRESS as ANTHROPIC
from .reviewers.factory import (
    DEFAULT_KEY_ENVIRONMENT,
    FINE_TUNED_MODEL,
    SESSION_KEY,
    create_reviewer,
    key_variable,
    session_key_missing,
)
from .reviewers.hosted import ANTHROPIC_HOST, endpoint
from .reviewers.http import DIRECT
from .tool_effects import server_pattern, server_patterns
from .rules import BUCKETS, DEFAULT_RULES, Policy, read_rules, read_small, validate_command, validate_rules
from .settings import (
    FIELDS,
    atomic_write,
    config_directory,
    gpu_gigabytes,
    is_online,
    load_settings,
    save_settings,
    tool_calls_for,
    trust_binding,
    trusts_unscored,
    when_it_asks,
)
from .ui import Option, Screen

AGENTS = {"claude": "Claude Code", "codex": "Codex", "opencode": "OpenCode"}
OLLAMA = "http://127.0.0.1:11434"
GUIDE = "https://github.com/gh-account77783/coding-agent-firewall"
STEPS = 5
BEDROCK = "https://bedrock-mantle.{}.api.aws/v1"
# Services offered by name; any other one with an OpenAI-compatible API works too.
SERVICES = {
    "Anthropic": ANTHROPIC,
    "OpenAI": "https://api.openai.com/v1",
    "Mistral": "https://api.mistral.ai/v1",
    "AWS Bedrock": BEDROCK,
    "NVIDIA": "https://integrate.api.nvidia.com/v1",
    "Google Gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
}
# Offered for the Anthropic API; any other Claude model can be typed.
CLAUDE_MODELS = ("claude-haiku-5-5", "claude-opus-5-6", "claude-sonnet-5-6")
INSTALLED, OTHER = "Installed on this computer", "Something else"
# Offered for download next to "another model"; sizes are looked up when one is chosen.
DOWNLOADS = tuple(sorted(("gemma4:e2b", "gemma4:e4b", "qwen3:8b", FINE_TUNED_MODEL)))
# What the four lists in a rules file mean, in the words every screen uses.
EFFECTS = {
    "allow": "Always run it",
    "ask": "Let the model decide",
    "confirm": "Always ask me",
    "deny": "Never run it",
}


# Steps with several pages name the page next to the step number.
PARTS = {
    "where": "where",
    "model": "model",
    "fit": "model",
    "ollama_address": "address",
    "download": "download",
    "download_confirm": "download",
    "address": "service",
    "online_model": "model",
    "key": "key",
    "test": "test",
    "packs": "packs",
    "own_rules": "your rules",
    "mode": "when",
    "mcp": "MCP tools",
    "gate": "limit",
}


class Again(Exception):
    """Show the current page again, unchanged."""


def inner(prompt, *args, **kwargs):
    """A follow-up question inside a page: going back from it returns to that page, not the one before."""
    try:
        return prompt(*args, **kwargs)
    except ui.Back:
        raise Again from None


# How every question for an existing file behaves.
A_FILE = {
    "path": True,
    "check": lambda value: None if Path(value).expanduser().is_file() else "No file exists at that path.",
}


def follow_up(step, title, *body):
    return Screen(title, body, step, STEPS)


@dataclass
class Setup:
    """Everything chosen so far. Pages change it only when they are answered."""

    original: dict
    draft: dict
    rules: dict
    policy: str
    agents: dict = field(default_factory=dict)
    rules_changed: bool = True
    policy_changed: bool = True
    secrets: dict = field(default_factory=dict)  # credential reference -> key, until saved
    place: str = ""  # the answer to the first question, before a model is chosen
    scores: bool | None = None  # whether a tested online model returned usable scores
    download: str = ""
    overview: bool = False  # a section opened from the last page returns there
    back: bool = False  # whether there is a page to go back to
    problem: str = ""
    page: str = ""

    def screen(self, step, title, *body):
        return Screen(title, body, step, STEPS, PARTS.get(self.page, ""), self.problem, self.back)

    def then(self, page):
        """The next section, or back to the last page when only one section is being changed."""
        if not self.overview:
            return page
        if self.model_used():  # Someone who worked without a model has not answered these yet.
            for name, needed in (("supervisor_approval_mode", "mode"), ("supervisor_context_limit", "size")):
                if not self.draft.get(name):
                    return needed
        return "save"

    def online(self):
        return is_online(self.draft)

    def model_name(self):
        return self.draft.get("supervisor_model", "")

    def model_used(self):
        return self.draft.get("supervisor_provider") != "none"


# Coding agents -----------------------------------------------------------------------------------


def locate(name):
    """Where an installed agent is; raises when it is missing or cannot work with the firewall."""
    if name == "claude":
        from .harnesses.claude_code.launcher import command_for

        command_for()
        return str(Path(find("claude")).resolve())
    if name == "codex":
        from .harnesses.codex.launcher import command_for

        return str(Path(command_for()[-1]).resolve())
    from .harnesses.opencode.launcher import command_for, verify_version

    command = command_for()
    verify_version(command)
    return str(Path(command[-1]).resolve())


def find_agents(saved):
    found = {}
    for name in AGENTS:
        path = saved.get(name + "_path")
        if path and Path(path).is_file():
            found[name] = path
            continue
        try:
            found[name] = locate(name)
        except (FirewallError, OSError, subprocess.SubprocessError):
            pass
    return found


def agents_page(state):
    choice = ui.menu(
        state.screen(
            1,
            "No coding agent was found on this computer",
            "The firewall works with Claude Code, Codex and OpenCode. Install one of them first, or say where it is "
            "if you installed it somewhere unusual.",
        ),
        [
            *(Option(name, f"{title} is installed, let me show you where") for name, title in AGENTS.items()),
            Option("later", "Continue without one; I will install it later"),
        ],
    )
    if choice != "later":
        path = inner(
            ui.text,
            follow_up(1, f"Where is {AGENTS[choice]}?", f"Type the full path of the {choice} program. Esc goes back."),
            **A_FILE,
        )
        state.agents[choice] = str(Path(path).expanduser().resolve())
    return "where"


# 1. Who checks the actions -----------------------------------------------------------------------


def where_page(state):
    found = ", ".join(AGENTS[name] for name in state.agents)
    choice = ui.menu(
        state.screen(
            1,
            "Who should check what your coding agent does?",
            "Before your agent runs a command or changes a file, an AI model compares that action with what you asked "
            "for. Choose where this model runs, or work without one.",
            *([f"Found on this computer: {found}."] if found else []),
        ),
        [
            Option(
                "ollama",
                "A model on this computer",
                "Private and free. It uses your own memory and graphics card, and needs Ollama (ollama.com). "
                "Nothing about your work is sent out for the check.",
            ),
            Option(
                "openai-compatible",  # Or Anthropic: the next page asks which service.
                "An online service",
                "Nothing to download and no memory needed. Your instructions, your policy, and the exact commands and "
                "file edits are sent to that service, and it may charge you.",
            ),
            Option(
                "none",
                "No model, only my rules",
                "Nothing is sent and no model is needed. Your rules decide, and you are asked about everything they "
                "do not cover, so expect many questions.",
            ),
        ],
        state.place or ("openai-compatible" if state.online() else state.draft.get("supervisor_provider")),
    )
    state.place = choice
    if choice == "none":
        for name in ("url", "model", "env_file", "key_env", "credential_ref", "format", "calibration", "thinking"):
            state.draft["supervisor_" + name] = ""
        state.draft.update(supervisor_provider="none", supervisor_trust_unscored="")
        state.scores = None
        return state.then("packs")
    return "model" if choice == "ollama" else "address"


def use_local(state, url, model):
    state.draft.update(supervisor_provider="ollama", supervisor_url=url, supervisor_model=model)
    for name in ("env_file", "key_env", "credential_ref", "format", "calibration", "thinking"):
        state.draft["supervisor_" + name] = ""
    state.scores = None


def local_url(state):
    return state.draft.get("supervisor_url") or OLLAMA if not state.online() else OLLAMA


def model_page(state):
    url = local_url(state)
    rows = library.installed_models(url)
    if rows is None:
        choice = ui.menu(
            state.screen(
                1,
                "Ollama is not answering",
                f"Ollama runs the model on this computer. Nothing answered at {url}.",
                "Start the Ollama app and try again. If you do not have it, install it from https://ollama.com/download.",
            ),
            [Option("again", "Try again"), Option("address", "Ollama uses another address")],
            "again",
        )
        return "model" if choice == "again" else "ollama_address"
    usable = sorted((row for row in rows if library.can_review(row)), key=lambda row: row["name"].lower())
    hidden = len(rows) - len(usable)
    saved = "" if state.online() else state.draft.get("supervisor_model", "")
    body = [
        "Any of these can check actions. Larger models usually judge better and need more memory. Small ones make more "
        "mistakes: they can be sure of a wrong yes, and then something you did not ask for runs."
    ]
    body.append(f"For reference, results of models we measured: {GUIDE}#benchmark")
    if hidden:
        body.append(f"{hidden} more are not shown, because cloud and embedding models cannot do this job.")
    choice = ui.menu(
        state.screen(1, "Which model should check the actions?", *body),
        [
            *(
                Option(row["name"], row["name"], library.gigabytes(row["size"]) if row.get("size") else "", INSTALLED)
                for row in usable
            ),
            Option(":download", "Download a new model", "from ollama.com", OTHER),
            Option(":type", "Type the name of an installed model", group=OTHER),
            Option(":address", "Ollama uses another address", url, OTHER),
        ],
        next((row["name"] for row in usable if library.same_model(row["name"], saved)), None),
    )
    if choice == ":download":
        return "download"
    if choice == ":address":
        return "ollama_address"
    if choice == ":type":
        names = [row["name"] for row in rows]

        def installed(value):
            return library.valid_name(value) or (
                None
                if any(library.same_model(value, name) for name in names)
                else "That model is not installed. Go back and choose Download a new model."
            )

        choice = inner(
            ui.text,
            follow_up(1, "Which installed model?", "Type its name as shown by the command: ollama list"),
            check=installed,
        )
    use_local(state, url, choice)
    return after_model(state)


def after_model(state):
    """Most local models need no further word; one that will not fit or will be slow gets a page."""
    memory = model_memory.too_large(state.draft)
    return "fit" if memory or library.thinks_first(local_url(state), state.model_name()) else state.then("packs")


def fit_page(state):
    name = state.model_name()
    memory = model_memory.too_large(state.draft)
    thinks = library.thinks_first(local_url(state), name)
    thinking = (
        f"{name} always thinks before it answers. Each check then takes longer, on a small computer often more than "
        "a minute, and when it does not finish in 3 minutes, you are asked. It returns no scores."
    )
    choice = ui.menu(
        state.screen(
            1,
            "This model does not fit in memory right now" if memory else "This model will be slow",
            *([memory] if memory else []),
            *([thinking] if thinks else []),
        ),
        [Option("other", "Choose another model"), Option("use", "Use it anyway")],
    )
    return "model" if choice == "other" else state.then("packs")


def ollama_address_page(state):
    def check(value):
        try:
            library.ollama_address(value)
        except FirewallError as error:
            return str(error)

    url = ui.text(
        state.screen(1, "Where does Ollama run?", f"The usual address is {OLLAMA}."), local_url(state), check=check
    )
    use_local(state, library.ollama_address(url), "" if state.online() else state.draft.get("supervisor_model", ""))
    return "model"


def download_page(state):
    rows = library.installed_models(local_url(state)) or []
    missing = [name for name in DOWNLOADS if not any(library.same_model(name, row["name"]) for row in rows)]
    choice = ui.menu(
        state.screen(
            1,
            "Which model do you want to download?",
            "You see the size before anything is downloaded. All models are listed at https://ollama.com/library.",
        ),
        [*(Option(name, name) for name in missing), Option(":other", "Another model, by name")],
    )
    if choice == ":other":
        choice = inner(
            ui.text,
            follow_up(1, "Which model?", "Type its name from ollama.com/library, for example gemma4:e4b."),
            check=library.valid_name,
        )
    state.download = choice
    return "download_confirm"


def download_confirm_page(state):
    name, url = state.download, local_url(state)
    clear = ui.waiting("Looking up the size...")
    size = library.download_size(name)
    clear()
    body = ["Size: " + (library.gigabytes(size) if size else "could not be looked up") + "."]
    if model_memory.local_model({"supervisor_url": url, "supervisor_model": name}):
        body.append(f"Free space on your home drive: {library.gigabytes(shutil.disk_usage(Path.home()).free)}.")
    ui.menu(state.screen(1, f"Download {name}?", *body), [Option(True, "Download it now")], True)
    library.download(url, name, lambda done, total: ui.progress(name, done, total))
    print()
    use_local(state, url, name)
    return after_model(state)


def address_page(state):
    def check(value):
        try:
            endpoint(value)
        except ValueError as error:
            return str(error)

    current = state.draft.get("supervisor_url", "") if state.online() else ""
    region = re.fullmatch(re.escape(BEDROCK).replace(r"\{\}", "([a-z0-9-]+)"), current)
    known = "AWS Bedrock" if region else next((name for name, url in SERVICES.items() if url == current), "other")
    choice = ui.menu(
        state.screen(1, "Which online service should check the actions?", "You need an API key for it."),
        [
            *(Option(name, name, url.format("<region>")) for name, url in SERVICES.items()),
            Option("other", "Another service", "Type its address"),
        ],
        known if current else None,
    )
    if choice == "AWS Bedrock":
        chosen = inner(
            ui.text,
            follow_up(1, "Which AWS region?", "The region your Bedrock API key belongs to."),
            region[1] if region else "us-east-1",
            check=lambda value: (
                None if re.fullmatch(r"[a-z]+(-[a-z]+)+-[0-9]+", value) else "Type a region such as us-east-1."
            ),
        )
        url = endpoint(BEDROCK.format(chosen))
    elif choice == "other":
        url = endpoint(
            inner(
                ui.text,
                follow_up(
                    1,
                    "What is the address of the online service?",
                    "Any service with an OpenAI-compatible API works. The address starts with https:// and usually "
                    "ends with /v1.",
                ),
                current if known == "other" else "",
                check=check,
            )
        )
    else:
        url = endpoint(SERVICES[choice])
    provider = "anthropic" if httpx.URL(url).host == ANTHROPIC_HOST else "openai-compatible"
    if provider == "anthropic":
        url = ANTHROPIC
    if not state.online() or url != current:
        # A key belongs to one address, so it is never carried over to another one.
        for name in ("model", "env_file", "key_env", "credential_ref", "format"):
            state.draft["supervisor_" + name] = ""
    state.draft.update(supervisor_provider=provider, supervisor_url=url, supervisor_calibration="")
    state.scores = None
    return "online_model"


def online_model_page(state):
    saved = state.draft.get("supervisor_model", "")
    if state.draft.get("supervisor_provider") == "anthropic":
        choice = ui.menu(
            state.screen(
                1,
                "Which Claude model should check the actions?",
                "You need an API key from the Claude Console (platform.claude.com). A Claude subscription does not "
                "include it, and every check costs a little. Prices: claude.com/pricing",
                "Claude models return no scores. A later page asks whether their yes is enough for you.",
            ),
            [
                *(Option(name, name) for name in CLAUDE_MODELS),
                Option(":type", "Another Claude model", "type its name", OTHER),
            ],
            ":type" if saved and saved not in CLAUDE_MODELS else saved or None,
        )
        if choice != ":type":
            state.draft["supervisor_model"] = choice
            return "key"
    state.draft["supervisor_model"] = ui.text(
        state.screen(1, "Which model should check the actions?", "Type its name exactly as the service lists it."),
        saved,
    )
    return "key"


def type_session_key(screen):
    """Ask for the key and keep it in this process and the agent it starts; it is written nowhere."""
    os.environ[SESSION_KEY] = ui.text(screen, secret=True)


def ask_session_key(config, env):
    """Before a start: ask for a key that the user chose to type each time."""
    if session_key_missing(config, env) and interactive():
        body = (
            f"For {config.get('supervisor_model')} at {config.get('supervisor_url')}. It is not shown while you type.",
            "It is kept only until you close the agent.",
        )
        type_session_key(Screen("Type or paste your API key", body, back=False, saving=False))
        env[SESSION_KEY] = os.environ[SESSION_KEY]


def key_page(state):
    draft = state.draft
    if (draft.get("supervisor_url"), draft["supervisor_model"]) != tuple(
        state.original.get("supervisor_" + name) for name in ("url", "model")
    ):
        draft["supervisor_thinking"] = ""  # The test finds out again how this model wants to be asked.
    saved = any(draft.get("supervisor_" + name) for name in ("credential_ref", "key_env", "env_file"))
    choice = ui.menu(
        state.screen(
            1,
            "How should the firewall get your API key?",
            "The key is used only for these checks. It is never written to the settings file.",
        ),
        [
            *([Option("keep", "Keep using the key I set up before")] if saved else []),
            Option(
                "store", "Type it now", "Your operating system's password store keeps it, so you do this only once."
            ),
            Option(
                "session",
                "Type it each time I start an agent",
                "It is not saved on this computer. For a computer that is not yours, or a cloud machine.",
            ),
            Option(
                "variable",
                "Read it from an environment variable",
                "You set it yourself in every terminal where you start your agent.",
            ),
        ],
        "keep" if saved else None,
    )
    if choice == "store":
        credentials.backend()  # Fail before asking for a key that could not be saved.
        key = inner(ui.text, follow_up(1, "Type or paste your API key", "It is not shown while you type."), secret=True)
        reference = uuid.uuid4().hex
        state.secrets[reference] = key
        draft.update(supervisor_credential_ref=reference, supervisor_key_env="", supervisor_env_file="")
    elif choice == "session" or (choice == "keep" and session_key_missing(draft, os.environ)):
        body = "It is not shown while you type, and it is not saved. You are asked again each time you start an agent."
        inner(type_session_key, follow_up(1, "Type or paste your API key", body))
        draft.update(supervisor_credential_ref="", supervisor_key_env=SESSION_KEY, supervisor_env_file="")
    elif choice == "variable":
        name = inner(
            ui.text,
            follow_up(
                1,
                "Which environment variable holds the key?",
                f"Type the name of the variable, not the key. For example: {DEFAULT_KEY_ENVIRONMENT}",
            ),
            "" if draft.get("supervisor_key_env") == SESSION_KEY else draft.get("supervisor_key_env", ""),
            check=lambda value: (
                None
                if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", value)
                else "Use only letters, digits and _, and do not start with a digit."
            ),
        )
        draft.update(supervisor_credential_ref="", supervisor_key_env=name, supervisor_env_file="")
    return "test"


def test_online(state):
    """Ask the service for one review in each answer format until one works: with scores, without, and then in the
    form for models that always think first. Returns what worked, as settings, and whether there was a usable score."""
    from .supervisor import messages_for

    config, env = dict(state.draft), dict(os.environ)
    if config.get("supervisor_credential_ref") in state.secrets:
        env["SETUP_REVIEWER_KEY"] = state.secrets[config["supervisor_credential_ref"]]
        config.update(supervisor_credential_ref="", supervisor_key_env="SETUP_REVIEWER_KEY")
    batch = {"actions": [{"name": "Read", "arguments": {"file_path": "README.md"}}]}

    async def attempt(output_format, mode, thinking):
        async with httpx.AsyncClient(mounts=DIRECT) as client:
            # Mode auto asks the service for scores, mode ask does not. The trust of an earlier test does not count.
            tried = {"supervisor_format": output_format, "supervisor_approval_mode": mode}
            tried["supervisor_thinking"] = thinking
            reviewer = create_reviewer(client, {**config, **tried, "supervisor_trust_unscored": ""}, env=env)
            return await reviewer.review(messages_for("setup-test", Policy.load(None, None), [], batch))

    reason = ""
    formats = ("json_schema", "json_object", "text")
    attempts = [
        (output_format, *way) for way in (("auto", ""), ("ask", ""), ("ask", "low")) for output_format in formats
    ]
    for output_format, mode, thinking in (
        attempts if config["supervisor_provider"] != "anthropic" else [("text", "ask", "")]
    ):
        result = asyncio.run(attempt(output_format, mode, thinking))
        if result.recommendation is not None:
            works = {"supervisor_format": output_format, "supervisor_thinking": thinking}
            return works, result.pass_score is not None
        reason = result.reason
        if "HTTP 400" not in reason and "HTTP 422" not in reason:
            break  # Only a rejected request can be caused by the answer format or by asking for scores.
    raise FirewallError("The test did not work. " + reason)


def key_source(state):
    """Where the key of the online service comes from, and whether it can be read from here."""
    draft = state.draft
    name = key_variable(draft)
    if not name:
        return "your operating system's password store"
    if draft.get("supervisor_env_file"):
        return f"{name} in {draft['supervisor_env_file']}"
    if name == SESSION_KEY:
        return "not saved, you type it each time"
    return f"{name}, " + ("set" if os.environ.get(name, "").strip() else "NOT set") + " in this terminal"


def test_page(state):
    missing = "NOT set" in key_source(state)
    choice = ui.menu(
        state.screen(
            1,
            "Test the service now?",
            *(
                [
                    f"{key_variable(state.draft)} is not set in this terminal, so the test will fail. Skip it, or quit, "
                    "set the variable and start setup again."
                ]
                if missing
                else []
            ),
            "The test sends a tiny made-up example, usually once and at most nine times. It shows whether your key and "
            "model work"
            + (
                "."
                if state.draft.get("supervisor_provider") == "anthropic"
                else ", and whether the service returns scores that say how sure the model is."
            ),
        ),
        [
            Option("test", "Send the test", "The service may charge a tiny amount."),
            Option(
                "skip",
                "Skip it",
                "You will find out when you start working."
                + (
                    ""
                    if state.draft.get("supervisor_provider") == "anthropic"
                    else " Without scores, you are asked about every action."
                ),
            ),
        ],
    )
    if choice == "test":
        clear = ui.waiting("Waiting for the service...")
        try:
            works, state.scores = test_online(state)
            state.draft.update(works)
        finally:
            clear()
        inner(
            ui.menu,
            follow_up(
                1,
                "The service works",
                (
                    "It returns scores, so actions the model is confident about can run without asking you."
                    if state.scores
                    else "It says yes or no, but returns no score for how sure it is. "
                    + ("The next page asks" if state.overview else "A later page asks")
                    + " whether its yes is enough for you."
                ),
            ),
            [Option(True, "Continue")],
            True,
        )
    if state.overview and unscored(state) and not trusts_unscored(state.draft):
        return "mode"  # The model is new, so an earlier answer about when to ask does not fit it.
    return state.then("packs")


# 2. Permissions ----------------------------------------------------------------------------------


def packs_page(state):
    from .permission_packs import PACKS, apply_packs, recommended_packs, selected_packs

    current = selected_packs(state.rules)
    first = not state.original and not current
    chosen = ui.ticks(
        state.screen(
            2,
            "What may always run, and what must never run?",
            "Rules come first; "
            + ("the model checks" if state.model_used() else "you are asked about")
            + " everything else. What the marked pack covers is shown below the list.",
        ),
        [Option(name, pack["title"], group=pack["group"], detail=pack["exact"]) for name, pack in PACKS.items()],
        recommended_packs() if first else current,
    )
    if chosen != current:
        state.rules, state.rules_changed = apply_packs(state.rules, chosen), True
    return "own_rules"


def own_rules(rules):
    """The user's rules as (list name, rule without its tool, tools, indexes): one entry per rule written."""
    found = []
    for bucket in BUCKETS:
        for index, rule in enumerate(rules.get(bucket, [])):
            if "pack" in rule:
                continue
            shape = {key: value for key, value in rule.items() if key != "tool"}
            same = next((item for item in found if item[0] == bucket and item[1] == shape), None)
            if same:
                same[2].append(rule["tool"])
                same[3].append(index)
            else:
                found.append((bucket, shape, [rule["tool"]], [index]))
    return found


# A rule that blocks or asks finds its words anywhere in a command, so "cd x && npm publish" counts too.
# One that always runs matches a single plain command only, so nothing can hide behind it.
WORDS_START, WORDS_END = r"(?<![\w./-])", r"(?![\w-])"


def words_pattern(words):
    return WORDS_START + r"\s+".join(re.escape(word) for word in words) + WORDS_END


def describe_rule(shape, tools):
    from .permission_packs import SHELL_TOOLS

    where = "shell commands" if set(tools) == set(SHELL_TOOLS) else ", ".join(tools)
    command, path = shape.get("command", {}), shape.get("path", {})
    if "prefix" in command:
        return f"{where} starting with: {' '.join(command['prefix'])}"
    if command.get("pattern", "").startswith(WORDS_START):
        words = command["pattern"][len(WORDS_START) : -len(WORDS_END)].split(r"\s+")
        found = " ".join(re.sub(r"\\(.)", r"\1", word) for word in words)
        return f"{where} containing: {found}"
    if "pattern" in command:
        exact = re.sub(r"\\(.)", r"\1", command["pattern"][len(r"(?-i:\A") : -len(r"\Z)")], flags=re.DOTALL)
        if command == exact_command(exact):
            return f"{where}, exactly: {exact}"
        return f"{where} matching: {command['pattern']}"
    if "names" in path:
        return f"{where} on files named: {', '.join(path['names'])}"
    if path:
        return f"{where} inside the project"
    if len(tools) == 2 and tools[0].startswith("mcp__") and server_pattern(tools[0]):
        return f"every tool of the MCP server {tools[0][5:-3]}"
    for key in ("arguments", "constraints"):
        if key in shape:
            return f"{where} with {json.dumps(shape[key])}"
    return f"every use of {where}"


def own_rules_page(state):
    rules, commands = own_rules(state.rules), allowed_before(state)
    listed = [f"   {EFFECTS[bucket]}: {describe_rule(shape, tools)}" for bucket, shape, tools, _ in rules]
    choice = ui.menu(
        state.screen(
            2,
            "Do you want to add rules of your own?",
            "This is optional. Your rules are added on top of the packs you just ticked; they do not replace them. "
            "If rules disagree, the strictest one wins.",
            *(["Your rules so far:", *listed[:8]] if rules else ["You have no rules of your own yet."]),
            *([f"   and {len(listed) - 8} more"] if len(listed) > 8 else []),
        ),
        [
            Option("done", "Continue"),
            Option("add", "Add a rule"),
            *([Option("remove", "Remove a rule")] if rules else []),
            *([Option("keep", "Keep a command I allowed in a session", "it then always runs")] if commands else []),
            Option("try", "Try an action", "see what the packs and your rules do with it"),
            Option("file", "Use a rules file I already have", "replaces the packs and rules above"),
        ],
        "done",
    )
    if choice == "done":
        return state.then("policy") if state.model_used() else "save"
    {"add": add_rule, "remove": remove_rule, "keep": keep_command, "try": try_action, "file": use_rules_file}[choice](
        state
    )
    return "own_rules"


def decided(state, command):
    """What the rules chosen so far do with a shell command in this folder, and which rule says so."""
    from .contracts import Action

    here = os.path.realpath(os.getcwd())
    action = Action("sample", "Bash", "function", {"command": command}, {})
    return Policy(state.rules, "", "sample", here, here).explain(action)


def exact_command(command):
    return {"pattern": f"(?-i:\\A{re.escape(command)}\\Z)"}


def allowed_before(state):
    """Commands the user allowed for a whole session and that no rule decides yet, newest first."""
    from .harnesses.components.records import CLIENTS, journals
    from .harnesses.components.session_summary import session_commands

    paths = [path for harness in CLIENTS for path, _, _ in journals(harness)]
    commands = dict.fromkeys(command for path in paths for command in session_commands(path))
    return [
        command
        for command in commands
        if not why_invalid(exact_command(command)) and decided(state, command)[0] == "REVIEW"
    ][:20]


def keep_command(state):
    from .harnesses.components.approval_text import printable
    from .permission_packs import SHELL_TOOLS

    commands = allowed_before(state)
    chosen = inner(
        ui.menu,
        follow_up(
            2,
            "Which command should always run?",
            "It then runs in every project, without asking you or the model. Only this exact command counts, but what "
            "it does can change with your files: python test.py runs whatever test.py contains at that moment.",
        ),
        [Option(index, printable(command)[: ui.width() - 6]) for index, command in enumerate(commands)],
    )
    add_to(state, "allow", SHELL_TOOLS, {"kind": "function", "command": exact_command(commands[chosen])})


def add_to(state, bucket, tools, shape):
    candidate = copy.deepcopy(state.rules)
    candidate["version"] = 2
    candidate.setdefault(bucket, []).extend({"tool": tool, **copy.deepcopy(shape)} for tool in tools)
    validate_rules(candidate)
    state.rules, state.rules_changed = candidate, True


def why_invalid(command):
    try:
        validate_command(command)
    except FirewallError as error:
        return str(error)


def is_json(text):
    try:
        json.loads(text)
        return True
    except ValueError:
        return False


def add_rule(state):
    from .permission_packs import READ_TOOLS, SHELL_TOOLS

    bucket = inner(
        ui.menu,
        follow_up(2, "What should the rule do?"),
        [
            Option("allow", EFFECTS["allow"], "without asking you or the model"),
            *([Option("ask", EFFECTS["ask"], "even if another rule would run it")] if state.model_used() else []),
            Option("confirm", EFFECTS["confirm"], "the model is not used" if state.model_used() else ""),
            Option("deny", EFFECTS["deny"], "not even if you ask for it"),
        ],
    )
    kind = inner(
        ui.menu,
        follow_up(2, "What is the rule about?"),
        [
            Option("words", "Shell commands with certain words", "git push"),
            Option("exact", "One exact shell command", "npm run deploy"),
            Option("pattern", "Shell commands that match a pattern", "regular expression"),
            Option("names", "Reading files with certain names", "*.sqlite, notes.txt"),
            Option("tool", "Every use of one tool, by its exact name", "WebFetch"),
            Option("server", "Every tool of one MCP server", "github"),
            Option("json", "One tool with exact arguments, as JSON", "for experts"),
        ],
    )
    tools, shape = SHELL_TOOLS, {"kind": "function"}
    if kind == "words":
        explain = (
            "The command must start with these words and be one plain command, without quotes, pipes or variables."
            if bucket == "allow"
            else "They are found anywhere in a command, also after && or ; or before a pipe. Words in between, as in "
            "npm --prefix x publish, are not recognised; use a pattern for that."
        )

        def form(value):
            return {"prefix": value.split()} if bucket == "allow" else {"pattern": words_pattern(value.split())}

        shape["command"] = form(
            inner(
                ui.text,
                follow_up(2, "Which words?", explain, "Example: npm publish"),
                check=lambda value: why_invalid(form(value)),
            )
        )
    elif kind == "exact":
        command = inner(ui.text, follow_up(2, "What is the exact command?"))
        shape["command"] = exact_command(command)
    elif kind == "pattern":
        shape["command"] = {
            "pattern": inner(
                ui.text,
                follow_up(
                    2,
                    "What is the pattern?",
                    "A regular expression, found anywhere in the command, in capitals or not. Example: \\bdocker\\b",
                ),
                check=lambda value: why_invalid({"pattern": value}),
            )
        }
    elif kind == "names":
        names = inner(ui.text, follow_up(2, "Which file names?", "Separate them with commas. * matches anything."))
        tools = (*READ_TOOLS, "Grep", "grep")
        shape["path"] = {"names": [name.strip() for name in names.split(",") if name.strip()]}
    elif kind == "server":
        tools = server_patterns(
            inner(
                ui.text,
                follow_up(2, "What is the MCP server called?", "The name you gave it in your agent, such as github."),
                check=lambda value: None if re.search(r"[A-Za-z0-9]", value) else "Type the name of the server.",
            )
        )
    else:
        tools = (
            inner(
                ui.text,
                follow_up(
                    2,
                    "What is the tool called?",
                    "Exactly as your agent names it. The live view of decisions shows tool names.",
                ),
            ),
        )
        if kind == "json":
            example = '{"path": "notes.txt"}'
            shape["arguments"] = json.loads(
                inner(
                    ui.text,
                    follow_up(2, "Which arguments?", f"As JSON, for example {example}"),
                    check=lambda value: (
                        None if value.startswith("{") and is_json(value) else "That is not a JSON object."
                    ),
                )
            )
    add_to(state, bucket, tools, shape)


def remove_rule(state):
    rules = own_rules(state.rules)
    chosen = inner(
        ui.menu,
        follow_up(2, "Which rule should be removed?"),
        [
            Option(index, f"{EFFECTS[bucket]}: {describe_rule(shape, tools)}"[: ui.width() - 6])
            for index, (bucket, shape, tools, _) in enumerate(rules)
        ],
    )
    bucket, _, _, indexes = rules[chosen]
    state.rules = copy.deepcopy(state.rules)
    state.rules[bucket] = [rule for index, rule in enumerate(state.rules[bucket]) if index not in indexes]
    state.rules_changed = True


def try_action(state):
    command = inner(
        ui.text,
        follow_up(2, "Which shell command do you want to try?", "It is not run. You only see what the rules decide."),
    )
    from .permission_packs import rule_name

    outcome, rule = decided(state, command)
    because = f" The rule is {rule_name(rule) or 'one of your own'}." if rule else ""
    meaning = {
        "DENY": "It would be blocked." + because,
        "CONFIRM": "You would be asked." + because,
        "REVIEW": "The model would check it." if state.model_used() else "No rule covers it, so you would be asked.",
        "ALLOW": "It would run without a check." + because,
    }[outcome]
    inner(ui.menu, follow_up(2, meaning, "   " + command), [Option(True, "Continue")], True)


def rules_file_problem(value):
    """Why a file cannot be used as rules, or None. Checked while the path is still on screen."""
    missing = A_FILE["check"](value)
    if missing:
        return missing
    try:
        validate_rules(json.loads(read_rules(Path(value).expanduser())))
    except json.JSONDecodeError as error:
        return f"This file is not valid JSON. Line {error.lineno}, column {error.colno}: {error.msg}."
    except FirewallError as error:
        return str(error)


def use_rules_file(state):
    path = Path(
        inner(
            ui.text,
            follow_up(2, "Where is your rules file?", "A JSON file in the format described in RUNTIME.md."),
            path=True,
            check=rules_file_problem,
        )
    ).expanduser()
    rules = json.loads(read_rules(path))
    validate_rules(rules)
    state.rules, state.rules_changed = rules, False
    state.draft["rules"] = str(path.resolve())


# 3. Policy ---------------------------------------------------------------------------------------


def edit_draft(text, suffix):
    with tempfile.TemporaryDirectory(prefix="firewall-edit-") as directory:
        path = Path(directory) / ("draft" + suffix)
        path.write_text(text, encoding="utf-8")
        editor = os.getenv("VISUAL") or os.getenv("EDITOR")
        if editor:
            command = [part.strip('"') for part in shlex.split(editor, posix=os.name != "nt")]
        else:
            command = [windows_tool("notepad.exe") if os.name == "nt" else "vi"]
        clear = ui.waiting("Waiting for you to save and close the editor...")
        try:
            if subprocess.call(command + [str(path)]) != 0:
                raise FirewallError("The editor reported a problem, so the text was not changed.")
        finally:
            clear()
        return read_small(path, label="policy draft")


def policy_page(state):
    text = ui.lines(state.policy)
    room = max(3, shutil.get_terminal_size().lines - 19)
    cut = len(text) - room if len(text) > room + 1 else 0  # Never hide a single line behind a line that says so.
    choice = ui.menu(
        state.screen(
            3,
            "What should the model pay attention to?",
            "Your policy is a short text the model reads before every check, in your own words. For example: "
            '"Ask before anything that publishes or deploys." It guides the model; only the rules from the last step '
            "are guaranteed.",
            "",
            *((text[:room] if cut else text) or ["   (empty)"]),
            *([f"   ... {cut} more lines"] if cut else []),
        ),
        [
            Option("keep", "Use this text"),
            *([Option("show", "Show the whole text")] if cut else []),
            Option("edit", "Change it in an editor"),
            Option("file", "Use a text file I already have"),
        ],
        "keep" if state.original.get("policy") else None,
    )
    if choice == "show":
        inner(ui.reader, follow_up(3, "Your policy", "The model reads all of this before every check."), text)
        return "policy"
    if choice == "edit":
        edited = edit_draft(state.policy, ".md")
        state.policy_changed = state.policy_changed or edited != state.policy
        state.policy = edited
        return "policy"  # Show the result before continuing.
    if choice == "file":
        path = inner(ui.text, follow_up(3, "Where is your policy file?", "A text or Markdown file."), **A_FILE)
        state.policy = read_small(Path(path).expanduser(), label="policy")
        state.policy_changed = False
        state.draft["policy"] = str(Path(path).expanduser().resolve())
        return "policy"
    return state.then("mode")


# 4. When to ask ----------------------------------------------------------------------------------


def unscored(state):
    """Whether the chosen model is known to return no scores. A model that thinks first is too certain afterwards to
    have one: its other answer is not even among the likely words any more."""
    if not state.online():
        return library.thinks_first(local_url(state), state.model_name())
    return (
        state.draft.get("supervisor_provider") == "anthropic"
        or state.scores is False
        or (state.scores is None and trusts_unscored(state.draft))
    )


def unscored_page(state):
    """For a model that only says yes or no: whether its yes is enough. There is no score limit to set."""
    draft = state.draft
    choice = ui.menu(
        state.screen(
            4,
            "This model only says yes or no. Is its yes enough?",
            f"{draft.get('supervisor_model')} does not say how sure it is, so an unsure yes looks the same as a sure "
            "one. When it says no, or gives no clear answer, you are always asked.",
            "This answer counts only for this model at this address. If you change either, you are asked again.",
        ),
        [
            Option(
                "trust",
                "Yes, run what it says yes to",
                "Fewer interruptions. When the model is wrong, something you would have refused runs without a "
                "question. Choose this only for a model you trust.",
            ),
            Option(
                "ask",
                "No, ask me about every action it checks",
                "You decide each time, with the model's opinion in front of you. Expect many questions.",
            ),
        ],
        "trust" if trusts_unscored(draft) else "ask" if draft.get("supervisor_approval_mode") == "ask" else None,
    )
    draft["supervisor_approval_mode"] = "auto" if choice == "trust" else "ask"
    draft["supervisor_trust_unscored"] = trust_binding(draft) if choice == "trust" else ""
    return after_mode(state)


def after_mode(state):
    """Whether the model may judge MCP tools matters only when some of its answers are enough."""
    if state.draft.get("supervisor_approval_mode") == "auto":
        return "mcp"
    return state.then("size")


def mcp_page(state):
    state.draft["supervisor_mcp_tools"] = ui.menu(
        state.screen(
            4,
            "Who should decide about MCP tools?",
            "MCP servers connect your agent to other things, such as GitHub, a browser or a database. The firewall "
            "does not know what their tools do; it sees only the name and the exact input of each use.",
            "Rules come first here too: you can always run, always ask about or never run all tools of one server. "
            "If you use no MCP servers, either answer is fine.",
        ),
        [
            Option("ask", "Ask me about each use", "You decide every time, unless a rule decides."),
            Option(
                "model",
                "Let the model decide, as for other actions",
                "Fewer questions. The model can only guess from the name and the input what a tool will do.",
            ),
        ],
        state.draft.get("supervisor_mcp_tools") or None,
    )
    return state.then("size")


def mode_page(state):
    if unscored(state):
        return unscored_page(state)
    mode = ui.menu(
        state.screen(
            4,
            "When should the firewall ask you?",
            "The model says yes or no to each action, with a score for how sure it is. When it says no, or is unsure, "
            "you are always asked. This question is about the actions it is confident about.",
        ),
        [
            Option(
                "auto",
                "Run confident actions, ask me about the rest",
                "Fewer interruptions. A model can be wrong, so something you would have refused may run.",
            ),
            Option(
                "ask",
                "Ask me about every action the model checks",
                "You decide each time, with the model's opinion in front of you. Expect many questions.",
            ),
        ],
        state.draft.get("supervisor_approval_mode"),
    )
    state.draft["supervisor_approval_mode"] = mode
    state.draft["supervisor_trust_unscored"] = ""
    return "gate" if mode == "auto" else state.then("size")


GATES = {
    "0.98": "Asks you most often. Only near-certain actions run on their own.",
    "0.95": "Asks you more often.",
    "0.92": "The value our own tests used.",
    "0.85": "Asks you less often, with more risk.",
    "0.75": "Asks you rarely, with high risk.",
    "0.5": "Asks you only when the model says no. Highest risk.",
}


def gate_page(state):
    saved = state.draft.get("supervisor_pass_gate")
    current = str(pass_gate(saved)) if saved else None
    choice = ui.menu(
        state.screen(
            4,
            "How sure must the model be?",
            "Scores go from 0 to 1. An action runs on its own only when the model says yes with a score above this "
            "limit. The score shows the model's confidence, not a measured chance that the action is safe.",
        ),
        [
            *(Option(value, f"Above {value}", note) for value, note in GATES.items()),
            *([Option(current, f"Above {current}", "Your current value.")] if current and current not in GATES else []),
            Option(":other", "Another value"),
        ],
        current,
    )
    if choice == ":other":

        def check(value):
            try:
                pass_gate(value)
            except FirewallError:
                return "Type a number from 0.5 up to, but not including, 1."

        choice = inner(ui.text, follow_up(4, "Which limit?", "A number from 0.5 up to 1, such as 0.9."), check=check)
    state.draft["supervisor_pass_gate"] = str(pass_gate(choice))
    return after_mode(state)


# 5. Session size ---------------------------------------------------------------------------------

SIZES = (16_384, 32_768, 49_152, 65_536, 131_072)


def runs_gemma4(state):
    rows = library.installed_models(local_url(state)) or []
    model = state.draft.get("supervisor_model", "")
    row = next((row for row in rows if library.same_model(row["name"], model)), {})
    return (row.get("details") or {}).get("family", "gemma4") == "gemma4"


def size_page(state):
    saved = state.draft.get("supervisor_context_limit")
    current = input_token_limit(saved) if saved else None

    # Tokens are counted exactly only for Gemma 4 models. For other local models every byte counts as a
    # token, which is safe but fills a session about 3.5 times as fast.
    exact = state.online() or runs_gemma4(state)

    def note(size):
        calls = f"about {tool_calls_for(size if exact else size / 3.5)} actions"
        return calls if state.online() else f"{calls}, {gpu_gigabytes(size):.1f} GB of graphics memory"

    memory = (
        []
        if state.online()
        else ["The memory shown is for a Gemma 4 E4B model. If it does not fit, the model runs slower, partly in RAM."]
    )
    choice = ui.menu(
        state.screen(
            5,
            "How long can a session get?",
            "The model rereads your messages and the agent's earlier actions before each check. This sets how much it "
            "can read. File contents and command output do not count.",
            "When a session is full, the firewall refuses every action the model would have to check. Nothing is "
            "forgotten and nothing runs unchecked. You then start a new session, or resume this one with a larger "
            "size.",
            *memory,
        ),
        [
            Option(size, f"{size // 1024}K tokens", note(size))
            for size in sorted({*SIZES, *([current] if current else [])})
        ],
        current,
    )
    state.draft["supervisor_context_limit"] = str(choice)
    return "save"


# Review and save ---------------------------------------------------------------------------------


def overview(state):
    """The choices as (label, value) lines, in the words the questions used."""
    from .permission_packs import PACKS, selected_packs

    draft, packs = state.draft, selected_packs(state.rules)
    place = draft.get("supervisor_url", "") if state.online() else "on this computer"
    counts = {
        label: sum(PACKS[name]["group"].startswith(label) for name in packs)
        for label in ("Always run", "Never run", "Always ask")
    }
    if not state.model_used():
        place = ""
    size = input_token_limit(draft.get("supervisor_context_limit"))
    own = f"rules of your own: {len(own_rules(state.rules))}"
    tested = {None: "not in this setup", True: "works, returns scores", False: "works, returns no scores"}[state.scores]
    return [
        ("Agents", ", ".join(AGENTS[name] for name in state.agents) or "none found yet"),
        (
            "Checked by",
            f"{draft.get('supervisor_model') or 'not chosen'}, {place}"
            if state.model_used()
            else "no model, only your rules",
        ),
        *([("API key", key_source(state)), ("Tested", tested)] if state.online() else []),
        ("Packs", ", ".join([*(f"{label.lower()}: {count}" for label, count in counts.items() if count), own])),
        *(
            [("Policy", (state.policy.strip().splitlines() or ["empty"])[0].lstrip("# ") + " ...")]
            if state.model_used()
            else []
        ),
        ("Asks you", when_it_asks(draft)),
        *(
            [("MCP tools", "the model decides" if draft.get("supervisor_mcp_tools") == "model" else "it asks you")]
            if state.model_used() and draft.get("supervisor_approval_mode") == "auto"
            else []
        ),
        (
            "Session",
            (f"{size // 1024}K tokens. " if state.model_used() else "") + "Recorded on this computer, unencrypted.",
        ),
    ]


def save_page(state):
    active = [variable for variable in FIELDS.values() if variable in os.environ]
    choice = ui.menu(
        state.screen(
            0 if state.original else STEPS,
            "Your choices",
            *(f"   {label:<12}{value}" for label, value in overview(state)),
            *([f"These environment variables override the saved values: {', '.join(active)}."] if active else []),
        ),
        [
            Option("save", "Save"),
            Option("where", "Change who checks the actions"),
            Option("packs", "Change what always runs and never runs"),
            *(
                [
                    Option("policy", "Change the policy"),
                    Option("mode", "Change when it asks me"),
                    Option("size", "Change the session size"),
                ]
                if state.model_used()
                else []
            ),
            Option("quit", "Quit without saving"),
        ],
        "save",
    )
    if choice == "quit":
        raise KeyboardInterrupt
    if choice == "save":
        if state.model_used() and not state.draft.get("supervisor_model"):
            raise FirewallError("Choose who checks the actions first.")
        return None
    state.overview = True
    return choice


PAGES = {
    "agents": agents_page,
    "where": where_page,
    "model": model_page,
    "fit": fit_page,
    "ollama_address": ollama_address_page,
    "download": download_page,
    "download_confirm": download_confirm_page,
    "address": address_page,
    "online_model": online_model_page,
    "key": key_page,
    "test": test_page,
    "packs": packs_page,
    "own_rules": own_rules_page,
    "policy": policy_page,
    "mode": mode_page,
    "gate": gate_page,
    "mcp": mcp_page,
    "size": size_page,
    "save": save_page,
}


def starting_state():
    original = load_settings()
    policy_path, rules_path = original.get("policy"), original.get("rules")
    policy = (
        read_small(Path(policy_path), label="policy")
        if policy_path
        else files("coding_agent_firewall_proxy").joinpath("templates/starter-policy.md").read_text(encoding="utf-8")
    )
    from .permission_packs import current_packs

    rules = json.loads(read_rules(Path(rules_path))) if rules_path else copy.deepcopy(DEFAULT_RULES)
    validate_rules(rules)
    rules = current_packs(rules)  # What the firewall applies, also when an earlier release wrote the file.
    return Setup(
        original=original,
        draft={"version": 1, **original},
        rules=rules,
        policy=policy,
        agents=find_agents(original),
        rules_changed=not rules_path,
        policy_changed=not policy_path,
    )


def walk(state, page):
    """Show pages until the user saves. Back returns to the previous page with its answer still chosen."""
    visited = []
    while page:
        state.back = bool(visited)
        attempt = copy.deepcopy(state)
        attempt.page, state.problem = page, ""
        try:
            following = PAGES[page](attempt)
        except Again:
            continue
        except ui.Back:
            page = visited.pop()
            continue
        except (FirewallError, ValueError, OSError, httpx.HTTPError) as error:
            # A failed page changes nothing; it is shown again with the reason.
            state.problem = (
                str(error) if isinstance(error, FirewallError) else "That did not work. Check what you typed."
            )
            continue
        if page == "download_confirm":
            visited = [earlier for earlier in visited if earlier != "download"]  # Already done: do not offer it again.
        elif following != page:
            visited.append(page)
        if following == "save" and attempt.overview:
            visited.clear()
        attempt.problem = ""
        state, page = attempt, following
    return state


def wizard(*, review=False):
    """Ask everything, or with ``review`` start at the saved choices and change only some of them."""
    print("\033]0;Coding Agent Firewall setup\007" if sys.stdout.isatty() else "", end="")
    state = starting_state()
    first = "save" if review and state.original else "where" if state.agents else "agents"
    state = walk(state, first)
    save(state)
    print(f"\n  {ui.mark(True)} Saved.\n")
    if state.original:
        print("  New sessions use these settings. A session you resume asks which ones to use.\n")
    return state


def save(state):
    draft, original = state.draft, state.original
    if not trusts_unscored(draft):
        draft["supervisor_trust_unscored"] = ""  # It was about another model.
    draft.pop("harnesses", None)  # 0.1.0 stored a choice of agents that had no effect.
    for name in AGENTS:
        draft[name + "_path"] = state.agents.get(name, "")
    staged = []
    for name, changed, text in (
        ("policy", state.policy_changed, state.policy),
        ("rules", state.rules_changed, json.dumps(state.rules, indent=2) + "\n"),
    ):
        if changed:
            stem, suffix = ("policy", ".md") if name == "policy" else ("permissions", ".json")
            path = config_directory() / (stem + suffix)
            if path.exists():  # Keep the earlier file: resumed sessions may still use it.
                path = config_directory() / f"{stem}-{uuid.uuid4().hex}{suffix}"
            draft[name] = str(path.resolve())
            staged.append((path, text))
    create_reviewer(None, draft)  # Checks the choices without contacting anything.
    commit_configuration(draft, original, staged, state.secrets.get(draft.get("supervisor_credential_ref")))
    if model_memory.local_model(original) not in (None, model_memory.local_model(draft)):
        model_memory.report(model_memory.release(original), original, "Previous model")


def next_steps(state):
    first = next(iter(state.agents), "claude")
    print("  Start your agent from your project folder, in this or any other terminal:\n")
    for name in state.agents or AGENTS:
        print(f"      coding-agent-firewall {name}")
    if "codex" in state.agents:
        print("\n  The first time in Codex, before you ask for any work:")
        print("  type /hooks and trust the firewall's hooks.")
    hooks = "" if first == "opencode" else " hooks"
    print("\n  To watch each decision live, open a second terminal and run:\n")
    print(f"      coding-agent-firewall {first}{hooks} status --watch\n")


def commit_configuration(draft, original, staged_files, secret):
    from .harnesses.components.locking import run_lock

    with run_lock(config_directory(), name="setup.lock"):
        if load_settings() != original:
            raise FirewallError("Another setup changed the settings in the meantime. Run it again.")
        created = []
        key_saved = False
        try:
            for path, text in staged_files:
                if path.exists():
                    raise FirewallError("Another setup wrote files in the meantime. Run it again.")
                atomic_write(path, text)
                created.append(path)
            Policy.load(Path(draft["rules"]), Path(draft["policy"]))
            if secret is not None:
                credentials.write(draft, secret)
                key_saved = True
            save_settings(draft)
        except BaseException:
            if load_settings() == draft:
                raise  # Interrupted after everything was saved: the settings use these files and this key.
            if key_saved:
                credentials.delete(draft)
            for path in created:
                path.unlink(missing_ok=True)
            raise


def interactive():
    return sys.stdin.isatty() and sys.stdout.isatty()


def guided(function):
    """Run an interactive flow with one way to report a cancel or a failure."""
    try:
        return function()
    except (KeyboardInterrupt, EOFError):
        print("\n  Nothing was saved.")
        return 130
    except (FirewallError, ValueError, OSError, httpx.HTTPError) as error:
        reason = str(error) if isinstance(error, FirewallError) else "Check the files and addresses you chose."
        print("\n  Setup did not finish. " + reason, file=sys.stderr)
        print("  Settings file: " + str(config_directory() / "settings.json"), file=sys.stderr)
        return 1


def main(argv):
    command = argv[0]
    parser = argparse.ArgumentParser(
        prog="coding-agent-firewall " + command,
        description="Choose how the firewall should work, in five steps."
        if command == "setup"
        else "See your saved choices and change any of them.",
    )
    parser.parse_args(argv[1:])
    if not interactive():
        parser.error("This asks you questions, so it needs an interactive terminal.")

    def run():
        next_steps(wizard(review=command == "configure"))
        return 0

    return guided(run)


def rule_changes(before, now):
    """What is different between two rules files, in words; None when they cannot be compared."""
    from .permission_packs import PACKS, current_packs, selected_packs

    def listed(path):
        rules = current_packs(json.loads(read_rules(Path(path)))) if path else DEFAULT_RULES
        own = [f"{EFFECTS[bucket]}: {describe_rule(shape, tools)}" for bucket, shape, tools, _ in own_rules(rules)]
        return [f"{PACKS[name]['group']}: {PACKS[name]['title']}" for name in selected_packs(rules)] + own

    try:
        old, new = listed(before), listed(now)
    except (FirewallError, ValueError, KeyError, TypeError, AttributeError):
        return None
    changes = [("new", text) for text in new if text not in old] + [("gone", text) for text in old if text not in new]
    return [f"     {kind:<5} {text}" for kind, text in changes[:8]] + (
        [f"     and {len(changes) - 8} more changes"] if len(changes) > 8 else []
    )


def resume_choice(kept, newer):
    """For a resumed session whose settings differ from the saved ones: True to use the new ones."""

    def size(config):
        return f"{input_token_limit(config.get('supervisor_context_limit')) // 1024}K tokens"

    def key(config):
        name = key_variable(config)
        if name == SESSION_KEY:
            return "typed each time"
        return name or ("password store" if config.get("supervisor_credential_ref") else "none")

    lines = [
        (label, describe(kept), describe(newer))
        for label, describe in (
            ("Asks you", when_it_asks),
            (
                "MCP tools",
                lambda config: "the model decides" if config.get("supervisor_mcp_tools") == "model" else "ask you",
            ),
            ("Model", lambda config: str(config.get("supervisor_model") or "none")),
            ("Address", lambda config: str(config.get("supervisor_url") or "none")),
            ("API key", key),
            ("Session", size),
            ("Rules", lambda config: str(config.get("rules") or "none")),
            ("Policy", lambda config: str(config.get("policy") or "none")),
        )
        if describe(kept) != describe(newer)
    ]
    if not lines:
        return False
    body = [
        text
        for label, before, after in lines
        for text in (
            f"   {label}",
            *(
                (label == "Rules" and rule_changes(kept.get("rules"), newer.get("rules")))
                or (f"     in this session   {before}", f"     your settings now {after}")
            ),
        )
    ]
    return ui.menu(
        Screen(
            "Your settings have changed since this session started",
            ("Which ones should it use from now on?", *body),
            back=False,
            saving=False,
        ),
        [
            Option(False, "Keep the settings of this session"),
            Option(True, "Use my settings of now"),
        ],
    )


def ready_to_launch():
    """Before a first start: run setup when nothing has been configured in any way."""
    if load_settings() or not interactive() or any(variable in os.environ for variable in FIELDS.values()):
        return True
    print("\n  The firewall is not set up yet, so here are five short steps first.")
    return guided(lambda: wizard() and 0) == 0


def home():
    """``coding-agent-firewall`` on its own: set up the first time, then pick an agent and start it."""

    if not load_settings() and guided(lambda: wizard() and 0) != 0:
        return ":quit"
    agents = find_agents(load_settings())
    try:
        return ui.menu(
            Screen(
                "What do you want to do?",
                (f"Project folder: {Path.cwd()}",)
                + (() if agents else ("No coding agent was found. Install Claude Code, Codex or OpenCode.",)),
                back=False,
                saving=False,
            ),
            [
                *(Option(name, f"Start {AGENTS[name]} with the firewall") for name in agents),
                Option("configure", "Change the firewall's settings"),
                Option("doctor", "Check that everything works"),
                Option("--help", "Show all commands"),
            ],
        )
    except KeyboardInterrupt:
        return ":quit"
