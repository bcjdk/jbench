from typing import ClassVar

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.widgets import Label, ListItem, ListView

from ..context import AppContext
from ..executor import default_executor
from ..links import sanitize
from .console import Console

# ponytail: placeholder board for the slice-0 PoC; the real board (slice 2) uses WorkloadService.
_BOARD_JQL = "assignee = currentUser() ORDER BY updated DESC"


class JbenchApp(App):
    CSS = "#board { height: 1fr; }"
    # Non-priority: reaches the app from any focus (e.g. the board) unless a widget handles it.
    # Idle (check_action False) it falls back to App's "how to quit" hint, which redeclaring
    # ctrl+c would otherwise drop.
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("ctrl+c", "cancel_command", "Cancel command", show=False),
        Binding("ctrl+c", "help_quit", show=False, system=True),
    ]

    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        self.executor = default_executor(ctx)

    def compose(self) -> ComposeResult:
        yield ListView(id="board")
        yield Console(self.executor, id="console")

    def on_mount(self) -> None:
        self.query_one("#console-input").focus()
        self.run_worker(self._load_board(), group="board", exit_on_error=False)

    async def on_unmount(self) -> None:
        await self.ctx.aclose()

    async def _load_board(self) -> None:
        try:
            page = await (await self.ctx.adapter()).search(_BOARD_JQL)
        except Exception as e:  # noqa: BLE001 - placeholder board; failure is shown, not fatal
            self.query_one(Console).log_line(f"error: board: {sanitize(str(e))}")
            return
        await self.query_one("#board", ListView).extend(
            ListItem(Label(Text(i.key))) for i in page.issues)

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "cancel_command":  # idle ctrl+c falls through (e.g. Input copy)
            return self.query_one(Console).busy
        return True

    def action_cancel_command(self) -> None:
        self.query_one(Console).cancel()
