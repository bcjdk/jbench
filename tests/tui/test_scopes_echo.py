"""Slice 2 / Task 9: console scopes, command echo, store updates from reads, review rulings."""
import asyncio

from textual.screen import ModalScreen

from jbench.config import UiSettings
from jbench.context import AppContext
from jbench.jira.fake import FakeJira
from jbench.store import BoardStore
from jbench.tui.app import JbenchApp
from jbench.tui.console import Console
from tests.cli.test_read_commands import CFG
from tests.helpers import DEMO, ME, fake_browser, mk
from tests.tui.test_app_layout import focus_pane, log_text, settle, shown
from tests.tui.test_board_render import wait_for


def make(cfg=CFG, issues=(), syncer=None):
    store = BoardStore()
    ctx = AppContext.for_tests(FakeJira(list(issues) or [mk(1, assignee=ME)], [DEMO]), config=cfg)
    return JbenchApp(ctx, store, syncer_factory=lambda c, s: syncer), ctx, store


async def submit(pilot, app, line):
    inp = app.query_one("#console-input")
    inp.focus()
    inp.value = line
    await pilot.press("enter")


async def test_init_rejected_in_console(monkeypatch):
    app, ctx, _ = make()
    called = []

    async def reset():
        called.append(1)
    monkeypatch.setattr(ctx, "reset", reset)
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await submit(pilot, app, "init --yes --site https://example.atlassian.net")
        await wait_for(pilot, lambda: "only works outside the workspace" in log_text(app))
        assert "run `jbench init` in a shell" in log_text(app)
        assert called == [] and ctx.config_or_none() is CFG


async def test_mode_and_quit_commands_in_console():
    app, _, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await submit(pilot, app, "mode board")
        await wait_for(pilot, lambda: app.mode == "board")
        assert shown(app) == (True, False)
        await app.run_action("set_mode('split')")
        await app.run_action("focus_console")
        app.query_one("#console-input").focus()
        await submit(pilot, app, "mode console")
        await wait_for(pilot, lambda: app.mode == "console")
        await submit(pilot, app, "quit")
        await wait_for(pilot, lambda: not app.is_running)


async def test_refresh_command_calls_syncer():
    calls = []

    class S:
        def status(self):
            return "ok"

        async def run_forever(self):
            await asyncio.sleep(3600)

        async def refresh_now(self):
            calls.append(1)

        def stop(self):
            pass
    app, _, _ = make(syncer=S())
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await submit(pilot, app, "refresh")
        await wait_for(pilot, lambda: calls)


async def test_command_echo_from_board(monkeypatch):
    fake_browser(monkeypatch)
    app, _, store = make()
    store.apply_issue(store.token(), mk(1, assignee=ME))
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await app.run_action("focus_board")
        await pilot.press("o")
        await wait_for(pilot, lambda: "› open DEMO-1   (from board)" in log_text(app))
        await wait_for(pilot, lambda: "browser" in log_text(app).lower() or "http" in log_text(app))
        await pilot.press("R")
        await pilot.press("v")
        await pilot.press("enter")
        await wait_for(pilot, lambda: "› show DEMO-1   (from board)" in log_text(app))
        assert "› refresh   (from board)" in log_text(app)
        line = next(s for s in app.query_one("#console-output").lines
                    if "refresh   (from board)" in s.text)
        assert any("dim" in str(seg.style) for seg in line._segments)


async def test_echo_disabled_by_config(monkeypatch):
    fake_browser(monkeypatch)
    app, *_ = make(cfg=CFG.model_copy(update={"echo_commands": False}))
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await app.run_action("focus_board")
        await pilot.press("o")
        await pilot.press("R")
        await settle(pilot)
        assert "from board" not in log_text(app)


async def test_console_show_never_inserts_onto_board():
    app, _, store = make(issues=[mk(1, summary="Fresh", assignee=ME)])
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        assert store.issues() == []
        await submit(pilot, app, "show DEMO-1")
        await wait_for(pilot, lambda: "Fresh" in log_text(app))
        await wait_for(pilot, lambda: not app.query_one(Console).busy)
        assert store.issues() == []  # not assigned work: `show` only reads it
        assert app.query_one(Console).on_issue is not None
        assert Console(app.executor).on_issue is None


