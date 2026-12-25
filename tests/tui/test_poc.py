"""Slice 0 PoC: shared Click-parse -> async Executor -> Ui port inside Textual."""
import asyncio

import click
import pytest
from textual.widgets import Input, RichLog

from jbench.cli.commands import Parsed, cli
from jbench.context import AppContext
from jbench.jira.fake import FakeJira
from jbench.requests import CommandRequest, ShowRequest
from jbench.results import IssueDetail, Message
from jbench.store import BoardStore
from jbench.tui.app import JbenchApp
from jbench.tui.board import Board
from jbench.tui.console import Console, Execution
from tests.helpers import DEMO, ME, mk

SIZE = (100, 24)
BUSY = "busy: a command is running (ctrl+c to cancel)"


def make_app(**fake_kw) -> tuple[JbenchApp, FakeJira]:
    issues = fake_kw.pop("issues", None) or [mk(n, assignee=ME) for n in (1, 2, 3)]
    fake = FakeJira(issues, [DEMO], **fake_kw)
    store = BoardStore()
    for i in issues:
        store.apply_issue(store.token(), i)
    return JbenchApp(AppContext.for_tests(fake), store), fake


def log_text(app) -> str:
    return "\n".join(s.text for s in app.query_one("#console-output", RichLog).lines)


async def wait_for(pilot, cond, timeout: float = 10.0) -> None:
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not cond():
        assert loop.time() < end, "condition not met within 10 s"
        await pilot.pause(0.05)


def running(app) -> bool:
    return any(w.group == "command" and not w.is_finished for w in app.workers)


async def submit(pilot, line: str) -> None:
    inp = pilot.app.query_one("#console-input")
    inp.focus()
    inp.value = line
    await pilot.press("enter")


async def board_loaded(pilot) -> Board:
    board = pilot.app.query_one(Board)
    await wait_for(pilot, lambda: board.selected_issue() is not None)
    return board


class PocPrompt(CommandRequest):
    needs = "none"


async def _poc_handler(req, ctx, ui):
    return Message(text=f"picked {await ui.choose('Pick one', ['a', 'b', 'c'])}")


@pytest.fixture
def poc_prompt():
    @click.command("poc-prompt")
    def cmd():
        return Parsed(request=PocPrompt())

    cli.add_command(cmd)
    yield lambda app: app.executor.register(PocPrompt, _poc_handler)
    cli.commands.pop("poc-prompt")
    # The executor registry is per app instance; nothing global to restore.


async def test_console_help():
    app, _ = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "help")
        await wait_for(pilot, lambda: "Show one issue." in log_text(app))
        assert "Usage: jbench" in log_text(app)


async def test_console_usage_error_keeps_running():
    app, _ = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "show")
        await wait_for(pilot, lambda: "error: Missing argument 'KEY'." in log_text(app))
        await submit(pilot, "nope")
        await wait_for(pilot, lambda: "error: No such command 'nope'." in log_text(app))
        await submit(pilot, "help")
        await wait_for(pilot, lambda: "Show one issue." in log_text(app))
        assert app.is_running


async def test_console_unbalanced_quote_is_usage_error():
    app, _ = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, 'show "DEMO-1')
        await wait_for(pilot, lambda: "error: unbalanced quotes" in log_text(app))
        assert app.is_running
        assert input_value(app) == 'show "DEMO-1'


async def test_console_async_command():
    app, fake = make_app(delay=0.2)
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "show DEMO-1")
        await wait_for(pilot, lambda: "DEMO-1  s" in log_text(app))
        assert ("get_issue", "DEMO-1") in fake.calls
        assert not running(app)


async def test_overlay_prompt(poc_prompt):
    app, _ = make_app()
    poc_prompt(app)
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "poc-prompt")
        await wait_for(pilot, lambda: len(app.screen_stack) == 2)
        await pilot.press("down", "enter")
        await wait_for(pilot, lambda: "picked 1" in log_text(app))
        assert len(app.screen_stack) == 1


