import asyncio
import contextlib
from collections.abc import Callable
from functools import partial
from typing import ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.css.query import NoMatches
from textual.widget import Widget
from textual.widgets import Input, RichLog
from textual.worker import Worker

from ..cli.commands import check_scope, parse_line, split_line
from ..cli.render import render, render_error, render_target, render_warnings
from ..errors import Cancelled, JbenchError
from ..executor import Executor
from ..links import sanitize
from ..models import Issue
from ..results import IssueDetail, Opened
from .board import RefLinks
from .rich_render import render_rich
from .tui_ui import TuiUi

BUSY = "busy: a command is running (ctrl+c to cancel)"


class ConsoleInput(Input):
    # Priority so it beats the copy binding; JbenchApp.check_action lets it fire only while a
    # command runs. Redeclaring ctrl+c drops Input's inherited copy, so re-add it as fallback.
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("ctrl+c", "app.cancel_command", "Cancel command", priority=True),
        Binding("ctrl+c", "copy", "Copy selected text", show=False),
    ]


class ConsoleLog(RefLinks, RichLog):
    """Console output; human results carry clickable Jira references."""


class Console(Widget):
    DEFAULT_CSS = """
    Console { height: 1fr; }
    Console > RichLog { height: 1fr; }
    """

    def __init__(self, executor: Executor, **kw):
        super().__init__(**kw)
        self.executor = executor
        self._worker: Worker | None = None
        self._started: Worker | None = None  # last worker whose _run began
        self._line = ""
        # Set by the app: lets `show KEY` upsert the board store (token taken before the call).
        self.on_issue: Callable[[float, Issue], None] | None = None
        self.token: Callable[[], float] | None = None

    def compose(self) -> ComposeResult:
        yield ConsoleLog(id="console-output", wrap=True, markup=False, highlight=False)
        yield ConsoleInput(placeholder="jbench command (help)", id="console-input")

    def log_line(self, text: str | Text, dim: bool = False) -> None:
        # Always a literal Text: Jira content must never be parsed as markup.
        line = text if isinstance(text, Text) else Text(text, style="dim" if dim else "")
        self.query_one("#console-output", RichLog).write(line)

    @property
    def busy(self) -> bool:
        # is_cancelled too: Textual 8.2.8 leaves a worker cancelled before its first
        # step in RUNNING forever.
        w = self._worker
        return w is not None and not w.is_finished and not w.is_cancelled

    def on_input_submitted(self, event: Input.Submitted) -> None:
        line = event.value.strip()
        if not line:
            return
        if self.busy:
            self.log_line(BUSY)  # input text is kept
            return
        event.input.value = ""  # cleared while running; restored if the command fails
        self.log_line(f"> {line}")
        self.start(line)

    def start(self, line: str) -> bool:
        """Run `line` as a command (typed, or issued by a board action); False when busy."""
        if self.busy:
            self.log_line(BUSY)
            return False
        self._line = line
        # A callable, not a coroutine object: a worker cancelled before its first step
        # would otherwise leave an un-awaited coroutine behind.
        self._worker = self.run_worker(partial(self._run, line), group="command",
                                       exit_on_error=False)
        return True

    async def _run(self, line: str) -> None:
        self._started = worker = self._worker  # busy-gating: only the latest worker can start
        try:
            parsed = parse_line(split_line(line))
            if parsed.help is not None:
                self.log_line(parsed.help.text)
                return
            check_scope(parsed.request, "workspace")  # before the executor: init must never run here
            started = self.token() if self.token else 0.0
            result = await self.executor.run(parsed.request, TuiUi(self.app))
            if isinstance(result, IssueDetail) and self.on_issue:
                self.on_issue(started, result.issue)
            # Same site resolution as the CLI; the console never emits OSC 8 inside Textual.
            site, _ = render_target(self.executor.ctx, parsed.links, parsed.output, False)
            self.log_line(render_rich(result, site) if parsed.output == "human"
                          else render(result, parsed.output, site, links=False))
            for w in render_warnings(result):
                self.log_line(w)
            if isinstance(result, Opened) and not result.launched:  # console may be hidden
                self.notify(render(result, "human", site, links=False), markup=False)
        except asyncio.CancelledError:
            with contextlib.suppress(NoMatches):  # app shutting down: widgets already gone
                self._fail("cancelled", line, worker)  # after the command has unwound
            raise
        except Cancelled:
            self._fail("cancelled", line, worker)
        except JbenchError as e:
            self._fail(render_error(e, as_json=False), line, worker)
        except Exception as e:  # noqa: BLE001 - a command must never take down the TUI
            self._fail(f"error: {sanitize(str(e))}", line, worker)

    def _fail(self, message: str, line: str, worker: Worker | None) -> None:
        """Log a failure and give the user back the line they submitted, unless a newer
        submission has replaced this worker (a late unwind must not resurrect an old line)."""
        self.log_line(message)
        inp = self.query_one("#console-input", Input)
        if self._worker is worker and not inp.value:  # never clobber text typed while it ran
            inp.value = line

    def cancel(self) -> None:
        w = self._worker
        if self.busy:
            w.cancel()  # TuiUi.choose dismisses any open prompt
            if self._started is not w:  # cancelled before its first step: _run never runs
                self._fail("cancelled", self._line, w)
