"""A scripted user for setup: answers each screen in order and records what it showed."""

from dataclasses import dataclass, field

from coding_agent_firewall_proxy import onboarding, settings, ui
from coding_agent_firewall_proxy.contracts import FirewallError
from coding_agent_firewall_proxy.reviewers import ollama_library

BACK = object()
DEFAULT = object()  # press Enter on what is already chosen

LOCAL = [
    ("Who should check", "ollama"),
    ("Which model", "llama3.2:1b"),
]
RULES = [
    ("What may always run", []),
    ("rules of your own", "done"),
]
REST = [
    ("pay attention", "keep"),
    ("When should the firewall ask", "ask"),
    ("How long can a session", 49_152),
    ("Your choices", "save"),
]


def installed(*names, **extra):
    return [{"name": name, "size": 10**9, "capabilities": ["completion"], **extra} for name in names]


@dataclass
class Seen:
    screens: list = field(default_factory=list)

    def last(self, title):
        return next(item for item in reversed(self.screens) if title in item["title"])


def script(monkeypatch, answers):
    """Answer screens in order; each answer names part of the title it belongs to."""
    pending, seen = list(answers), Seen()

    def take(screen, **shown):
        assert pending, f"Unexpected screen: {screen.title}"
        title, answer = pending.pop(0)
        assert title in screen.title, f"Expected a screen about {title!r}, got {screen.title!r}"
        text = " ".join((screen.title, *screen.body))
        seen.screens.append(
            {"title": screen.title, "text": text, "problem": screen.problem, "back": screen.back, **shown}
        )
        if answer is BACK:
            assert screen.back, f"No way back from {screen.title!r}"
            raise ui.Back
        if answer is KeyboardInterrupt:
            raise KeyboardInterrupt
        return answer

    def menu(screen, options, current=None):
        options = list(options)
        answer = take(screen, options=options, current=current)
        if answer is DEFAULT:
            assert current is not None, f"Nothing is chosen yet on {screen.title!r}"
            return current
        assert answer in [option.value for option in options], f"{answer!r} is not offered on {screen.title!r}"
        return answer

    def ticks(screen, options, ticked):
        answer = take(screen, options=list(options), current=list(ticked))
        return list(ticked) if answer is DEFAULT else answer

    def text(screen, value="", *, check=None, path=False, secret=False):
        answer = take(screen, current=value, secret=secret)
        answer = value if answer is DEFAULT else answer
        assert check is None or check(answer) is None, check(answer)
        return answer

    monkeypatch.setattr(ui, "reader", lambda screen, text: take(screen, shown="\n".join(text)))
    monkeypatch.setattr(ui, "menu", menu)
    monkeypatch.setattr(ui, "ticks", ticks)
    monkeypatch.setattr(ui, "text", text)
    seen.pending = pending
    return seen


def isolate(monkeypatch, tmp_path, models=("llama3.2:1b",)):
    """Never touch the real settings, agents or Ollama of the machine that runs the tests."""
    monkeypatch.setenv("CODING_AGENT_FIREWALL_CONFIG_DIR", str(tmp_path / "config"))
    for variable in settings.FIELDS.values():
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setattr(ollama_library, "installed_models", lambda url: installed(*models))
    monkeypatch.setattr(ollama_library, "thinks_first", lambda url, name: False)

    def locate(name):
        if name != "claude":
            raise FirewallError("not installed in tests")
        return str(tmp_path / "claude.exe")

    monkeypatch.setattr(onboarding, "locate", locate)


def run_setup(monkeypatch, answers, *, review=False):
    seen = script(monkeypatch, answers)
    onboarding.wizard(review=review)
    assert seen.pending == [], f"Screens that never appeared: {seen.pending}"
    return settings.load_settings(), seen


def local_setup(monkeypatch, *, rules=RULES):
    saved, _ = run_setup(monkeypatch, [*LOCAL, *rules, *REST])
    return saved
