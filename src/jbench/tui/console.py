import asyncio
import contextlib
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from typing import ClassVar

from rich.style import Style
from rich.text import Text
from textual.app import ComposeResult, ScreenStackError
from textual.binding import Binding, BindingType
from textual.containers import Horizontal
from textual.css.query import NoMatches
from textual.dom import NoScreen
from textual.selection import Selection
from textual.strip import Strip
from textual.widget import Widget
from textual.widgets import Input, RichLog, Static
from textual.worker import Worker

from ..cli.commands import check_scope, parse_line, split_line
from ..cli.render import render, render_error, render_target, render_warnings
from ..errors import Cancelled, ExitCode, JbenchError
from ..executor import Executor
from ..history import History
from ..links import sanitize
from ..models import Issue
from ..outcome import REPORT, ExecReport
from ..requests import (
    AddRequest,
    FieldsRequest,
    HistoryClearRequest,
    ReconcileRequest,
    SubRequest,
)
from ..results import FieldList, IssueDetail, Message, Opened, WriteResult
from .board import RefLinks
from .complete import complete
from .help import HistorySearchScreen
from .rich_render import render_rich
from .theme import role_styles
from .tui_ui import TuiUi

BUSY = "busy: a command is running (ctrl+c to cancel)"
WRITES = {"add", "sub", "reconcile"}
RESULT_HOOKS = WRITES | {"fields"}
NEVER_REFILL = {ExitCode.UNKNOWN_OUTCOME, ExitCode.ACKED_DETAILS_UNAVAILABLE}


@dataclass(eq=False)
class Execution:
    """One console run. Identity, not the line text, tells two identical lines apart; the
    report is filled by the services while it runs (see jbench.outcome)."""
    id: int
    line: str
    typed: bool
    report: ExecReport = field(default_factory=ExecReport)
    settled: bool = False  # its completion has been delivered (once)
    kind: str | None = None  # add/sub/reconcile/fields as parsed (see `command_kind`), else None

    def __post_init__(self) -> None:
        if self.kind is None:
            self.kind = command_kind(self.line)


def command_kind(line: str) -> str | None:
    """Which result hook a line belongs to, from the same `split_line` + `parse_line` that decide
    what runs (so `"reconcile" OP` is a reconcile). None: not a hooked command, or unparseable."""
    words: list[str] = []
    try:
        words = split_line("help" if line == "?" else line)
        request = parse_line(words).request
        if request is None:  # `add --help`: nothing runs, but the run still settles as that verb
            raise ValueError(line)
    except Exception:  # noqa: BLE001 - malformed input never reaches routing
        # Nothing ran, so no report exists: a board-submitted line still has to be settled as
        # not created. Its intended verb is its first parsed word (never the raw text).
        return words[0] if words and words[0] in RESULT_HOOKS else None
    if isinstance(request, ReconcileRequest):
        return "reconcile"
    if isinstance(request, SubRequest):
        return "sub"
    if isinstance(request, AddRequest):
        return "add"
    if isinstance(request, FieldsRequest):
        return "fields"
    return None


class ConsoleInput(Input):
    # Priority so it beats the copy binding; JbenchApp.check_action lets it fire only while a
    # command runs. Redeclaring ctrl+c drops Input's inherited copy, so re-add it as fallback.
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("ctrl+c", "app.cancel_command", "Cancel command", priority=True),
        Binding("ctrl+c", "copy", "Copy selected text", show=False),
        # Focus-scoped: up/down walk history only while this input has focus.
        Binding("up", "history(-1)", show=False),
        Binding("down", "history(1)", show=False),
        Binding("ctrl+r", "search", "History search"),
        # Priority so it beats focus traversal; check_action lets it fire only with candidates.
        Binding("tab", "complete", "Complete", priority=True),
    ]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.entries: list[str] = []
        self._pos: int | None = None  # None: not browsing
        self._draft = ""
        # Set by the app: () -> (issue keys, project keys) for completion.
        self.sources: Callable[[], tuple[list[str], list[str]]] = lambda: ([], [])

    def _candidates(self) -> list[str]:
        keys, projects = self.sources()
        return complete(self.value, self.cursor_position, keys, projects)

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "complete":
            return bool(self._candidates())
        return True

    def action_complete(self) -> None:
        cands = self._candidates()
        head = self.value[:self.cursor_position]
        start = len(head) - (0 if not head or head[-1].isspace() else len(head.split()[-1]))
        word = self.value[start:self.cursor_position]
        fill = os.path.commonprefix(cands)
        if len(fill) > len(word) or len(cands) == 1:
            self.value = self.value[:start] + fill + self.value[self.cursor_position:]
            self.cursor_position = start + len(fill)
        if len(cands) > 1:
            self.screen.query_one(Console).log_line(sanitize("  ".join(cands)), dim=True)

    def action_history(self, step: int) -> None:
        if self._pos is None:
            if step > 0 or not self.entries:
                return
            self._draft, self._pos = self.value, len(self.entries)
        self._pos = max(0, min(self._pos + step, len(self.entries)))
        if self._pos == len(self.entries):
            self._pos, self.value = None, self._draft
        else:
            self.value = self.entries[self._pos]
        self.cursor_position = len(self.value)

    def action_search(self) -> None:
        def chosen(entry: str | None) -> None:
            if entry is not None:
                self._pos, self.value = None, entry
                self.cursor_position = len(entry)

        self.app.push_screen(HistorySearchScreen(self.entries), chosen)  # escape: draft untouched

    def remember(self, line: str) -> None:
        self._pos = None
        if not self.entries or self.entries[-1] != line:
            self.entries.append(line)


