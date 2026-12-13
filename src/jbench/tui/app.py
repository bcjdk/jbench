from rich.text import Text
from textual.app import App, ComposeResult
from textual.widgets import Label, ListItem, ListView

from ..context import AppContext
from ..executor import default_executor
from ..links import sanitize
from .console import Console

# ponytail: placeholder board for the slice-0 PoC; the real board (slice 2) uses WorkloadService.
_BOARD_JQL = "assignee = currentUser() ORDER BY updated DESC"


class JbenchApp(App):
    CSS = "#board { height: 1fr; }"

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

    def action_cancel_command(self) -> None:
        self.query_one(Console).cancel()
