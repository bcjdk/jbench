import asyncio
import contextlib
import shlex
from collections.abc import Callable
from dataclasses import replace
from typing import ClassVar

from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal
from textual.css.query import NoMatches
from textual.geometry import Size
from textual.reactive import reactive
from textual.widgets import Footer, Input, Static

from ..config import Config, UiSettings, update_config
from ..context import AppContext
from ..errors import ExitCode, JbenchError
from ..executor import apply_context, default_executor
from ..links import ISSUE_RE, PROJECT_RE, sanitize
from ..requests import ContextRequest, ModeRequest, QuitRequest, RefreshRequest
from ..results import ContextInfo, Message
from ..store import BoardStore, PendingOp, StatusMark
from .board import Board, describe_log
from .board_model import ViewState
from .console import BUSY, Console, ConsoleInput, Execution
from .help import HelpScreen
from .preview import ContextMenu, PendingPreviewScreen, PreviewScreen
from .sync import IDENTITY_FAILED, Syncer
from .theme import resolve, variables

CHROME = 2  # header + footer rows
MIN_CONSOLE, BOARD_RESERVE = 3, 6
COMPACT_ROWS, COMPACT_COLS = 14, 90
SPLIT_MIN = (80, 24)
TOO_SMALL = (60, 15)


class FilterInput(Input):
    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "app.clear_filter", "Clear filter")]