async def test_overlay_escape_cancels(poc_prompt):
    app, _ = make_app()
    poc_prompt(app)
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "poc-prompt")
        await wait_for(pilot, lambda: len(app.screen_stack) == 2)
        await pilot.press("escape")
        await wait_for(pilot, lambda: "cancelled" in log_text(app))
        await wait_for(pilot, lambda: not running(app))
        assert len(app.screen_stack) == 1
        assert "picked" not in log_text(app)
        assert input_value(app) == "poc-prompt"


async def test_cancel_while_prompt_open(poc_prompt):
    app, _ = make_app()
    poc_prompt(app)
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "poc-prompt")
        await wait_for(pilot, lambda: len(app.screen_stack) == 2)
        await pilot.press("ctrl+c")
        await wait_for(pilot, lambda: len(app.screen_stack) == 1)
        await wait_for(pilot, lambda: not running(app))
        assert "cancelled" in log_text(app)
        assert "picked" not in log_text(app)
        assert app.is_running
        assert input_value(app) == "poc-prompt"


async def test_cancel_before_worker_starts_then_next_command_runs():
    # Textual 8.2.8: a worker cancelled before its first step stays RUNNING forever.
    app, _ = make_app()
    async with app.run_test(size=SIZE) as pilot:
        console = app.query_one(Console)
        inp = app.query_one("#console-input", Input)
        inp.value = "show DEMO-1"
        console.on_input_submitted(Input.Submitted(inp, inp.value))
        console.cancel()  # same tick: the worker task has not taken a step yet
        assert not console.busy
        assert "cancelled" in log_text(app)
        await submit(pilot, "show DEMO-2")
        await wait_for(pilot, lambda: "DEMO-2  s" in log_text(app))
        assert BUSY not in log_text(app)


async def test_typed_text_survives_cancel():
    app, _ = make_app(delay=30)
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "show DEMO-1")
        await wait_for(pilot, lambda: running(app))
        await pilot.press(*"note")
        assert input_value(app) == "note"
        await pilot.press("ctrl+c")
        await wait_for(pilot, lambda: "cancelled" in log_text(app) and not running(app))
        assert input_value(app) == "note"


async def test_cancel_running_command():
    app, _ = make_app(delay=30)
    async with app.run_test(size=SIZE) as pilot:
        loop = asyncio.get_running_loop()
        start = loop.time()
        await submit(pilot, "show DEMO-1")
        await wait_for(pilot, lambda: running(app))
        await pilot.press("ctrl+c")
        await wait_for(pilot, lambda: "cancelled" in log_text(app) and not running(app))
        assert loop.time() - start < 30
        assert "DEMO-1  s" not in log_text(app)
        assert app.is_running
        assert input_value(app) == "show DEMO-1"


def input_value(app) -> str:
    return app.query_one("#console-input").value


async def test_usage_error_keeps_input():
    app, _ = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "show")
        await wait_for(pilot, lambda: "error: Missing argument 'KEY'." in log_text(app))
        await wait_for(pilot, lambda: not running(app))
        assert input_value(app) == "show"


async def test_command_error_restores_input():
    app, _ = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "show NOPE-1")
        await wait_for(pilot, lambda: "error: issue NOPE-1 not found" in log_text(app))
        await wait_for(pilot, lambda: not running(app))
        assert input_value(app) == "show NOPE-1"


async def test_success_clears_input():
    app, _ = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "show DEMO-1")
        await wait_for(pilot, lambda: "DEMO-1  s" in log_text(app))
        await wait_for(pilot, lambda: not running(app))
        assert input_value(app) == ""


async def test_second_command_rejected_while_busy():
    app, _ = make_app(delay=30)
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "show DEMO-1")
        await wait_for(pilot, lambda: running(app))
        await submit(pilot, "show DEMO-2")
        await wait_for(pilot, lambda: BUSY in log_text(app))
        assert app.query_one("#console-input").value == "show DEMO-2"
        assert running(app)


