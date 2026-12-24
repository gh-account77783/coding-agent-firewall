"""The three screen types, driven by real key presses."""

from contextlib import contextmanager

from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
import pytest

from coding_agent_firewall_proxy import ui
from coding_agent_firewall_proxy.ui import Back, Option, Screen

UP, DOWN, ENTER, ESC, CTRL_C = "\x1b[A", "\x1b[B", "\r", "\x1b", "\x03"
SCREEN = Screen("Which one?", ("Some explanation.",), 1, 5)
OPTIONS = [Option("a", "First", "a note"), Option("b", "Second"), Option("c", "Third")]


@contextmanager
def keys(text):
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        pipe.send_text(text)
        yield


def test_enter_does_nothing_until_an_option_is_chosen():
    with keys(ENTER + ENTER + DOWN + DOWN + ENTER):
        assert ui.menu(SCREEN, OPTIONS) == "b"
    with keys(UP + ENTER):  # up from nothing starts at the end
        assert ui.menu(SCREEN, OPTIONS) == "c"


def test_a_saved_choice_is_where_the_cursor_starts():
    with keys(ENTER):
        assert ui.menu(SCREEN, OPTIONS, "b") == "b"
    with keys(DOWN + DOWN + ENTER):  # past the end is the beginning
        assert ui.menu(SCREEN, OPTIONS, "b") == "a"


def test_space_ticks_and_the_shown_order_is_kept():
    with keys(" " + DOWN + DOWN + " " + ENTER):
        assert ui.ticks(SCREEN, OPTIONS, ["c", "b"]) == ["a", "b"]


def test_a_text_that_cannot_be_used_stays_on_the_screen():
    refused = []

    def check(value):
        refused.append(value)
        return None if value == "good" else "Not that."

    with keys(ENTER + "bad" + ENTER + "\x7f" * 3 + "good" + ENTER):
        assert ui.text(SCREEN, check=check) == "good"
    assert refused == ["bad", "good"]
    with keys(ENTER):
        assert ui.text(SCREEN, "kept") == "kept"


def test_a_pasted_windows_path_may_have_quotes():
    with keys('"C:\\My Files\\policy.md"' + ENTER):
        assert ui.text(SCREEN, path=True) == "C:\\My Files\\policy.md"


@pytest.mark.parametrize(
    "prompt",
    [
        lambda s: ui.menu(s, OPTIONS),
        lambda s: ui.ticks(s, OPTIONS, []),
        lambda s: ui.text(s),
        lambda s: ui.reader(s, ["x"]),
    ],
)
def test_every_screen_has_a_way_back_and_a_way_out(prompt):
    with keys(ESC), pytest.raises(Back):
        prompt(SCREEN)
    with keys(CTRL_C), pytest.raises(KeyboardInterrupt):
        prompt(SCREEN)


def test_nothing_paints_a_background_and_only_the_selected_line_is_inverted():
    # A fixed background is unreadable in either a light or a dark terminal.
    for name, rule in ui.STYLE.style_rules:
        assert (" reverse" in " " + rule) == (name == "selected") and ("bg:" not in rule or "bg:default" in rule)


def test_long_text_wraps_inside_the_window_and_keeps_its_indent(monkeypatch):
    monkeypatch.setattr(ui, "width", lambda: 40)
    lines = ui._wrapped("   " + "word " * 20)
    assert len(lines) > 2 and all(len(line) <= 40 and line.startswith("     word") for line in lines)


def test_a_long_text_can_be_read_to_its_last_line():
    text = [f"line {number}" for number in range(100)]
    with keys(ENTER):
        assert ui.reader(SCREEN, text) is None

    class Info:
        window_height = 10

        def first_visible_line(self):
            return 40

        def last_visible_line(self):
            return 49

    page = ui._Page([("", line + "\n") for line in text])
    assert page.hidden() == ""  # nothing was drawn yet
    page.window.render_info = Info()
    assert page.hidden() == "\u2191 40 more above   \u2193 50 more below"
    page.move(1)
    assert page.line == 50  # the line below the window, so one key press always scrolls
    page.move(-1)
    assert page.line == 39
    page.move(99)
    assert page.line == 99


def test_check_marks_fall_back_to_letters(monkeypatch):
    class Old:
        encoding = "cp437"

    monkeypatch.setattr(ui.sys, "stdout", Old())
    assert ui.mark(True) == "ok" and ui.mark(False) == "!!"


def test_a_list_that_does_not_fit_says_how_much_is_hidden():
    class Info:
        def first_visible_line(self):
            return 2

        def last_visible_line(self):
            return 5

    listing = ui._List([Option(n, str(n)) for n in range(9)], 3, lambda option, pointed: [("", option.title + "\n")])
    listing.windows()
    listing.fragments()
    assert listing.hidden() == ""  # nothing was drawn yet
    listing.window.render_info = Info()
    assert listing.hidden() == "\u2191 2 more above   \u2193 3 more below"