class JbenchApp(App):
    CSS = """
    #header { height: 1; background: $panel; }
    #header-text { width: 1fr; height: 1; padding: 0 1; }
    #header-text.-stale { color: $jb-stale; }
    #header-text.-partial { color: $jb-stale; }
    #header-text.-failed { color: $jb-failed; }
    #filter { width: 28; height: 1; border: none; padding: 0 1; }
    #summary, #notice { height: 1; padding: 0 1; display: none; }
    #notice { background: $warning; color: $text; }
    #board { height: 1fr; }
    #board > #board-header { color: $jb-lane-header; }
    Input > .input--placeholder { color: $jb-muted; text-style: none; }
    #console { height: 9; }
    """
    # ctrl+c is non-priority: it reaches the app from any focus (e.g. the board) unless a widget
    # handles it. Idle (check_action False) it falls back to App's "how to quit" hint, which
    # redeclaring ctrl+c would otherwise drop.
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("ctrl+c", "cancel_command", "Cancel command", show=False),
        Binding("ctrl+c", "help_quit", show=False, system=True),
        Binding("f2", "key_mode('console')", "Console"),
        Binding("f3", "key_mode('board')", "Board"),
        Binding("f4", "key_mode('split')", "Split"),
        Binding("ctrl+t", "toggle_focus", "Board/Console"),
        Binding("f7", "resize_console(-2)", "Console -", show=False),
        Binding("f8", "resize_console(2)", "Console +", show=False),
        Binding("colon", "focus_console", "Console", key_display=":"),
        Binding("slash", "focus_filter", "Filter", key_display="/"),
        Binding("escape", "focus_board", "Board", show=False),
        Binding("question_mark", "board_help", "Help", key_display="?"),
        Binding("f1", "show_help", "Help", show=False, priority=True),
    ]
    ENABLE_COMMAND_PALETTE = False  # design §3.4: no separate palette; the console is the palette
    mode: reactive[str] = reactive("split", init=False)

    def __init__(self, ctx: AppContext, store: BoardStore | None = None,
                 syncer_factory: Callable | None = None):
        super().__init__()
        self.ctx = ctx
        self.executor = default_executor(ctx)
        self.executor.register(RefreshRequest, self._do_refresh)
        self.executor.register(ContextRequest, self._do_context)
        self.executor.register(ModeRequest, self._do_mode)
        self.executor.register(QuitRequest, self._do_quit)
        self.store = store or BoardStore()
        ctx.store = self.store  # an identity mismatch from any path blanks the board
        cfg = ctx.config_or_none()
        # syncer_factory(ctx, store) lets tests inject sleep/clock; it may return None (no sync).
        factory = syncer_factory or (
            (lambda c, s: Syncer(c, s, cfg.refresh_seconds)) if cfg else None)
        self.syncer: Syncer | None = factory(ctx, self.store) if factory else None
        self._ui0 = cfg.ui if cfg else UiSettings()
        self.set_reactive(JbenchApp.mode, self._ui0.mode)
        self.console_height = self._ui0.console_height
        self._small: bool | None = None  # board region below the compact threshold
        self._want = "console" if self._ui0.mode == "console" else "board"  # preferred focus pane
        self._forcing = False
        self._tiny_pane: str | None = None  # ctrl+t's single-pane choice in a tiny terminal
        self._compact = self._ui0.compact
        self._term = Size(80, 24)

    def get_theme_variable_defaults(self) -> dict[str, str]:
        cfg = ctx.config_or_none() if (ctx := getattr(self, "ctx", None)) else None
        return {**super().get_theme_variable_defaults(), **variables(cfg.theme if cfg else {})}

    # -- composition ---------------------------------------------------------------------
    def compose(self) -> ComposeResult:
        cfg = self.ctx.config_or_none()
        board = Board(self.store, cfg.site_host if cfg else None)
        board.id = "board"
        board.set_reactive(Board.view, ViewState(compact=self._ui0.compact))
        with Horizontal(id="header"):
            yield Static("", id="header-text", markup=False)
            yield FilterInput(placeholder="/ filter", id="filter")
        yield Static("", id="notice", markup=False)
        yield Static("", id="summary", markup=False)
        yield board
        yield Console(self.executor, id="console")
        yield Footer()

    def on_mount(self) -> None:
        self._term = self.size
        console0 = self.query_one(Console)
        for w in resolve(cfg.theme)[1] if (cfg := self.ctx.config_or_none()) else ():
            console0.log_line(w)
        self.store.subscribe(self._on_store)
        console = self.query_one(Console)
        console.on_issue, console.token = self.store.update_issue, self.store.token
        board = self.query_one(Board)
        board.run_line, console.on_write_done = self._run_from_board, board.write_done
        console.on_fields_done = board.fields_done
        self.run_worker(self._recover, group="recover", exit_on_error=False)
        self.query_one("#console-input", ConsoleInput).sources = lambda: (
            [i.key for i in self.store.issues()],
            sorted({i.project.key for i in self.store.issues()}
                   | set(cfg.projects.aliases if (cfg := self.ctx.config_or_none()) else {})))
        self.watch(self.query_one(Board), "view", self._on_view, init=False)
        self._apply_layout()
        self._refresh_header()
        other = "board" if self._want == "console" else "console"
        self._focus_pane(self._want if self._shown(self._want) else other)  # never a hidden pane
        if self.syncer is not None:
            self.syncer.on_warning = console.log_line
            self.run_worker(self.syncer.run_forever, group="sync", exit_on_error=False)
            self.set_interval(1, self._on_store)  # "synced Ns ago" and retry countdowns

    async def on_unmount(self) -> None:
        if self.syncer is not None:
            self.syncer.stop()
        with contextlib.suppress(Exception):  # best-effort: never blocks quitting
            await self._save_layout()
        with contextlib.suppress(Exception):
            await self.ctx.aclose()

    async def _save_layout(self) -> None:
        cfg = self.ctx.config_or_none()
        if cfg is None:
            return
        compact = cfg.ui.compact if self._small else self._compact  # auto-compact is not a preference
        now = {"mode": self.mode, "console_height": self.console_height, "compact": compact}
        changed = {k: v for k, v in now.items() if getattr(cfg.ui, k) != v}
        if not changed:
            return

        def apply(c: Config) -> Config:  # only what changed here; the file may have been edited
            return c.model_copy(update={"ui": c.ui.model_copy(update=changed)})
        await asyncio.to_thread(update_config, cfg, apply)
        self.ctx.set_config(apply(cfg))

    # -- header / summary ----------------------------------------------------------------
    def sync_status(self) -> str:
        return self.syncer.status() if self.syncer else "loading"

    def _on_view(self, view: ViewState) -> None:
        self._compact = view.compact  # on_unmount runs after the widgets are gone
        self._refresh_header()

    def _on_store(self) -> None:
        if self.is_attached:
            self._refresh_header()

    def _refresh_header(self) -> None:
        issues = self.store.issues()
        n, m = len(issues), len({i.project.key for i in issues})
        text = f"jbench · Assigned to me · {n} issues · {m} projects · {self.sync_status()}"
        if self.ctx.working_context:
            text += f" · context {self.ctx.working_context}"
        if (f := self.query_one(Board).view.filter_text):
            text += f" [Filter: {f}]"
        head = self.query_one("#header-text", Static)
        status = self.sync_status()
        for name, word in (("-failed", "failed"), ("-partial", "partial"), ("-stale", "stale")):
            head.set_class(word in status.split(" ·")[0], name)
        head.update(Text(text))
        self.query_one("#summary", Static).update(
            Text(f"board hidden: {n} issues · {self.sync_status()}"))

    # -- layout --------------------------------------------------------------------------
    def _effective_mode(self) -> str:
        if self._too_small():
            return "console"
        if self._tiny() and self._tiny_pane:
            return self._tiny_pane  # ctrl+t's pane choice: transient, never the saved mode
        if self.mode == "split" and self._tiny():
            return "board"  # single pane; F2/F3 switch
        return self.mode

    # Thresholds mean "smaller than W x H" in both dimensions: 100x20 stays split (compact).
    def _too_small(self) -> bool:
        return self._term.width < TOO_SMALL[0] and self._term.height < TOO_SMALL[1]

    def _tiny(self) -> bool:
        return self._term.width < SPLIT_MIN[0] and self._term.height < SPLIT_MIN[1]

    def _console_rows(self) -> int:
        return max(MIN_CONSOLE, min(self.console_height, self._term.height - BOARD_RESERVE))

    def _apply_layout(self) -> None:
        w, h = self._term
        eff = self._effective_mode()
        board, console = self.query_one(Board), self.query_one(Console)
        board.display = eff != "console"
        console.display = eff != "board"
        console.styles.height = self._console_rows() if eff == "split" else "1fr"
        self.query_one("#summary").display = eff == "console"
        self.query_one("#notice").display = self._too_small()
        if self.query_one("#notice").display:
            self.query_one("#notice", Static).update(Text("terminal too small - enlarge the window"))
        if eff != "console":
            rows = h - CHROME - (self._console_rows() if eff == "split" else 0)
            small = rows < COMPACT_ROWS or w < COMPACT_COLS
            if small != self._small:  # crossing the threshold overrides a manual `v`
                if small or self._small is not None:
                    board.view = replace(board.view, compact=small)
                self._small = small
        self._settle_focus(eff)

    def on_resize(self, event: events.Resize) -> None:
        self._term = event.size  # App.size lags the event by a timer tick
        if self.is_running and self.screen_stack:
            self._apply_layout()

    def watch_mode(self) -> None:
        if self.is_running and self.is_mounted:
            self._apply_layout()

    def _pane(self) -> str | None:
        if not self._screen_stack:  # shutting down: a late focus event has no screen to ask
            return None
        f = self.focused
        if f is None:
            return None
        for n in f.ancestors_with_self:
            if isinstance(n, Board):
                return "board"
            if isinstance(n, Console):
                return "console"
        return None

    def _shown(self, pane: str) -> bool:
        return self._effective_mode() in ("split", pane)

    def _focus_pane(self, pane: str) -> None:
        self._forcing = True
        try:
            (self.query_one(Board) if pane == "board" else self.query_one("#console-input")).focus()
        finally:
            self._forcing = False

    def _settle_focus(self, eff: str) -> None:
        cur = self._pane()
        if cur is None:
            return  # filter input / modal: leave it
        if not self._shown(cur):
            self._focus_pane("board" if cur == "console" else "console")
        elif cur != self._want and self._shown(self._want):
            self._focus_pane(self._want)

    def on_descendant_focus(self, event: events.DescendantFocus) -> None:
        if not self._forcing and (pane := self._pane()):
            self._want = pane

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        try:
            console = self.query_one(Console)
        except NoMatches:
            return False
        if action == "cancel_command":  # idle ctrl+c falls through (e.g. Input copy)
            return console.busy
        if action in ("focus_console", "focus_filter", "board_help"):
            return self._pane() == "board"  # single-key shortcuts only with board focus
        if action == "focus_board":
            return self._pane() == "console"
        if action == "show_help":
            return not isinstance(self.screen, HelpScreen)
        if action in ("set_mode", "key_mode", "toggle_focus", "resize_console"):
            return len(self.screen_stack) == 1 and not (
                action == "toggle_focus" and self._too_small())
        return True

    def copy_to_clipboard(self, text: str) -> None:
        super().copy_to_clipboard(text)  # OSC 52: the terminal may silently refuse it
        self.notify(f"Copied {len(text)} characters (nothing pastes? see F1)", markup=False)

    # -- actions -------------------------------------------------------------------------
    def action_cancel_command(self) -> None:
        self.query_one(Console).cancel()

    def _echo(self, command: str) -> None:
        """Board actions show the console command they correspond to (cfg.echo_commands)."""
        cfg = self.ctx.config_or_none()
        if cfg is None or cfg.echo_commands:
            self.query_one(Console).log_line(f"› {command}   (from board)", dim=True)

    async def _do_refresh(self, req, ctx, ui) -> Message:
        if self.syncer is None:
            return Message(text="Nothing to refresh")
        await self.syncer.refresh_now()
        status, state = self.syncer.status(), self.store.state
        if state in ("auth_failed", "blocked"):
            raise JbenchError(ExitCode.AUTH, state, status)
        if state == "failed" or status.startswith(IDENTITY_FAILED):
            raise JbenchError(ExitCode.NETWORK, "refresh_failed", status)
        return Message(text=f"Refreshed · {status}")

    async def _do_context(self, req: ContextRequest, ctx, ui) -> ContextInfo:
        info = await apply_context(req, ctx)  # no shell line: the session changes in place
        self.query_one(Console).refresh_prompt()
        self._refresh_header()
        return info

    async def _do_mode(self, req: ModeRequest, ctx, ui) -> Message:
        self.action_set_mode(req.mode)
        return Message(text=f"Mode: {req.mode}")

    async def _do_quit(self, req, ctx, ui) -> Message:
        self.exit()
        return Message(text="Bye")

    def action_key_mode(self, mode: str) -> None:
        self._echo(f"mode {mode}")
        self.action_set_mode(mode)

    def action_set_mode(self, mode: str) -> None:
        self._tiny_pane = None
        self.mode = mode
        if mode == "split":
            self._apply_layout()  # watch_mode does not fire when the mode is unchanged
            return
        self._apply_layout()
        self._focus_pane("board" if mode == "board" else "console")
        self._want = "board" if mode == "board" else "console"

    def action_toggle_focus(self) -> None:
        target = "console" if self._pane() == "board" else "board"
        if not self._shown(target):
            if self._tiny():
                self._tiny_pane = target
            else:
                self.mode = "split"
            self._apply_layout()
        self._focus_pane(target)
        self._want = target

    def action_resize_console(self, delta: int) -> None:
        self.console_height = max(MIN_CONSOLE, min(self._console_rows() + int(delta),
                                                    self._term.height - BOARD_RESERVE))
        self._apply_layout()

    def action_board_help(self) -> None:
        self.action_show_help()

    def action_show_help(self) -> None:
        layer = "overlay" if len(self.screen_stack) > 1 else (self._pane() or "board")
        self.push_screen(HelpScreen(layer, self.screen))  # dismissing restores focus to the origin

    def action_focus_console(self) -> None:
        self._focus_pane("console")

    def action_focus_board(self) -> None:
        self._focus_pane("board")

    def action_focus_filter(self) -> None:
        self.query_one("#filter", Input).focus()

    def action_clear_filter(self) -> None:
        self.query_one("#filter", Input).value = ""
        self._focus_pane("board")

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "filter":
            self.query_one(Board).set_filter(event.value)

    def _run_from_board(self, line: str) -> Execution | None:
        """Board capture runs the console command a user would type (D1); echoed if started.
        Board lines carry Jira keys (lane project, card, op), so `-p` skips the name lookup."""
        ex = self.query_one(Console).start(line, exact_project=True)
        if ex is not None:
            self._echo(line)
        return ex

    async def _recover(self) -> None:
        """Operations left `sent`/`unknown` by an earlier run (e.g. quit mid-create or mid-status
        change) become `?` cards/marks and one console notice; nothing is ever resent."""
        if self.ctx.config_or_none() is None:
            return  # not initialised: there is no action log
        token = self.store.token()  # before the read: a newer status change always wins
        try:
            log = await asyncio.to_thread(self.ctx.actionlog)
            ops = await asyncio.to_thread(log.unresolved)
        except Exception as e:  # noqa: BLE001 - surfaced, never fatal
            self.query_one(Console).log_line(f"could not read the action log: {sanitize(str(e))}")
            return
        if not ops:
            return
        n = len(ops)  # skipped ops count too: `log pending` lists them
        self.query_one(Console).log_line(
            f"{n} operation{' has' if n == 1 else 's have'} an unknown outcome — "
            "log pending · reconcile OP")
        known = {p.op for p in self.store.pending()}
        for r in ops:
            f = r.fields
            proj, parent = f.get("project", ""), f.get("parent", "-")
            if r.action == "create" and r.op not in known and PROJECT_RE.fullmatch(proj):
                self.store.set_pending(PendingOp(
                    op=r.op, project_key=proj, summary=f.get("summary", ""),
                    parent_key=parent if ISSUE_RE.fullmatch(parent) else None, state="unknown"))
        for r in reversed(ops):  # newest first: it takes the key, older ops of the key are blocked
            f = r.fields
            if r.action == "transition" and ISSUE_RE.fullmatch(f.get("key", "")):
                self.store.recover_mark(token, StatusMark(
                    op=r.op, key=f["key"], state="unknown", to_status=sanitize(f.get("to", ""))))

    def _open(self, ref: str) -> None:
        """Board, preview, menu and console-output opens all run `open REF` through the console
        (executor validates and fetches; the URL is always logged). Echo only if it started."""
        line = f"open {shlex.quote(ref)}"
        if self.query_one(Console).start(line):
            self._echo(line)
        else:
            self.notify(BUSY, severity="warning")  # visible over an open preview

    def on_board_open_requested(self, message: Board.OpenRequested) -> None:
        self._open(message.ref)

    def _preview(self, issue_id: str) -> None:
        if (issue := self.store.get(issue_id)) is None:
            return
        self._echo(f"show {shlex.quote(issue.key)}")
        self.push_screen(PreviewScreen(issue_id))  # dismissing restores focus to the board

    def on_board_preview_requested(self, message: Board.PreviewRequested) -> None:
        self._preview(message.issue_id)

    async def on_board_pending_preview_requested(self, message: Board.PendingPreviewRequested) -> None:
        """Enter on a `?` card: this session's snapshot if the board kept one, else what the action
        log says (summary and field ids only), read off the event loop."""
        board, op = self.query_one(Board), message.op
        body = board.entered_text(op)
        if body is None:
            p = next((p for p in self.store.pending() if p.op == op), None)
            if p is None:
                return
            logged: dict[str, str] | None = None
            if self.ctx.config_or_none() is not None:
                with contextlib.suppress(Exception):
                    log = await asyncio.to_thread(self.ctx.actionlog)
                    rec = (await asyncio.to_thread(log.operations)).get(op)
                    logged = rec.fields if rec is not None else {}
            body = board.entered_text(op) or Text(describe_log(p, logged))  # the outcome may have come
        self.push_screen(PendingPreviewScreen(f"Pending create · op {op}", body))

    def on_board_context_menu_requested(self, message: Board.ContextMenuRequested) -> None:
        iid = message.issue_id

        def chosen(choice: str | None) -> None:
            if choice == "preview":
                self._preview(iid)
            elif choice == "open" and (issue := self.store.get(iid)) is not None:
                self._open(issue.key)
            elif choice == "status":
                self.query_one(Board).request_status(iid)
            elif choice == "child":
                self.query_one(Board).request_child(iid)
        self.push_screen(ContextMenu(iid, (message.screen_x, message.screen_y)), callback=chosen)

    def on_board_refresh_requested(self, message: Board.RefreshRequested) -> None:
        self._echo("refresh")
        if self.syncer is not None:
            self.run_worker(self.syncer.refresh_now, group="refresh", exit_on_error=False)