class ConsoleLog(RefLinks, RichLog):
    """Console output; human results carry clickable Jira references. Mouse-drag selects text
    (ctrl+c copies): RichLog has no selection support, so lines carry offsets here."""

    # A drag focuses the log; ctrl+c must still cancel a running command (check_action lets this
    # fire only while busy, otherwise it falls through to the screen's copy).
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("ctrl+c", "app.cancel_command", "Cancel command", priority=True, show=False)]

    def get_selection(self, selection: Selection) -> tuple[str, str] | None:
        return selection.extract("\n".join(strip.text for strip in self.lines)), "\n"

    def selection_updated(self, selection: Selection | None) -> None:
        self._line_cache.clear()
        self.refresh()

    def _render_line(self, y: int, scroll_x: int, width: int) -> Strip:
        if y >= len(self.lines):
            return Strip.blank(width, self.rich_style)
        strip, sel = self.lines[y], self.text_selection
        if sel is not None and (span := sel.get_span(y)) is not None:
            # ponytail: character offsets used as cells, like Textual's Log; wide glyphs skew it
            start, end = span
            size = strip.cell_length
            start, end = min(max(start, 0), size), size if end == -1 else min(max(end, 0), size)
            if start < end:  # a span wholly past the line's end highlights nothing
                head, mid, tail = strip.divide([start, end, size])
                style = self.screen.get_component_rich_style("screen--selection")
                strip = Strip.join([head, mid.apply_style(style), tail])
        # max_lines is never set here, so _start_line stays 0 and (y, scroll_x, width) is unique.
        elif (y, scroll_x, width) in self._line_cache:
            return self._line_cache[(y, scroll_x, width)]
        line = strip.crop_extend(scroll_x, scroll_x + width, self.rich_style).apply_offsets(scroll_x, y)
        if sel is None:
            self._line_cache[(y, scroll_x, width)] = line
        return line