async def test_console_show_updates_board_issue():
    fresh = mk(1, summary="Fresh", assignee=ME)
    app, _, store = make(issues=[fresh.model_copy(update={"updated": fresh.updated.replace(year=2027)})])
    store.apply_issue(store.token(), mk(1, summary="Old", assignee=ME))
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await submit(pilot, app, "show DEMO-1")
        await wait_for(pilot, lambda: [i.summary for i in store.issues()] == ["Fresh"])


async def test_ctrl_t_noop_when_too_small():
    app, *_ = make(cfg=CFG.model_copy(update={"ui": UiSettings(mode="split")}))
    async with app.run_test(size=(50, 12)) as pilot:
        await settle(pilot)
        before = app.mode
        await pilot.press("ctrl+t")
        await settle(pilot)
        assert app.mode == before


async def test_mode_keys_noop_while_modal_open():
    class M(ModalScreen):
        pass
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await app.push_screen(M())
        await settle(pilot)
        for k in ("f2", "f3", "f4", "ctrl+t"):
            await pilot.press(k)
        await settle(pilot)
        assert app.mode == "split" and len(app.screen_stack) == 2


async def test_escape_in_console_while_running_focuses_board():
    gate = asyncio.Event()

    class Slow(FakeJira):
        async def get_issue(self, key, *a, **k):
            await gate.wait()
            return await super().get_issue(key, *a, **k)
    store = BoardStore()
    ctx = AppContext.for_tests(Slow([mk(1, assignee=ME)], [DEMO]), config=CFG)
    app = JbenchApp(ctx, store, syncer_factory=lambda c, s: None)
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await app.run_action("focus_console")
        await submit(pilot, app, "show DEMO-1")
        await wait_for(pilot, lambda: app.query_one(Console).busy)
        await pilot.press("escape")
        await settle(pilot)
        assert focus_pane(app) == "board" and app.query_one(Console).busy
        gate.set()
        await wait_for(pilot, lambda: not app.query_one(Console).busy)


async def test_open_echo_skipped_while_console_busy(monkeypatch):
    urls = fake_browser(monkeypatch)
    gate = asyncio.Event()

    class Slow(FakeJira):
        async def get_issue(self, key, *a, **k):
            await gate.wait()
            return await super().get_issue(key, *a, **k)
    store = BoardStore()
    store.apply_issue(store.token(), mk(1, assignee=ME))
    ctx = AppContext.for_tests(Slow([mk(1, assignee=ME)], [DEMO]), config=CFG)
    app = JbenchApp(ctx, store, syncer_factory=lambda c, s: None)
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await submit(pilot, app, "show DEMO-1")
        await wait_for(pilot, lambda: app.query_one(Console).busy)
        await app.run_action("focus_board")
        await pilot.press("o")
        await wait_for(pilot, lambda: "busy: a command is running" in log_text(app))
        assert "› open DEMO-1" not in log_text(app)
        gate.set()
        await wait_for(pilot, lambda: not app.query_one(Console).busy)
        assert urls == []


async def test_failed_show_does_not_call_on_issue():
    app, _, store = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        calls = []
        app.query_one(Console).on_issue = lambda *a: calls.append(a)
        await submit(pilot, app, "show DEMO-9")
        await wait_for(pilot, lambda: "error: issue DEMO-9 not found" in log_text(app))
        assert calls == [] and store.issues() == []


def toasts(app) -> list[tuple[str, str]]:
    return [(n.message, n.severity) for n in app._notifications]


