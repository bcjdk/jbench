import asyncio
import contextlib
from typing import ClassVar

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Label, OptionList

from ..errors import Cancelled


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


class TuiUi:
    interactive = True

    def __init__(self, app: App):
        self.app = app

    async def choose(self, title: str, options: list[str]) -> int:
        screen = PromptScreen(title, options)
        try:
            # Must run inside a worker (push_screen_wait requirement).
            picked = await self.app.push_screen_wait(screen)
        except asyncio.CancelledError:
            # push_screen_wait shields its future, so cancelling the worker leaves the
            # modal on the stack; close it ourselves.
            self.app.call_later(self._close, screen)
            raise
        if picked is None:
            raise Cancelled()
        return picked

    async def _close(self, screen: PromptScreen) -> None:
        # Textual has no public "remove a non-top screen": dismiss whatever was pushed above
        # the prompt (it belonged to the cancelled interaction), then the prompt itself.
        with contextlib.suppress(Exception):  # runs via call_later: must never crash the app
            while screen in self.app.screen_stack:
                await self.app.screen.dismiss(None)

    async def ask_text(self, prompt: str, secret: bool = False) -> str:
        # ponytail: not needed by the slice-0 PoC; text overlay arrives with capture (slice 3).
        raise NotImplementedError("TuiUi.ask_text")

    async def confirm(self, prompt: str) -> bool:
        return await self.choose(prompt, ["Yes", "No"]) == 0