class Console(Widget):
    DEFAULT_CSS = """
    Console { height: 1fr; }
    Console > RichLog { height: 1fr; }
    #console-row { height: 3; }
    #console-prompt { width: auto; height: 3; padding: 0 1; content-align: left middle;
                      color: $jb-muted; }
    Console:focus-within #console-prompt { color: $jb-context; text-style: bold; }
    #console-input { width: 1fr; }
    """

    def __init__(self, executor: Executor, **kw):
        super().__init__(**kw)
        self.executor = executor
        self._worker: Worker | None = None
        self._started: Worker | None = None  # last worker whose _run began
        self._execution: Execution | None = None
        self._counter = 0
        self.history: History | None = None
        self._hist_lock = asyncio.Lock()  # one load-then-rewrite at a time
        # Set by the app: lets `show KEY` refresh a board card (token taken before the call).
        self.on_issue: Callable[[float, Issue], None] | None = None
        self.token: Callable[[], float] | None = None
        # Set by the app: told about every finished add/sub/reconcile line (typed or not).
        self.on_write_done: Callable[[Execution, WriteResult | None, JbenchError | None], None] | None = None
        # Same for `fields` lines (the board's `tab`): told the FieldList or the error.
        self.on_fields_done: Callable[[str, FieldList | None, JbenchError | None], None] | None = None
        # The workspace clears under the append lock and forgets the in-memory entries too.
        executor.register(HistoryClearRequest, self._clear_history)

    def compose(self) -> ComposeResult:
        yield ConsoleLog(id="console-output", wrap=True, markup=False, highlight=False)
        with Horizontal(id="console-row"):
            yield Static("jbench ›", id="console-prompt", markup=False)
            yield ConsoleInput(placeholder="help", id="console-input")

    def refresh_prompt(self) -> None:
        """`jbench [KEY] ›` with the working context in the theme's context colour."""
        key = self.executor.ctx.working_context
        text = Text("jbench ")
        if key:
            text.append(f"[{key}]", style=role_styles(self.app.get_css_variables())["context"])
            text.append(" ")
        text.append("›")
        self.query_one("#console-prompt", Static).update(text)

    async def on_mount(self) -> None:
        self.query_one(ConsoleInput).border_title = "Console"
        self.refresh_prompt()
        cfg = self.executor.ctx.config_or_none()
        if cfg is not None:
            self.history = History.for_identity(cfg.identity, cfg.history)
            if self.history.enabled:
                self.query_one(ConsoleInput).entries = await asyncio.to_thread(self.history.load)

    async def _clear_history(self, req, ctx, ui) -> Message:
        cfg = ctx.require_config()
        async with self._hist_lock:  # queued appends land first, then the file goes
            await asyncio.to_thread(History.for_identity(cfg.identity, cfg.history).clear)
            inp = self.query_one(ConsoleInput)
            inp.entries, inp._pos = [], None
        return Message(text="History cleared")

    def _record(self, line: str) -> None:
        h = self.history
        if h is None or self.executor.ctx.identity_blocked:
            return
        entry = h.accept(line)
        if entry is None:
            return
        with contextlib.suppress(JbenchError):  # `history clear` is never itself recorded
            if isinstance(parse_line(split_line(line)).request, HistoryClearRequest):
                return
        self.query_one(ConsoleInput).remember(entry)

        async def write() -> None:
            async with self._hist_lock:
                await asyncio.to_thread(h.append, entry)

        self.run_worker(write, group="history", exit_on_error=False)

    def log_line(self, text: str | Text, dim: bool = False) -> None:
        # Always a literal Text: Jira content must never be parsed as markup.
        line = text if isinstance(text, Text) else Text(text, style=Style(dim=True) + role_styles(self.app.get_css_variables())["muted"] if dim else "")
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
        if line.casefold() == "engage":  # a small hidden reply: not a command, nothing runs or is kept
            self.log_line("Make it so.")
            return
        self._record(line)
        self.start(line, typed=True)

    def start(self, line: str, typed: bool = False, exact_project: bool = False) -> Execution | None:
        """Run `line` as a command (typed, or issued by a board action); None when busy.
        `exact_project`: the caller built `-p` from a Jira key (board lane), so no name lookup."""
        if self.busy:
            self.log_line(BUSY)
            return None
        self._counter += 1
        self._execution = ex = Execution(self._counter, line, typed)
        # A callable, not a coroutine object: a worker cancelled before its first step
        # would otherwise leave an un-awaited coroutine behind.
        self._worker = self.run_worker(partial(self._run, ex, exact_project), group="command",
                                       exit_on_error=False)
        return ex

    async def _run(self, ex: Execution, exact_project: bool = False) -> None:
        line = ex.line
        self._started = worker = self._worker  # busy-gating: only the latest worker can start
        token = REPORT.set(ex.report)  # per execution: the worker's task runs this directly
        try:
            parsed = parse_line(split_line("help" if line == "?" else line))
            if parsed.help is not None:
                self.log_line(parsed.help.text)
                self._write_done(ex, None, None)  # a help run settles like any other
                return
            check_scope(parsed.request, "workspace")  # before the executor: init must never run here
            if exact_project and isinstance(parsed.request, AddRequest | FieldsRequest):
                parsed.request = parsed.request.model_copy(update={"project_is_key": True})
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
            self._write_done(ex, result, None)
        except asyncio.CancelledError:
            # App shutting down: widgets/screens already gone.
            with contextlib.suppress(NoMatches, NoScreen, ScreenStackError):
                self._fail("cancelled", ex, worker)  # after the command has unwound
            raise
        except Cancelled as e:
            self._fail("cancelled", ex, worker, e)
        except JbenchError as e:
            self._fail(render_error(e, as_json=False), ex, worker, e)
        except Exception as e:  # noqa: BLE001 - a command must never take down the TUI
            msg = f"error: {sanitize(str(e))}"
            self._fail(msg, ex, worker, JbenchError(ExitCode.INTERNAL, "internal", msg))
        finally:
            REPORT.reset(token)

    def _write_done(self, ex: Execution, result: object, error: JbenchError | None) -> None:
        if ex.settled:
            return  # a completion is delivered once, whichever path settles it first
        ex.settled = True
        line = ex.line
        verb = ex.kind
        if verb not in RESULT_HOOKS:
            return
        if verb in WRITES and self.on_write_done is not None:
            self.on_write_done(ex, result if isinstance(result, WriteResult) else None, error)
        elif verb == "fields" and self.on_fields_done is not None:
            self.on_fields_done(line, result if isinstance(result, FieldList) else None, error)

    def _fail(self, message: str, ex: Execution, worker: Worker | None,
              error: JbenchError | None = None) -> None:
        """Log a failure and give the user back the line they typed, unless a newer
        submission has replaced this worker (a late unwind must not resurrect an old line).
        Board-started commands never fill the input; hidden or covered, they toast."""
        self.log_line(message)
        self._write_done(ex, None, error or Cancelled())
        if not ex.typed:
            if not self.display or self.screen is not self.app.screen:
                self.notify(message, severity="error", markup=False)  # message is sanitized
            return
        if error is not None and error.code in NEVER_REFILL:
            return  # the write may have happened (10) or did (12): offering it again invites a repeat
        inp = self.query_one("#console-input", Input)
        if self._worker is worker and not inp.value:  # never clobber text typed while it ran
            inp.value = ex.line

    def cancel(self) -> None:
        w = self._worker
        if self.busy:
            w.cancel()  # TuiUi.choose dismisses any open prompt
            if self._started is not w:  # cancelled before its first step: _run never runs
                self._fail("cancelled", self._execution, w)
