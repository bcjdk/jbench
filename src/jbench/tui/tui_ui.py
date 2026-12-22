import asyncio
import contextlib
from typing import ClassVar

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Input, Label, OptionList, Select, SelectionList, Static
from textual.widgets.selection_list import Selection

from ..errors import Cancelled
from ..links import sanitize
from ..services.fields import FieldSpec, serialize


class PromptScreen(ModalScreen[int | None]):
    """Overlay choice. Esc -> None; ctrl+c cancels the whole running command."""

    DEFAULT_CSS = """
    PromptScreen { align: center middle; }
    PromptScreen > Vertical { width: 60; height: auto; max-height: 80%; border: round $accent;
                              background: $surface; padding: 0 1; }
    PromptScreen OptionList { height: auto; max-height: 15; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "dismiss_none", "Cancel"),
        Binding("ctrl+c", "app.cancel_command", "Cancel command", priority=True),
    ]

    def __init__(self, title: str, options: list[str]):
        super().__init__()
        self._title = title
        self._options = options

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(Text(self._title))
            yield OptionList(*(Text(o) for o in self._options))

    def on_mount(self) -> None:
        self.query_one(OptionList).highlighted = 0

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option_index)

    def action_dismiss_none(self) -> None:
        self.dismiss(None)


class TextPromptScreen(ModalScreen[str | None]):
    """Overlay free-text prompt. Enter -> text; Esc -> None; ctrl+c cancels the command."""

    DEFAULT_CSS = """
    TextPromptScreen { align: center middle; }
    TextPromptScreen > Vertical { width: 60; height: auto; border: round $accent;
                                  background: $surface; padding: 0 1; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "dismiss_none", "Cancel"),
        Binding("ctrl+c", "app.cancel_command", "Cancel command", priority=True),
    ]

    def __init__(self, prompt: str, secret: bool):
        super().__init__()
        self._prompt = prompt
        self._secret = secret

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(Text(self._prompt))
            yield Input(password=self._secret)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.dismiss(event.value)

    def action_dismiss_none(self) -> None:
        self.dismiss(None)


class FieldsScreen(ModalScreen[tuple[bool, dict]]):
    """Overlay for Jira-required fields. Result: (submitted, values); values are kept on cancel."""

    DEFAULT_CSS = """
    FieldsScreen { align: center middle; }
    FieldsScreen > Vertical { width: 70; height: auto; max-height: 90%; border: round $accent;
                              background: $surface; padding: 0 1; }
    FieldsScreen VerticalScroll { height: auto; max-height: 28; }
    FieldsScreen SelectionList { height: auto; max-height: 6; }
    FieldsScreen .err { color: $error; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "cancel", "Cancel"),
        Binding("ctrl+s", "submit", "Submit"),
        Binding("ctrl+c", "app.cancel_command", "Cancel command", priority=True),
    ]

    def __init__(self, title: str, specs: list[FieldSpec], values: dict,
                 heading: str = "required fields"):
        super().__init__()
        self._title = title
        self._heading = heading
        self._specs = specs
        self._values = values

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(Text(f"{self._title}: {self._heading} (tab next, ctrl+s submit, esc cancel)"))
            with VerticalScroll():
                for i, s in enumerate(self._specs):
                    prev = self._values.get(s.field_id)
                    ids = [prev] if isinstance(prev, str) else list(prev or [])
                    yield Label(Text(sanitize(s.name)))
                    if s.kind == "option":
                        sel = Select([(Text(sanitize(o.name)), o.id) for o in s.options], id=f"f{i}")
                        if ids and ids[0] in {o.id for o in s.options}:
                            sel.value = ids[0]
                        yield sel
                    elif s.kind == "multi_option":
                        yield SelectionList(*(Selection(Text(sanitize(o.name)), o.id, o.id in ids)
                                              for o in s.options), id=f"f{i}")
                    else:
                        text = prev if isinstance(prev, str) else " ".join(ids)
                        if s.kind == "labels":
                            text = text.replace(",", " ")
                        yield Input(text, id=f"f{i}")
                    yield Static("", id=f"e{i}", classes="err")

    def on_mount(self) -> None:
        self.query_one("#f0").focus()

    def _raw(self, i: int, s: FieldSpec) -> str | list[str]:
        w = self.query_one(f"#f{i}")
        if isinstance(w, SelectionList):
            return [str(v) for v in w.selected]
        if isinstance(w, Select):
            return "" if w.is_blank() else str(w.value)
        assert isinstance(w, Input)
        return ",".join(w.value.split()) if s.kind == "labels" else w.value

    def _collect(self) -> dict:
        return {s.field_id: self._raw(i, s) for i, s in enumerate(self._specs)}

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == f"f{len(self._specs) - 1}":
            self.action_submit()
        else:
            self.focus_next()

    def action_submit(self) -> None:
        values = self._collect()
        first_bad = None
        for i, s in enumerate(self._specs):
            msg = ""
            try:
                serialize(s, values[s.field_id])
            except ValueError as e:
                msg = str(e)
                first_bad = i if first_bad is None else first_bad
            self.query_one(f"#e{i}", Static).update(Text(msg))
        if first_bad is None:
            self.dismiss((True, values))
        else:
            self.query_one(f"#f{first_bad}").focus()

    def action_cancel(self) -> None:
        self.dismiss((False, self._collect()))


class TuiUi:
    interactive = True

    def __init__(self, app: App):
        self.app = app

    async def _wait(self, screen: ModalScreen):
        try:
            # Must run inside a worker (push_screen_wait requirement).
            return await self.app.push_screen_wait(screen)
        except asyncio.CancelledError:
            # push_screen_wait shields its future, so cancelling the worker leaves the
            # modal on the stack; close it ourselves.
            self.app.call_later(self._close, screen)
            raise

    async def choose(self, title: str, options: list[str]) -> int:
        picked = await self._wait(PromptScreen(title, options))
        if picked is None:
            raise Cancelled()
        return picked

    async def _close(self, screen: ModalScreen) -> None:
        # Textual has no public "remove a non-top screen": dismiss whatever was pushed above
        # the prompt (it belonged to the cancelled interaction), then the prompt itself.
        with contextlib.suppress(Exception):  # runs via call_later: must never crash the app
            while screen in self.app.screen_stack:
                await self.app.screen.dismiss(None)

    async def ask_text(self, prompt: str, secret: bool = False) -> str:
        text = await self._wait(TextPromptScreen(prompt, secret))
        if text is None:
            raise Cancelled()
        return text

    async def ask_fields(self, title: str, specs: list[FieldSpec],
                         values: dict[str, str | list[str]]) -> dict[str, str | list[str]]:
        ok, got = await self._wait(FieldsScreen(title, specs, values))
        if not ok:
            values.update(got)  # keep what was typed for the caller's next attempt
            raise Cancelled()
        return got

    async def confirm(self, prompt: str) -> bool:
        return await self.choose(prompt, ["Yes", "No"]) == 0
