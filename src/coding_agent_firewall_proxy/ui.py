"""Terminal screens for setup: a menu, a tick list and a text box, each with a way back.

Every screen draws a heading, an explanation and its choices, and erases itself when answered.
Colors are mid-tones that stay readable on light and dark backgrounds; everything else uses the
terminal's own text color. Only the selected line is inverted, so it shows the terminal's own
background color as text on blue, with the same contrast as blue text has.
"""

from __future__ import annotations

from dataclasses import dataclass
import shutil
import sys
import textwrap

from prompt_toolkit.application import Application
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.completion import PathCompleter
from prompt_toolkit.data_structures import Point
from prompt_toolkit.document import Document
from prompt_toolkit.filters import Condition
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import (
    BufferControl,
    ConditionalContainer,
    Dimension,
    Float,
    FloatContainer,
    FormattedTextControl,
    HSplit,
    Layout,
    VSplit,
    Window,
)
from prompt_toolkit.layout.menus import CompletionsMenu
from prompt_toolkit.layout.processors import BeforeInput, PasswordProcessor
from prompt_toolkit.styles import Style

# Contrast measured on white, Solarized Light, black and VS Code dark: 3.7 to 4.6.
STYLE = Style.from_dict(
    {
        "name": "bold",
        "title": "bold",
        "accent": "fg:#1f7ae0",
        "pointed": "fg:#1f7ae0 bold",
        "selected": "fg:#1f7ae0 bold reverse",
        "muted": "fg:#7a7a7a",
        "warning": "fg:#c2570c bold",
        "completion-menu": "bg:default noreverse",
        "completion-menu.completion": "bg:default fg:#7a7a7a noreverse",
        "completion-menu.completion.current": "bg:default fg:#1f7ae0 bold noreverse",
    }
)
MARGIN = "  "
MOVE_FIRST = "Use ↑ or ↓ to move to your choice, then press Enter."


class Back(Exception):
    """The user asked for the previous screen."""


@dataclass(frozen=True)
class Screen:
    """What every screen shows above its choices: paragraphs, or indented lines that keep their layout."""

    title: str
    body: tuple = ()
    step: int = 0
    steps: int = 0
    part: str = ""  # what this page is about, for a step with several pages
    problem: str = ""
    back: bool = True
    saving: bool = True  # whether leaving loses answers


@dataclass(frozen=True)
class Option:
    value: object
    title: str
    note: str = ""
    group: str = ""  # a heading shown above the first option of each group
    detail: str = ""  # shown below the list while the option is pointed at


def width():
    return max(40, min(shutil.get_terminal_size().columns - 2, 92))


def _wrapped(text, indent=MARGIN):
    """Lines that fit the window; an indented line keeps its indent when it wraps."""
    indent += text[: len(text) - len(text.lstrip())]
    return textwrap.wrap(
        text.strip(), width(), initial_indent=indent, subsequent_indent=indent, break_on_hyphens=False
    ) or [""]


def lines(text):
    """A longer text as indented screen lines, wrapped to the window, so that they can be counted."""
    return [
        line[len(MARGIN) :]
        for paragraph in text.strip().splitlines()
        for line in (_wrapped("   " + paragraph) if paragraph.strip() else [""])
    ]


def _bar(text):
    """A selected line fills the width of the screen, so it is found at a glance."""
    return ("class:selected", f" {text} ".ljust(width() - 1))


def _header(screen):
    size, roomy = width(), shutil.get_terminal_size().lines >= 30
    name, progress = "Coding Agent Firewall", f"Step {screen.step} of {screen.steps}" if screen.step else ""
    progress += f" · {screen.part}" if screen.part and progress else ""
    space = " " * max(2, size - len(MARGIN) - len(name) - len(progress))
    line = size - len(MARGIN)
    done = line * screen.step // screen.steps if screen.step else line
    lines = [
        ("class:name", MARGIN + name),
        ("class:muted", space + progress + "\n" + MARGIN),
        ("class:accent", "━" * done),
        ("class:muted", "─" * (line - done) + "\n"),
        *([("", "\n")] if roomy else []),
        *(("class:title", text + "\n") for text in _wrapped(screen.title)),
        ("", "\n"),
    ]
    blank, previous = True, ""
    for paragraph in screen.body:
        # A blank line between paragraphs when there is room; indented lines belong together.
        separate = roomy and previous and not (previous.startswith(" ") and paragraph.startswith(" "))
        if (separate or not paragraph) and not blank:
            lines.append(("", "\n"))
        blank = not paragraph
        lines += [("", text + "\n") for text in _wrapped(paragraph)] if paragraph else []
        previous = paragraph
    if screen.problem:
        lines += [("", "\n")] if screen.body else []
        lines += [("class:warning", text + "\n") for text in _wrapped(screen.problem)]
    return lines


