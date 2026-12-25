"""Slice 4c / Task 3: a submitted draft leaves the card; an outcome never changes a newer draft."""
import asyncio
import itertools

import pytest

from jbench.actionlog import new_op_id
from jbench.errors import Cancelled, ExitCode, JbenchError
from jbench.outcome import CreateReport, ExecReport
from jbench.results import WriteResult
from jbench.tui.board import Board
from jbench.tui.board_model import reselect
from jbench.tui.console import Console, Execution
from jbench.tui.tui_ui import PromptScreen
from tests.tui.test_app_layout import settle
from tests.tui.test_board_render import wait_for, wait_for_screen
from tests.tui.test_capture_fields import (
    add_field,
    board,
    choose,
    creates,
    editor,
    make,
    open_card,
    set_region,
)

BUSY_NOTE = "console busy — try again when the current command finishes"
CARDS = {"lane": ("DEMO-1", "n", "lane:DEMO"), "card": ("DEMO-2", "N", "card:DEMO-2")}
_ids = itertools.count(1000)


def rejected():
    return JbenchError(ExitCode.PERMISSION, "permission_denied", "no")


def report(*states: str, key: str | None = None) -> ExecReport:
    """A create report whose attempts end in the given states (`op1` ... in order)."""
    cr = CreateReport()
    for n, state in enumerate(states):
        op = f"op{n}"
        cr.sent(op)
        if state == "rejected":
            cr.rejected(op)
        elif state == "unknown":
            cr.unknown(op)
        elif state == "created":
            cr.created(op, key or "DEMO-101")
    return ExecReport(create=cr)


def fake_execution(line: str, rep: ExecReport | None = None) -> Execution:
    return Execution(next(_ids), line, False, rep or ExecReport())


class Stub:
    """Replaces `Board.run_line`: accepts every submit and keeps the executions for the test."""

    def __init__(self, b: Board):
        self.sent: list[Execution] = []
        b.run_line = self

    def __call__(self, line: str) -> Execution:
        ex = fake_execution(line)
        self.sent.append(ex)
        return ex


async def submit(pilot, app, kind="lane", text="First", region=True, stub=True):
    key, press, draft = CARDS[kind]
    await open_card(pilot, app, key, press)
    await pilot.press(*text)
    if region:
        await add_field(pilot, app, "Region", set_region)
    got = Stub(board(app)) if stub else None
    await pilot.press("enter")
    if stub:
        await wait_for(pilot, lambda: editor(app) is None)
    return draft, got


async def select_demo1(pilot, app):
    b = board(app)
    b.focus()
    b._select(reselect(b._lanes, next(i.id for i in b.store.issues() if i.key == "DEMO-1")))
    await settle(pilot)


def is_empty(b: Board, draft: str) -> bool:
    return (draft not in b.drafts and draft not in b.draft_fields and draft not in b.draft_meta
            and b._card_empty(draft))


def recorder(monkeypatch):
    calls = []
    monkeypatch.setattr(Board, "_returned", lambda self, snap, ops: calls.append((snap, ops)))
    return calls


# -- submitting --------------------------------------------------------------------------
@pytest.mark.parametrize("kind", ["lane", "card"])
async def test_submit_empties_the_card(kind):
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        draft, stub = await submit(pilot, app, kind)
        b = board(app)
        assert is_empty(b, draft) and b._info is None
        (ex, snap), = b._submitted.values()
        assert ex is stub.sent[0] and snap.summary == "First" and snap.key == draft
        assert snap.fields == {"customfield_10010": "1"} and snap.meta.type == "Task"
        assert snap.type == "Task"
        assert snap.where == ("DEMO" if kind == "lane" else "under DEMO-2")
        await open_card(pilot, app, CARDS[kind][0], CARDS[kind][1])
        assert editor(app).value == "" and b.card_line(draft) == "" and b._info is None


async def test_busy_submit_keeps_everything():
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await open_card(pilot, app, "DEMO-1", "n")
        await pilot.press(*"First")
        await add_field(pilot, app, "Region", set_region)
        b = board(app)
        b.run_line = lambda line: None  # the console is busy
        await pilot.press("enter")
        await settle(pilot)
        ed = editor(app)
        assert ed is not None and ed.value == "First" and app.focused is ed
        assert ed.border_subtitle == BUSY_NOTE
        assert b.draft_fields["lane:DEMO"] == {"customfield_10010": "1"}
        assert b.draft_meta["lane:DEMO"].type == "Task" and b._submitted == {}