async def _assert_board_navigable_while_running(pilot, app) -> None:
    board = await board_loaded(pilot)
    await submit(pilot, "show DEMO-1")
    await wait_for(pilot, lambda: running(app))
    board.focus()
    before = board.selected_issue().id
    await pilot.press("down")
    await wait_for(pilot, lambda: board.selected_issue().id != before)
    assert running(app), "highlight must change while the command is still running"
    await wait_for(pilot, lambda: "DEMO-1  s" in log_text(app))


async def test_navigation_during_command():
    app, _ = make_app(delay=5)
    async with app.run_test(size=SIZE) as pilot:
        await _assert_board_navigable_while_running(pilot, app)


async def test_navigation_during_blocking_adapter():
    app, fake = make_app(blocking_delay=5)

    async def show_via_thread(req, ctx, ui):
        # Blocking I/O inside async code goes through asyncio.to_thread (plan rule).
        issue = await asyncio.to_thread(asyncio.run, fake.get_issue(req.key))
        return IssueDetail(issue=issue)

    app.executor.register(ShowRequest, show_via_thread)
    async with app.run_test(size=SIZE) as pilot:
        await _assert_board_navigable_while_running(pilot, app)


async def test_console_renders_markup_literally():
    summary = "[bold]x[/bold] [@click=app.quit]y[/]"
    app, _ = make_app(issues=[mk(1, summary=summary, assignee=ME)])
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "show DEMO-1")
        expected = f"DEMO-1  {summary}"
        await wait_for(pilot, lambda: expected in log_text(app))
        out = app.query_one("#console-output", RichLog)
        row = next(i for i, s in enumerate(out.lines) if s.text == expected)
        col = expected.index("]y[") + 1
        region, content = out.region, out.content_region
        offset = (content.x - region.x + col, content.y - region.y + row - int(out.scroll_y))
        await pilot.click(out, offset=offset)
        await pilot.pause()
        assert app.is_running and app.return_code is None


async def test_console_unexpected_error_sanitized():
    app, _ = make_app()

    async def boom(req, ctx, ui):
        raise RuntimeError("bad\x1b[31m")

    app.executor.register(ShowRequest, boom)
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "show DEMO-1")
        await wait_for(pilot, lambda: "error: bad[31m" in log_text(app))
        assert "\x1b" not in log_text(app)


async def test_console_list_json_has_urls():
    from tests.cli.test_read_commands import CFG
    app = JbenchApp(AppContext.for_tests(FakeJira([mk(1, assignee=ME)], [DEMO]), config=CFG))
    async with app.run_test(size=(400, 24)) as pilot:
        await submit(pilot, "list --json")
        await wait_for(pilot, lambda: '"key": "DEMO-1"' in log_text(app))
        assert '"https://example.atlassian.net/browse/DEMO-1"' in log_text(app)


async def test_failure_restores_its_own_line_not_shared_state():
    app, _ = make_app()
    async with app.run_test(size=SIZE):
        console = app.query_one(Console)
        console._line = "something else"  # e.g. a later submission overwrote the shared field
        await console._run(Execution(1, "show NOPE-1", True))
        assert input_value(app) == "show NOPE-1"


async def test_cancel_before_start_logs_once():
    app, _ = make_app()
    async with app.run_test(size=SIZE) as pilot:
        console = app.query_one(Console)
        inp = app.query_one("#console-input", Input)
        inp.value = "show DEMO-1"
        console.on_input_submitted(Input.Submitted(inp, inp.value))
        console.cancel()  # same tick: the worker never starts
        await pilot.pause(0.2)
        assert log_text(app).count("cancelled") == 1
        assert input_value(app) == "show DEMO-1"