def _text_window(fragments):
    rows = 1 + sum(text.count("\n") for _, text in (fragments() if callable(fragments) else fragments))
    # In a very small window the text is cut, so that the choices and keys always stay usable.
    height = Dimension(min=min(rows, 2), preferred=rows, max=rows)
    return Window(FormattedTextControl(fragments), height=height, always_hide_cursor=True)


def _footer(screen, *keys, gap=True):
    keys = [*keys, *(["Esc back"] if screen.back else []), "Ctrl+C quit" + (" without saving" if screen.saving else "")]
    hint = MARGIN + "   ".join(keys)
    return _text_window(
        [
            *([("", "\n")] if gap else []),
            ("class:muted", hint if len(hint) <= width() else hint.replace(" without saving", "")),
        ]
    )


def _message_window(message):
    """Why the answer cannot be used, right below it; takes no room while there is nothing to say."""
    return ConditionalContainer(
        Window(
            FormattedTextControl(
                lambda: [("", "\n"), *(("class:warning", line + "\n") for line in _wrapped(message[0]))]
            ),
            height=lambda: Dimension.exact(1 + len(_wrapped(message[0]))),
            always_hide_cursor=True,
        ),
        Condition(lambda: bool(message[0])),
    )


def _run(container, bindings, screen, focus=None, listing=None):
    @bindings.add("c-c")
    def quit_setup(event):
        event.app.exit(exception=KeyboardInterrupt)

    if screen.back:

        @bindings.add("escape")
        def go_back(event):
            event.app.exit(exception=Back)

    app = Application(
        layout=Layout(container, focused_element=focus),
        key_bindings=bindings,
        style=STYLE,
        erase_when_done=True,
        mouse_support=False,
    )
    # Esc is also the first byte of the arrow keys; wait only briefly to tell them apart.
    app.ttimeoutlen = app.timeoutlen = 0.1
    if listing:
        # The hint describes what was just drawn, so draw once more whenever it changes.
        shown = [None]

        def update(_):
            if listing.hidden() != shown[0]:
                shown[0] = listing.hidden()
                app.invalidate()

        app.after_render += update
    return app.run()


def _more(above, below):
    return "   ".join([*([f"↑ {above} more above"] if above else []), *([f"↓ {below} more below"] if below else [])])


class _List:
    """The scrolling part shared by the menu and the tick list."""

    def __init__(self, options, index, row):
        self.options, self.index, self.row = options, index, row
        self.line, self.rows, self.window = 0, [], None

    def move(self, by):
        if self.index is None:
            self.index = 0 if by > 0 else len(self.options) - 1
        else:
            self.index = (self.index + by) % len(self.options)

    def fragments(self):
        lines, group, count = [], None, 0
        self.rows = []
        for index, option in enumerate(self.options):
            if option.group and option.group != group:
                lines.append(("class:muted", ("\n" if group is not None else "") + MARGIN + option.group + "\n"))
                count += 2 if group is not None else 1
            group = option.group or group
            self.rows.append(count)
            if index == self.index:
                self.line = count
            rows = self.row(option, index == self.index)
            lines += rows
            count += sum(text.count("\n") for _, text in rows)
        return lines

    def hidden(self):
        """A hint that the list goes on outside the window; a screen must never hide a choice silently."""
        if self.index is None:
            return "Nothing is selected yet. Press ↓."
        info = self.window.render_info
        if info is None:
            return ""
        above = sum(row < info.first_visible_line() for row in self.rows)
        below = sum(row > info.last_visible_line() for row in self.rows)
        return _more(above, below)

    def windows(self):
        """The list, and one line under it for that hint."""
        rows = sum(text.count("\n") for _, text in self.fragments())
        self.window = Window(
            FormattedTextControl(
                self.fragments,
                focusable=True,
                show_cursor=False,
                get_cursor_position=lambda: Point(0, self.line),
            ),
            height=Dimension(min=min(rows, 6), preferred=rows, max=rows),
            always_hide_cursor=True,
        )
        hint = FormattedTextControl(lambda: [("class:accent", MARGIN + "  " + self.hidden())])
        return [
            self.window,
            Window(hint, height=2 if any(option.detail for option in self.options) else 1, always_hide_cursor=True),
        ]

    def detail_window(self):
        tallest = max((len(_wrapped(option.detail)) for option in self.options if option.detail), default=0)
        if not tallest:
            return []

        def fragments():
            detail = self.options[self.index].detail if self.index is not None else ""
            return [("class:muted", line + "\n") for line in _wrapped(detail)]

        height = Dimension(min=0, preferred=tallest, max=tallest)
        return [Window(FormattedTextControl(fragments), height=height, always_hide_cursor=True)]


