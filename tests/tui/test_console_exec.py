"""Slice 4c / Task 2: every console run is its own Execution; completions carry it."""
import asyncio

from jbench.actionlog import new_op_id
from jbench.errors import Cancelled
from jbench.outcome import ExecReport
from jbench.requests import AddRequest
from jbench.results import Message
from jbench.tui.console import Console, Execution
from tests.tui.test_app_layout import settle
from tests.tui.test_board_render import wait_for
from tests.tui.test_capture import creates, make


def watch(console: Console) -> list:
    done: list = []
    console.on_write_done = lambda ex, result, error: done.append((ex, result, error))
    return done


async def test_identical_lines_are_distinct_executions():
    app, _ctx, _fake, _store = make()
    started, release, never = asyncio.Event(), asyncio.Event(), asyncio.Event()
    calls: list[int] = []

    async def handler(req, ctx, ui):
        calls.append(len(calls))
        if len(calls) > 1:
            return Message(text="second ok")
        try:
            started.set()
            await never.wait()  # until cancelled
        finally:
            await release.wait()  # the unwind is slow: the identical line starts meanwhile

    app.executor.register(AddRequest, handler)
    line = "add -p DEMO -- X"
    try:
        async with app.run_test(size=(120, 40)) as pilot:
            await settle(pilot)
            console = app.query_one(Console)
            done = watch(console)
            first = console.start(line)
            assert isinstance(first, Execution)
            await asyncio.wait_for(started.wait(), 5)
            console.cancel()
            assert not console.busy
            second = console.start(line)
            assert isinstance(second, Execution) and second is not first
            await wait_for(pilot, lambda: len(done) == 1)
            assert done[0][0] is second and done[0][2] is None
            release.set()
            await wait_for(pilot, lambda: len(done) == 2)
            await settle(pilot)
            assert [d[0] for d in done] == [second, first]
            assert isinstance(done[1][2], Cancelled)
            assert first.id != second.id and first.line == second.line == line
            assert first.settled and second.settled
            assert first.report is not second.report
    finally:
        release.set()


async def test_cancel_before_start_settles_that_execution():
    app, _ctx, _fake, _store = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        console = app.query_one(Console)
        done = watch(console)
        ex = console.start("add -p DEMO -- X")
        worker = console._worker
        console.cancel()  # same tick: the worker never starts
        await asyncio.wait_for(asyncio.wait({worker._task}), 5)  # its task has ended
        await settle(pilot)
        assert len(done) == 1
        got, result, error = done[0]
        assert got is ex and result is None and isinstance(error, Cancelled)
        assert ex.settled and ex.report == ExecReport()


async def test_a_second_completion_is_ignored():
    app, _ctx, _fake, _store = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        console = app.query_one(Console)
        done = watch(console)
        ex = Execution(99, "add -p DEMO -- X", False)
        console._write_done(ex, None, None)
        console._write_done(ex, None, Cancelled())
        assert len(done) == 1 and done[0][2] is None and ex.settled


async def test_help_run_settles_once():
    app, _ctx, _fake, _store = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        console = app.query_one(Console)
        done = watch(console)
        ex = console.start("add --help", typed=True)
        await wait_for(pilot, lambda: ex.settled)
        await settle(pilot)
        assert len(done) == 1 and done[0][0] is ex and done[0][2] is None


async def test_report_reaches_the_service():
    app, _ctx, fake, _store = make()
    fake.create_outcome = "lost_after_create"
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        console = app.query_one(Console)
        done = watch(console)
        ex = console.start("add -p DEMO -- Maybe", exact_project=True)
        await wait_for(pilot, lambda: len(done) == 1)
        assert done[0][0] is ex and done[0][2] is not None
        assert ex.report.create is not None and ex.report.create.kind == "uncertain"
        assert len(creates(fake)) == 1


async def test_typed_reconcile_reports(monkeypatch):
    monkeypatch.setattr("jbench.services.reconcile.DELAYS", (0,))
    app, ctx, fake, _store = make()
    op = new_op_id()
    ctx.actionlog().append(op, "create", "sent", project="OPS", type="Task", parent=None,
                           assignee="me", summary="Patch hosts")
    from tests.helpers import ME
    hit = next(i for i in fake.issues if i.key == "OPS-9")
    fake.issues[fake.issues.index(hit)] = hit.model_copy(update={"creator_account_id": ME,
                                                                 "created": fake.now})
    fake.properties[("OPS-9", "jbench.op")] = {"op": op}
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        console = app.query_one(Console)
        done = watch(console)
        ex = console.start(f"reconcile {op}", typed=True)
        await wait_for(pilot, lambda: len(done) == 1)
        assert done[0][0] is ex and ex.typed
        assert ex.report.reconcile is not None and ex.report.reconcile.op == op
        assert ex.report.reconcile.kind == "found"


async def test_busy_start_returns_none():
    app, _ctx, _fake, _store = make()
    started, release = asyncio.Event(), asyncio.Event()

    async def handler(req, ctx, ui):
        started.set()
        await release.wait()
        return Message(text="ok")

    app.executor.register(AddRequest, handler)
    try:
        async with app.run_test(size=(120, 40)) as pilot:
            await settle(pilot)
            console = app.query_one(Console)
            done = watch(console)
            ex = console.start("add -p DEMO -- X")
            await asyncio.wait_for(started.wait(), 5)
            assert console.start("add -p DEMO -- Y") is None
            release.set()
            await wait_for(pilot, lambda: len(done) == 1)
            assert done[0][0] is ex
    finally:
        release.set()
