"""Slice 2 / Task 7: split workspace shell (modes, focus, header/footer, resize, persistence)."""
import asyncio

from textual.widgets import Input, Static

from jbench.config import UiSettings, load_config, save_config
from jbench.context import AppContext
from jbench.jira.fake import FakeJira
from jbench.store import BoardStore
from jbench.tui.app import JbenchApp
from jbench.tui.board import Board
from jbench.tui.console import Console
from tests.cli.test_read_commands import CFG
from tests.helpers import DEMO, ME, OTHER, mk
from tests.tui.test_board_render import OPS, iss, wait_for


def make(ui: UiSettings | None = None, n: int = 3) -> JbenchApp:
    store = BoardStore()
    for i in [iss(k, summary=f"card {k}") for k in range(1, n + 1)] + [iss(9, project=OPS)]:
        store.apply_issue(store.token(), i)
    cfg = CFG.model_copy(update={"ui": ui or UiSettings()})
    ctx = AppContext.for_tests(FakeJira([mk(1, assignee=ME)], [DEMO]), config=cfg)
    return JbenchApp(ctx, store, syncer_factory=lambda c, s: None)  # layout only: no sync


def shown(app) -> tuple[bool, bool]:
    return app.query_one(Board).display, app.query_one(Console).display


def focus_pane(app) -> str | None:
    return app._pane()


def header(app) -> str:
    return str(app.query_one("#header-text", Static).render())


def log_text(app) -> str:
    return "\n".join(s.text for s in app.query_one("#console-output").lines)


async def settle(pilot):
    await pilot.pause()
    await pilot.pause()


async def test_split_layout_both_panes_visible():
    for size in ((120, 40), (100, 24)):
        app = make()
        async with app.run_test(size=size) as pilot:
            await settle(pilot)
            assert shown(app) == (True, True)
            board, console = app.query_one(Board), app.query_one(Console)
            assert board.region.height > 0 and console.region.height == 9
            assert board.region.bottom <= console.region.y
            assert header(app).startswith("jbench · Assigned to me · 4 issues · 2 projects · loading")


async def test_80x24_is_split():
    app = make()
    async with app.run_test(size=(80, 24)) as pilot:
        await settle(pilot)
        assert shown(app) == (True, True)


async def test_mode_roundtrip_preserves_state():
    app = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        board, inp = app.query_one(Board), app.query_one("#console-input", Input)
        inp.focus()
        await pilot.press(*"draft")
        app.query_one(Console).log_line("hello")
        await pilot.press("ctrl+t", "down")  # board focus, selection moves
        sel, scroll = board.selection, board.scroll_y
        await pilot.press("f2")
        await settle(pilot)
        assert shown(app) == (False, True) and focus_pane(app) == "console"
        await pilot.press("f3")
        await settle(pilot)
        assert shown(app) == (True, False) and focus_pane(app) == "board"
        await pilot.press("f4")
        await settle(pilot)
        assert shown(app) == (True, True)
        assert board.selection == sel and board.scroll_y == scroll
        assert inp.value == "draft" and "hello" in log_text(app)


async def test_shortcuts_never_fire_while_typing():
    app = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        board = app.query_one(Board)
        sel, view = board.selection, board.view
        mode = app.mode
        await pilot.press("colon")
        await pilot.press(*"nsvzoRjk/?")
        await settle(pilot)
        assert app.query_one("#console-input", Input).value == "nsvzoRjk/?"
        assert board.selection == sel and board.view == view and app.mode == mode
        assert focus_pane(app) == "console" and len(app.screen_stack) == 1


async def test_starting_focus():
    for mode in ("split", "board", "console"):
        app = make(UiSettings(mode=mode))
        async with app.run_test(size=(120, 40)) as pilot:
            await settle(pilot)
            expected = app.query_one("#console-input", Input) if mode == "console" else app.query_one(Board)
            assert app.focused is expected


async def test_ctrl_t_colon_escape_focus():
    app = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        assert focus_pane(app) == "board"
        await pilot.press("colon")
        assert focus_pane(app) == "console"
        await pilot.press(*"abc")
        await pilot.press("escape")
        assert focus_pane(app) == "board"
        await pilot.press("colon")
        assert focus_pane(app) == "console"
        assert app.query_one("#console-input", Input).value == "abc"
        await pilot.press("ctrl+t")
        assert focus_pane(app) == "board"
        await pilot.press("ctrl+t")
        assert focus_pane(app) == "console"
        # hidden target pane -> switch to split
        await pilot.press("f3")
        await settle(pilot)
        await pilot.press("ctrl+t")
        await settle(pilot)
        assert app.mode == "split" and focus_pane(app) == "console" and shown(app) == (True, True)


async def test_f7_f8_resize():
    app = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        console = app.query_one(Console)
        await pilot.press("f8")
        await settle(pilot)
        assert console.region.height == 11 and app.console_height == 11
        await pilot.press("f7", "f7")
        await settle(pilot)
        assert console.region.height == 7
        for _ in range(10):
            await pilot.press("f7")
        await settle(pilot)
        assert console.region.height == 3
        for _ in range(30):
            await pilot.press("f8")
        await settle(pilot)
        assert app.console_height == 34 and console.region.height == 34  # height - 6


async def test_small_terminal_compact():
    app = make()
    async with app.run_test(size=(100, 20)) as pilot:
        await settle(pilot)
        board = app.query_one(Board)
        assert board.view.compact
        await pilot.press("v")  # board focused at start; manual override until threshold crossed again
        assert not board.view.compact
        await pilot.resize_terminal(100, 40)
        await settle(pilot)
        assert not board.view.compact
        await pilot.resize_terminal(100, 20)
        await settle(pilot)
        assert board.view.compact