class _Page:
    """A text that scrolls when it is longer than the window. ``fragments`` end in a line break each."""

    def __init__(self, fragments, least=1):
        self.line, self.last = 0, sum(text.count("\n") for _, text in fragments) - 1
        if fragments and fragments[-1][1].endswith("\n"):  # No empty line at the end.
            fragments = [*fragments[:-1], (fragments[-1][0], fragments[-1][1][:-1])]
        # The window follows its cursor, which is never drawn.
        self.window = Window(
            FormattedTextControl(
                fragments, focusable=True, show_cursor=False, get_cursor_position=lambda: Point(0, self.line)
            ),
            height=Dimension(min=min(least, self.last + 1), preferred=self.last + 1, max=self.last + 1),
            always_hide_cursor=True,
        )

    def move(self, by):
        info = self.window.render_info
        if info is None:
            return
        edge = info.last_visible_line() if by > 0 else info.first_visible_line()
        self.line = min(self.last, max(0, edge + by))

    def turn(self, event):
        info = self.window.render_info
        size = max(1, info.window_height - 1) if info else 1
        self.move(-size if event.key_sequence[0].key == "pageup" else size)

    def hidden(self):
        info = self.window.render_info
        if info is None:
            return ""
        return _more(info.first_visible_line(), self.last - info.last_visible_line())


class _Above:
    """What stands above a list. In a small window it scrolls, and says how much of it is not to be seen."""

    def __init__(self, screen, listing, bindings):
        self.page, self.listing = _Page(_header(screen), least=2), listing
        bindings.add("pageup")(self.page.turn)
        bindings.add("pagedown")(self.page.turn)
        hint = FormattedTextControl(
            lambda: [
                ("class:accent", f"{MARGIN}{self.page.hidden()}   PgUp/PgDn shows it" if self.page.hidden() else "")
            ]
        )
        self.windows = [
            self.page.window,
            ConditionalContainer(
                Window(hint, height=1, always_hide_cursor=True), Condition(lambda: bool(self.page.hidden()))
            ),
            Window(height=Dimension(min=0, preferred=1, max=1)),
        ]

    def hidden(self):
        return self.page.hidden(), self.listing.hidden()


def menu(screen, options, current=None):
    """Choose one option. Without a current value nothing is chosen until the user moves to an option."""
    options = list(options)
    values = [option.value for option in options]
    # Short notes line up in a column next to the titles; long ones go below their title.
    column = max(len(option.title) for option in options) + 3
    beside = all(len(MARGIN) + 2 + column + len(option.note) <= width() for option in options)

    def row(option, pointed):
        text = option.title
        if pointed:
            text += " " * (column - len(text)) + option.note if beside and option.note else ""
            title = [("", " "), _bar("› " + text)]
        else:
            title = [("", MARGIN + "  " + text)]
        if not option.note or (pointed and beside):
            return [*title, ("", "\n")]
        if beside:
            return [*title, ("class:muted", " " * (column - len(option.title)) + option.note + "\n")]
        note = [("class:muted", line + "\n") for line in _wrapped(option.note, MARGIN + "  ")]
        return [*title, ("", "\n"), *note, *([("", "\n")] if option is not options[-1] else [])]

    listing = _List(options, values.index(current) if current in values else None, row)
    message = [""]
    bindings = KeyBindings()

    @bindings.add("up")
    @bindings.add("down")
    def move(event):
        message[0] = ""
        listing.move(-1 if event.key_sequence[0].key == "up" else 1)

    @bindings.add("enter")
    def accept(event):
        if listing.index is None:
            message[0] = MOVE_FIRST
        else:
            event.app.exit(result=values[listing.index])

    above = _Above(screen, listing, bindings)
    body = HSplit(
        [
            *above.windows,
            *listing.windows(),
            *listing.detail_window(),
            _message_window(message),
            _footer(screen, "↑↓ move", "Enter choose", gap=any(option.detail for option in options)),
        ]
    )
    return _run(body, bindings, screen, listing=above)