async def test_failed_board_open_toasts_in_board_mode_and_keeps_input_empty(monkeypatch):
    fake_browser(monkeypatch)
    app, _, store = make(cfg=CFG.model_copy(update={"ui": UiSettings(mode="board")}))
    store.apply_issue(store.token(), mk(5, assignee=ME))  # on the board, unknown to Jira
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        assert shown(app) == (True, False)
        await app.run_action("focus_board")
        await pilot.press("o")
        await wait_for(pilot, lambda: ("error: issue DEMO-5 not found", "error") in toasts(app))
        await wait_for(pilot, lambda: not app.query_one(Console).busy)
        assert app.query_one("#console-input").value == ""


async def test_failed_board_open_in_split_mode_logs_without_toast(monkeypatch):
    fake_browser(monkeypatch)
    app, _, store = make()
    store.apply_issue(store.token(), mk(5, assignee=ME))
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await app.run_action("focus_board")
        await pilot.press("o")
        await wait_for(pilot, lambda: "error: issue DEMO-5 not found" in log_text(app))
        await wait_for(pilot, lambda: not app.query_one(Console).busy)
        assert app.query_one("#console-input").value == "" and toasts(app) == []


async def test_failed_typed_command_still_restores_line():
    app, *_ = make(cfg=CFG.model_copy(update={"ui": UiSettings(mode="console")}))
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await submit(pilot, app, "show DEMO-9")
        await wait_for(pilot, lambda: "error: issue DEMO-9 not found" in log_text(app))
        assert app.query_one("#console-input").value == "show DEMO-9" and toasts(app) == []


async def test_failed_open_from_preview_toasts_over_the_modal(monkeypatch):
    fake_browser(monkeypatch)
    app, _, store = make()
    store.apply_issue(store.token(), mk(5, assignee=ME))
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await app.run_action("focus_board")
        await pilot.press("enter")  # preview
        await wait_for(pilot, lambda: len(app.screen_stack) == 2)
        await pilot.press("o")
        await wait_for(pilot, lambda: ("error: issue DEMO-5 not found", "error") in toasts(app))
        assert app.query_one("#console-input").value == ""


async def test_question_mark_in_console_shows_help():
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await submit(pilot, app, "?")
        await wait_for(pilot, lambda: "Commands:" in log_text(app))
        assert "No such command" not in log_text(app)


async def test_logout_rejected_in_console():
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await submit(pilot, app, "logout")
        await wait_for(pilot, lambda: "only works outside the workspace" in log_text(app))


async def test_console_output_can_be_selected_and_copied():
    app, *_ = make()
    copied = []
    app.copy_to_clipboard = copied.append
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await submit(pilot, app, "show DEMO-1")
        await wait_for(pilot, lambda: "DEMO-1" in log_text(app))
        out = app.query_one("#console-output")
        row = next(i for i, s in enumerate(out.lines) if s.text.startswith("> show"))
        y = row - out.scroll_offset.y
        await pilot.mouse_down(out, offset=(0, y))
        await pilot.hover(out, offset=(10, y))
        await pilot.mouse_up(out, offset=(10, y))
        await pilot.pause()
        assert app.screen.get_selected_text() == "> show DEMO"
        await pilot.press("ctrl+c")
        await pilot.pause()
        assert copied == ["> show DEMO"]
        assert not app.query_one(Console).busy  # ctrl+c copied; nothing to cancel


async def test_ctrl_c_cancels_running_command_even_with_text_selected():
    from tests.tui.test_poc import make_app as slow_app
    from tests.tui.test_poc import running
    app, _ = slow_app(delay=30)
    copied = []
    app.copy_to_clipboard = copied.append
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await submit(pilot, app, "help")
        await wait_for(pilot, lambda: "Commands" in log_text(app))
        await submit(pilot, app, "show DEMO-1")
        await wait_for(pilot, lambda: running(app))
        out = app.query_one("#console-output")
        await pilot.mouse_down(out, offset=(0, 0))
        await pilot.hover(out, offset=(10, 0))
        await pilot.mouse_up(out, offset=(10, 0))
        await pilot.pause()
        await pilot.press("ctrl+c")
        await wait_for(pilot, lambda: not running(app))
        assert copied == []
        await pilot.press("ctrl+c")  # idle now: the same key copies the selection
        await pilot.pause()
        assert len(copied) == 1