async def test_busy_tab_keeps_text_fields_meta_focus():
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await open_card(pilot, app, "DEMO-1", "n")
        await pilot.press(*"First")
        await add_field(pilot, app, "Region", set_region)
        b = board(app)
        b.run_line = lambda line: None
        await pilot.press("tab")
        await settle(pilot)
        ed = editor(app)
        assert ed is not None and ed.value == "First" and app.focused is ed
        assert ed.border_subtitle == BUSY_NOTE
        assert b.draft_fields["lane:DEMO"] == {"customfield_10010": "1"}
        assert b.draft_meta["lane:DEMO"].type == "Task"


# -- settling: created ---------------------------------------------------------------------
async def test_created_drops_the_snapshot():
    app, _ctx, fake, store = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        draft, _ = await submit(pilot, app, stub=False)
        b = board(app)
        await wait_for(pilot, lambda: creates(fake) and not b._submitted)
        await settle(pilot)
        assert b._kept == {} and is_empty(b, draft) and editor(app) is None
        assert store.pending() == []


async def test_retrieval_failed_after_key_counts_as_created():
    app, _ctx, fake, _ = make()
    fake.fail_next("get_issue", JbenchError(ExitCode.INTERNAL, "boom", "cannot read it"))
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        draft, _ = await submit(pilot, app, stub=False)
        b = board(app)
        await wait_for(pilot, lambda: creates(fake) and not b._submitted)
        await settle(pilot)
        assert b._kept == {} and is_empty(b, draft) and editor(app) is None


async def test_acked_error_with_a_created_attempt_counts_as_created():
    """Exit 12 after Jira acknowledged a key (the report holds the created attempt): dropped."""
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        draft, stub = await submit(pilot, app)
        b = board(app)
        stub.sent[0].report = report("created")
        b.write_done(stub.sent[0], None, JbenchError(ExitCode.ACKED_DETAILS_UNAVAILABLE, "acked", "x"))
        await settle(pilot)
        assert b._kept == {} and b._submitted == {} and is_empty(b, draft) and editor(app) is None


# -- settling: not created -----------------------------------------------------------------
async def test_not_created_restores_to_empty_card():
    app, _ctx, fake, store = make()
    fake.fail_next("create_issue", rejected())
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await submit(pilot, app, stub=False)
        b = board(app)
        await wait_for(pilot, lambda: editor(app) is not None)
        assert editor(app).value == "First" and app.focused is editor(app)
        assert b.draft_fields["lane:DEMO"] == {"customfield_10010": "1"}
        assert b.draft_meta["lane:DEMO"].type == "Task"
        assert b._submitted == {} and b._kept == {} and store.pending() == []
        assert len(creates(fake)) == 1


def _cancel_same_tick(app, ctx, monkeypatch):
    orig = Board.on_input_submitted

    def wrapped(self, event):
        orig(self, event)
        app.query_one(Console).cancel()  # before the worker's first step
    monkeypatch.setattr(Board, "on_input_submitted", wrapped)


def _too_long(app, ctx, monkeypatch):
    editor(app).value = "x" * 300


def _identity(app, ctx, monkeypatch):
    ctx.identity_blocked = "token belongs to another account"


@pytest.mark.parametrize("how", [_cancel_same_tick, _too_long, _identity])
async def test_not_created_before_capture_restores(how, monkeypatch):
    app, ctx, fake, store = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await open_card(pilot, app, "DEMO-1", "n")
        await pilot.press(*"First")
        await add_field(pilot, app, "Region", set_region)
        how(app, ctx, monkeypatch)
        want = editor(app).value
        await pilot.press("enter")
        b = board(app)
        await wait_for(pilot, lambda: editor(app) is not None and not b._submitted)
        assert editor(app).value == want and app.focused is editor(app)
        assert b.draft_fields["lane:DEMO"] == {"customfield_10010": "1"}
        assert b.draft_meta["lane:DEMO"].type == "Task" and b._kept == {}
        assert creates(fake) == [] and store.pending() == []


def _text_only(b, key, meta):
    b.drafts[key] = "Newer"


def _fields_only(b, key, meta):
    b.draft_fields[key] = {"customfield_10010": "2"}


def _type_only(b, key, meta):
    b.draft_meta[key] = meta


async def _blank_editor(pilot, app):
    await open_card(pilot, app, "DEMO-1", "n")


async def _field_form(pilot, app):
    board(app).run_line = app._run_from_board  # the real console runs the `fields` request
    await open_card(pilot, app, "DEMO-1", "n")
    await pilot.press("tab")
    await wait_for_screen(pilot, app, PromptScreen)


def _fields_request(b, key, meta):
    b._fields_inflight["fields -p DEMO"] = key


@pytest.mark.parametrize("setup", [_text_only, _fields_only, _type_only, _fields_request,
                                   _blank_editor, _field_form])