async def test_tiny_terminal_single_pane():
    app = make()
    async with app.run_test(size=(79, 23)) as pilot:
        await settle(pilot)
        board_on, console_on = shown(app)
        assert board_on != console_on
        await pilot.press("f2")
        await settle(pilot)
        assert shown(app) == (False, True) and focus_pane(app) == "console"
        await pilot.press("f3")
        await settle(pilot)
        assert shown(app) == (True, False) and focus_pane(app) == "board"
        await pilot.press("ctrl+t")
        await settle(pilot)
        assert shown(app) == (False, True) and focus_pane(app) == "console"


async def test_ctrl_t_in_tiny_terminal_keeps_mode():
    save_config(CFG)
    app = make()
    async with app.run_test(size=(79, 23)) as pilot:
        await settle(pilot)
        assert shown(app) == (True, False)
        await pilot.press("ctrl+t")
        await settle(pilot)
        assert shown(app) == (False, True) and focus_pane(app) == "console" and app.mode == "split"
        await pilot.press("ctrl+t")
        await settle(pilot)
        assert shown(app) == (True, False) and focus_pane(app) == "board" and app.mode == "split"
        await pilot.press("ctrl+t")
        await settle(pilot)
        await pilot.resize_terminal(120, 40)  # the transient pane choice ends with tiny
        await settle(pilot)
        assert shown(app) == (True, True)
    assert load_config().ui.mode == "split"  # nothing persisted by ctrl+t


async def test_too_small_notice():
    app = make()
    async with app.run_test(size=(59, 14)) as pilot:
        await settle(pilot)
        assert shown(app) == (False, True)
        assert app.query_one("#notice").display
        assert "too small" in str(app.query_one("#notice", Static).render())
        app.query_one("#console-input", Input).value = "help"
        await pilot.press("enter")
        await wait_for(pilot, lambda: "Usage: jbench" in log_text(app))


async def test_resize_roundtrip_preserves_state():
    app = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await pilot.press("colon", *"keep")
        app.query_one(Console).log_line("hello")
        board = app.query_one(Board)
        board.selection = board.selection  # selection object retained below
        sel = board.selection
        await pilot.resize_terminal(59, 14)
        await settle(pilot)
        assert shown(app) == (False, True)
        await pilot.resize_terminal(120, 40)
        await settle(pilot)
        assert shown(app) == (True, True) and app.mode == "split"
        assert focus_pane(app) == "console"
        assert app.query_one("#console-input", Input).value == "keep"
        assert board.selection == sel and "hello" in log_text(app)


async def test_console_only_summary_line():
    app = make(UiSettings(mode="console"))
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        assert shown(app) == (False, True)
        summary = app.query_one("#summary", Static)
        assert summary.display and str(summary.render()) == "board hidden: 4 issues · loading"
        await pilot.press("f4")
        await settle(pilot)
        assert not summary.display


async def test_filter_header_and_clear():
    app = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await pilot.press("escape", "slash")
        assert app.focused.id == "filter"
        await pilot.press(*"card 2")
        board = app.query_one(Board)
        await wait_for(pilot, lambda: board.view.filter_text == "card 2")
        assert "[Filter: card 2]" in header(app)
        assert [i.key for i in board.store.issues()] and board.selected_issue().key == "DEMO-2"
        await pilot.press("escape")
        await wait_for(pilot, lambda: board.view.filter_text == "")
        assert "Filter" not in header(app) and focus_pane(app) == "board"
        assert app.query_one("#filter", Input).value == ""


async def test_layout_saved_on_quit(monkeypatch):
    save_config(CFG)
    saved = []
    monkeypatch.setattr("jbench.config._write", saved.append)
    app = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await pilot.press("f8", "f3")  # height 11, board mode
        await pilot.press("v")
    assert len(saved) == 1
    assert saved[0].ui == UiSettings(mode="board", console_height=11, compact=True)
    assert app.ctx.config_or_none().ui == saved[0].ui


async def test_quit_keeps_external_config_edits():
    save_config(CFG)
    app = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        save_config(CFG.model_copy(update={"theme": {"failed": "red"},
                                           "ui": UiSettings(console_height=12)}))
        await pilot.press("f3")
    disk = load_config()
    assert disk.theme == {"failed": "red"}  # edited while the workspace ran: kept
    assert disk.ui == UiSettings(mode="board", console_height=12)  # only `mode` changed here


async def test_quit_does_not_save_over_another_account():
    other = CFG.model_copy(update={"account_id": OTHER})
    save_config(other)
    app = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await pilot.press("f3")
    assert load_config() == other


async def test_unchanged_layout_not_saved_and_failed_save_does_not_block(monkeypatch):
    save_config(CFG)
    saved = []
    monkeypatch.setattr("jbench.config.save_config", saved.append)
    app = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
    assert saved == []

    def boom(cfg):
        raise OSError("read-only")

    monkeypatch.setattr("jbench.config.save_config", boom)
    app = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.press("f8")
    await asyncio.sleep(0)  # reached here: quitting was not blocked


def test_focus_event_during_shutdown_does_not_crash():
    # Windows CI: a DescendantFocus arrived after the screens were popped at teardown.
    app = JbenchApp(AppContext.for_tests(FakeJira([], []), config=CFG), BoardStore(),
                    syncer_factory=lambda c, s: None)
    assert not app._screen_stack
    assert app._pane() is None
    app.on_descendant_focus(None)  # must not raise ScreenStackError