def ticks(screen, options, ticked):
    """Tick any number of options; returns the ticked values in the order shown."""
    options, ticked = list(options), set(ticked)

    def row(option, pointed):
        on = option.value in ticked
        if pointed:
            return [("", " "), _bar("› " + ("[x] " if on else "[ ] ") + option.title), ("", "\n")]
        box = ("class:pointed", "[x] ") if on else ("class:muted", "[ ] ")
        return [("", MARGIN + "  "), box, ("" if on else "class:muted", option.title + "\n")]

    listing = _List(options, 0, row)
    bindings = KeyBindings()

    @bindings.add("up")
    @bindings.add("down")
    def move(event):
        listing.move(-1 if event.key_sequence[0].key == "up" else 1)

    @bindings.add(" ")
    def toggle(event):
        ticked.symmetric_difference_update({options[listing.index].value})

    @bindings.add("enter")
    def accept(event):
        event.app.exit(result=[option.value for option in options if option.value in ticked])

    above = _Above(screen, listing, bindings)
    body = HSplit(
        [
            *above.windows,
            *listing.windows(),
            *listing.detail_window(),
            _footer(screen, "↑↓ move", "Space tick or untick", "Enter continue"),
        ]
    )
    return _run(body, bindings, screen, listing=above)


def text(screen, value="", *, check=None, path=False, secret=False):
    """Type one line. ``check`` returns why a value cannot be used, or nothing when it can."""
    message = [""]
    buffer = Buffer(
        document=Document(value, len(value)),
        multiline=False,
        completer=PathCompleter(expanduser=True) if path else None,
        complete_while_typing=path,
    )
    buffer.on_text_changed += lambda _: message.__setitem__(0, "")
    bindings = KeyBindings()

    @bindings.add("enter")
    def accept(event):
        entered = buffer.text.strip()
        if path:
            entered = entered.strip('"')
        problem = "Type a value first." if not entered else check(entered) if check else None
        if problem:
            message[0] = problem
        else:
            event.app.exit(result=entered)

    processors = [BeforeInput("› ", style="class:pointed"), *([PasswordProcessor()] if secret else [])]
    field = Window(BufferControl(buffer, input_processors=processors), height=1)
    keys = [*(["Tab complete"] if path else []), "Enter continue"]
    body = FloatContainer(
        HSplit(
            [
                _text_window(_header(screen)),
                VSplit([Window(width=len(MARGIN)), field]),
                _message_window(message),
                *([Window(height=Dimension(min=0, preferred=6, max=6))] if path else []),
                _footer(screen, *keys),
            ]
        ),
        floats=[Float(CompletionsMenu(max_height=6), xcursor=True, ycursor=True)] if path else [],
    )
    return _run(body, bindings, screen, focus=field)


def reader(screen, text):
    """Show all of a text, with scrolling where it does not fit. Enter and Esc both return."""
    page, bindings = _Page([("", MARGIN + line + "\n") for line in text]), KeyBindings()

    @bindings.add("up")
    @bindings.add("down")
    def scroll(event):
        page.move(-1 if event.key_sequence[0].key == "up" else 1)

    bindings.add("pageup")(page.turn)
    bindings.add("pagedown")(page.turn)

    @bindings.add("enter")
    def done(event):
        event.app.exit()

    hint = FormattedTextControl(lambda: [("class:accent", MARGIN + "   " + page.hidden())])
    body = HSplit(
        [
            _text_window(_header(screen)),
            page.window,
            Window(hint, height=1, always_hide_cursor=True),
            _footer(screen, "↑↓ scroll", "PgUp/PgDn page", gap=False),
        ]
    )
    return _run(body, bindings, screen, listing=page)


def waiting(message):
    """A one-line note while something slow runs; call the returned function to remove it."""
    line = MARGIN + message
    print(line, end="", flush=True)
    return lambda: print("\r" + " " * len(line) + "\r", end="", flush=True)


def progress(label, done, total):
    bar = 30
    filled = bar * done // total if total else 0
    line = f"\r{MARGIN}{label}  {'━' * filled}{'─' * (bar - filled)}  {done / 1e9:.1f} of {total / 1e9:.1f} GB"
    print(line, end="", flush=True)


def mark(good):
    """A check mark, a cross or a dash, with plain letters where the output cannot show them."""
    symbol, plain = {True: ("✓", "ok"), False: ("✗", "!!"), None: ("–", "--")}[good]
    try:
        symbol.encode(sys.stdout.encoding or "utf-8")
        return symbol
    except (UnicodeEncodeError, LookupError):
        return plain