async def test_not_created_never_overwrites(setup, monkeypatch):
    app, *_ = make()
    returned = recorder(monkeypatch)
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        draft, stub = await submit(pilot, app)
        b = board(app)
        snap = b._submitted[stub.sent[0].id][1]
        if asyncio.iscoroutinefunction(setup):
            await setup(pilot, app)
        else:
            setup(b, draft, snap.meta)
        before = (dict(b.drafts), dict(b.draft_fields), dict(b.draft_meta),
                  editor(app) is not None, editor(app).value if editor(app) else None)
        stub.sent[0].report = report("rejected")
        b.write_done(stub.sent[0], None, rejected())
        await settle(pilot)
        after = (dict(b.drafts), dict(b.draft_fields), dict(b.draft_meta),
                 editor(app) is not None, editor(app).value if editor(app) else None)
        assert after == before
        assert returned == [(snap, ("op0",))] and b._submitted == {} and b._kept == {}


@pytest.mark.parametrize("how", ["dismissed", "recovered", "other_process"])
async def test_duplicate_guard_declined_restores(how):
    app, ctx, fake, store = make()
    older = new_op_id()
    if how != "other_process":
        ctx.actionlog().append(older, "create", "sent", project="DEMO", type="Task", parent=None,
                               assignee="me", summary="First")
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        if how == "other_process":
            ctx.actionlog().append(older, "create", "sent", project="DEMO", type="Task",
                                   parent=None, assignee="me", summary="First")
        else:
            await wait_for(pilot, lambda: store.pending())
        if how == "dismissed":
            await select_demo1(pilot, app)
            await pilot.press("up", "x")  # the pending card sits above DEMO-1
            await wait_for(pilot, lambda: store.pending() == [])
        await open_card(pilot, app, "DEMO-1", "n")
        await pilot.press(*"First")
        await add_field(pilot, app, "Region", set_region)
        await pilot.press("enter")
        await wait_for_screen(pilot, app, PromptScreen)
        await choose(pilot, app, "No")
        b = board(app)
        await wait_for(pilot, lambda: editor(app) is not None and not b._submitted)
        assert editor(app).value == "First" and b._kept == {}
        assert b.draft_fields["lane:DEMO"] == {"customfield_10010": "1"}
        assert creates(fake) == []


# -- settling: uncertain -----------------------------------------------------------------
async def test_uncertain_keeps_snapshot_by_op():
    app, _ctx, fake, store = make()
    fake.create_outcome = "lost_after_create"
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        draft, _ = await submit(pilot, app, stub=False)
        b = board(app)
        await wait_for(pilot, lambda: b._kept and not b._submitted)
        (op, snap), = b._kept.items()
        assert [p.op for p in store.pending()] == [op]
        assert snap.summary == "First" and snap.fields == {"customfield_10010": "1"}
        assert snap.meta.type == "Task" and is_empty(b, draft) and editor(app) is None


async def test_unknown_then_reconcile_found_next_capture_empty(monkeypatch):
    monkeypatch.setattr("jbench.services.reconcile.DELAYS", (0,))
    app, _ctx, fake, store = make()
    fake.create_outcome = "lost_after_create"
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        draft, _ = await submit(pilot, app, stub=False)
        b = board(app)
        await wait_for(pilot, lambda: b._kept and not b._submitted)
        await select_demo1(pilot, app)
        await pilot.press("up", "r")
        await wait_for(pilot, lambda: store.pending() == [])
        console = app.query_one(Console)
        await wait_for(pilot, lambda: not console.busy)
        await settle(pilot)
        assert is_empty(b, draft) and editor(app) is None
        await open_card(pilot, app, "DEMO-1", "n")
        assert editor(app).value == "" and b.card_line(draft) == ""


# -- several executions ------------------------------------------------------------------
async def _two(pilot, app):
    b = board(app)
    await open_card(pilot, app, "DEMO-1", "n")
    await pilot.press(*"A")
    stub = Stub(b)
    await pilot.press("enter")
    await wait_for(pilot, lambda: editor(app) is None)
    await open_card(pilot, app, "DEMO-1", "n")
    await pilot.press(*"B")
    await pilot.press("enter")
    await wait_for(pilot, lambda: editor(app) is None)
    assert len(stub.sent) == 2
    return b, stub.sent


async def test_two_pending_creates_one_card_touch_no_draft(monkeypatch):
    app, *_ = make()
    returned = recorder(monkeypatch)
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        b, (a, c) = await _two(pilot, app)
        a.report, c.report = report("sent", "unknown"), report("created")
        b.write_done(a, None, JbenchError(ExitCode.UNKNOWN_OUTCOME, "unknown_outcome", "?"))
        b.write_done(c, None, None)
        await settle(pilot)
        assert b.drafts == {} and b.draft_fields == {} and b.draft_meta == {}
        assert editor(app) is None and returned == [] and len(b._kept) == 1
        assert b._submitted == {}