async def test_cancel_running_logs_once_after_unwind():
    app, _ = make_app()

    in_sleep = asyncio.Event()

    async def slow(req, ctx, ui):
        try:
            in_sleep.set()
            await asyncio.sleep(30)
        finally:
            app.query_one(Console).log_line("unwound")

    app.executor.register(ShowRequest, slow)
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "show DEMO-1")
        await asyncio.wait_for(in_sleep.wait(), 10)  # the handler is inside its sleep
        await pilot.press("ctrl+c")
        await wait_for(pilot, lambda: "cancelled" in log_text(app) and not running(app))
        await pilot.pause(0.1)
        text = log_text(app)
        assert text.count("cancelled") == 1
        assert text.index("unwound") < text.index("cancelled")
        assert input_value(app) == "show DEMO-1"


async def test_cancel_closes_non_top_prompt(poc_prompt):
    from textual.screen import Screen

    app, _ = make_app()
    poc_prompt(app)
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "poc-prompt")
        await wait_for(pilot, lambda: len(app.screen_stack) == 2)
        prompt = app.screen
        await app.push_screen(Screen())
        app.action_cancel_command()
        await wait_for(pilot, lambda: prompt not in app.screen_stack)
        await wait_for(pilot, lambda: not running(app))
        assert app.is_running
        assert log_text(app).count("cancelled") == 1


async def test_ctrl_c_in_idle_console_does_nothing():
    app, _ = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await board_loaded(pilot)
        app.query_one("#console-input", Input).focus()
        await pilot.press(*"draft")
        await pilot.press("shift+home", "ctrl+c")  # idle: falls through to Input's copy
        await pilot.pause(0.1)
        assert app.clipboard == "draft"
        assert input_value(app) == "draft"
        assert app.is_running
        assert "cancelled" not in log_text(app)


async def test_ctrl_c_cancels_from_board_focus():
    app, _ = make_app()

    async def slow(req, ctx, ui):
        await asyncio.sleep(30)

    app.executor.register(ShowRequest, slow)  # board loads fast; only the command hangs
    async with app.run_test(size=SIZE) as pilot:
        board = await board_loaded(pilot)
        await submit(pilot, "show DEMO-1")
        await wait_for(pilot, lambda: running(app))
        board.focus()
        await pilot.pause()
        await pilot.press("ctrl+c")
        await wait_for(pilot, lambda: "cancelled" in log_text(app) and not running(app))
        assert app.is_running
        assert input_value(app) == "show DEMO-1"


async def test_exit_while_running_cancels_cleanly():
    from textual.worker import WorkerState

    app, _ = make_app(delay=30)
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "show DEMO-1")
        await wait_for(pilot, lambda: running(app))
        worker = app.query_one(Console)._worker
    await asyncio.sleep(0.2)
    assert worker.state == WorkerState.CANCELLED, worker.error  # not ERROR from logging


async def test_late_unwind_never_restores_old_line():
    app, _ = make_app()
    started, release = asyncio.Event(), asyncio.Event()

    async def handler(req, ctx, ui):
        if req.key != "DEMO-1":
            return Message(text="second ok")
        try:
            started.set()
            await asyncio.sleep(30)
        finally:
            await release.wait()  # unwind is slow: a new command is submitted meanwhile

    app.executor.register(ShowRequest, handler)
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "show DEMO-1")
        await asyncio.wait_for(started.wait(), 10)
        old = app.query_one(Console)._worker
        await pilot.press("ctrl+c")
        await wait_for(pilot, lambda: not app.query_one(Console).busy)
        await submit(pilot, "show DEMO-2")
        await wait_for(pilot, lambda: "second ok" in log_text(app))
        release.set()
        await wait_for(pilot, lambda: old.is_finished)
        assert input_value(app) == ""


async def test_tui_ui_close_never_raises(poc_prompt):
    from jbench.tui.tui_ui import TuiUi

    app, _ = make_app()
    async with app.run_test(size=SIZE):
        class Boom:
            def __eq__(self, o):
                raise RuntimeError("x")
        screen = Boom()
        app.__dict__.pop("x", None)
        await TuiUi(app)._close(screen)  # must swallow, not raise


async def test_check_action_without_console_is_false():
    app, _ = make_app()
    async with app.run_test(size=SIZE):
        await app.query_one(Console).remove()
        assert app.check_action("cancel_command", ()) is False