async def test_two_not_created_restore_once_and_return_the_other(monkeypatch):
    app, *_ = make()
    returned = recorder(monkeypatch)
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        b, (a, c) = await _two(pilot, app)
        b.run_line = lambda line: None  # keep the restored card from reopening on its own
        a.report, c.report = report("rejected"), report("rejected")
        b.write_done(a, None, rejected())
        b.write_done(c, None, rejected())
        await settle(pilot)
        assert b.drafts == {"lane:DEMO": "A"}  # the first restore took the empty card
        assert [snap.summary for snap, _ in returned] == ["B"]


async def test_duplicate_notification_settles_once(monkeypatch):
    app, *_ = make()
    returned = recorder(monkeypatch)
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        b, (a, c) = await _two(pilot, app)
        a.report = report("rejected")
        b.write_done(a, None, rejected())
        b.write_done(a, None, rejected())  # a repeat is ignored
        await settle(pilot)
        assert c.id in b._submitted and a.id not in b._submitted
        assert returned == []  # the card was empty for A; the repeat did nothing
        assert b.drafts == {"lane:DEMO": "A"} and len(b._submitted) == 1
        c.report = report("unknown")
        b.write_done(c, None, JbenchError(ExitCode.UNKNOWN_OUTCOME, "unknown_outcome", "?"))
        assert list(b._kept) == ["op0"] and b._submitted == {}


async def test_typed_unknown_add_makes_no_snapshot():
    app, _ctx, fake, store = make()
    fake.create_outcome = "lost_after_create"
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        inp = app.query_one("#console-input")
        inp.value = "add -p DEMO -- Lost"
        inp.focus()
        await pilot.press("enter")
        await wait_for(pilot, lambda: [p.state for p in store.pending()] == ["unknown"])
        console = app.query_one(Console)
        await wait_for(pilot, lambda: not console.busy)
        await settle(pilot)
        b = board(app)
        assert b._kept == {} and b._submitted == {} and b.drafts == {}


async def test_late_completion_after_unmount_is_ignored(monkeypatch):
    app, *_ = make()
    returned = recorder(monkeypatch)
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        _draft, stub = await submit(pilot, app)
        b = board(app)
        await b.remove()
        ex = stub.sent[0]
        ex.report = report("rejected")
        b.write_done(ex, None, rejected())  # no crash, no restore, no note
        assert b.drafts == {} and b.draft_fields == {} and returned == [] and b._submitted == {}


async def test_restore_does_not_steal_focus_from_console():
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        draft, stub = await submit(pilot, app)
        b = board(app)
        inp = app.query_one("#console-input")
        inp.focus()
        await settle(pilot)
        ex = stub.sent[0]
        ex.report = report("rejected")
        b.write_done(ex, None, rejected())
        await settle(pilot)
        assert app.focused is inp and editor(app) is None
        assert b.drafts == {draft: "First"}
        assert b.draft_fields[draft] == {"customfield_10010": "1"}
        assert b.draft_meta[draft].type == "Task"
        assert "DEMO: create failed — draft kept, press n to edit" in [
            n.message for n in app._notifications]


async def test_cancelled_error_before_start_is_not_created():
    """A fabricated cancelled completion with no create report is `not_created`."""
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        _draft, stub = await submit(pilot, app)
        b = board(app)
        b.write_done(stub.sent[0], None, Cancelled())
        await wait_for(pilot, lambda: editor(app) is not None)
        assert editor(app).value == "First"


async def test_missing_report_with_a_write_result_counts_as_created():
    """No create report but a WriteResult came back: an issue exists, so nothing is restored
    (restoring would invite a duplicate). The same missing report with an error is not created."""
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        draft, stub = await submit(pilot, app)
        b = board(app)
        done = WriteResult(op="op0", state="confirmed", key="DEMO-101", url=None, project="DEMO",
                           assignee="me")
        assert stub.sent[0].report.create is None
        b.write_done(stub.sent[0], done, None)
        await settle(pilot)
        assert b._submitted == {} and b._kept == {} and is_empty(b, draft) and editor(app) is None
        # counterpart: no report, no result, an error -> restored
        b.run_line = app._run_from_board  # the real console runs the `fields` request
        draft, stub = await submit(pilot, app, text="Again")
        b.write_done(stub.sent[0], None, rejected())
        await wait_for(pilot, lambda: editor(app) is not None)
        assert editor(app).value == "Again" and b.draft_fields[draft] == {"customfield_10010": "1"}
