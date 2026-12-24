"""Slice 4a / Task 8: change status from the board — `s`, card menu, marks, recovery."""
import asyncio
import threading
from dataclasses import replace

import pytest
from rich.text import Text
from textual.widgets import OptionList

from jbench.actionlog import ActionLog, new_op_id
from jbench.context import AppContext
from jbench.errors import ExitCode, JbenchError
from jbench.jira.fake import FakeJira
from jbench.models import IssueRef, TransitionMeta
from jbench.store import BoardStore, PendingOp, StatusMark
from jbench.tui.app import JbenchApp
from jbench.tui.board import Board, render_lane
from jbench.tui.board_model import ViewState, build_lanes, reselect
from jbench.tui.capture import CaptureEditor
from jbench.tui.console import Console, ConsoleInput
from jbench.tui.help import HelpScreen
from jbench.tui.preview import ContextMenu
from jbench.tui.tui_ui import PromptScreen
from tests.cli.test_read_commands import CFG
from tests.helpers import DEFAULT_WORKFLOW, DEMO, ME, mk
from tests.services.test_destination import STD
from tests.tui.test_app_layout import log_text, settle
from tests.tui.test_board_render import lane_text, wait_for, wait_for_screen

WEIRD = TransitionMeta(id="99", name="[b]x[/b]", to_status="In Review", to_category="indeterminate")
WORKFLOW = {**DEFAULT_WORKFLOW, "To Do": [*DEFAULT_WORKFLOW["To Do"], WEIRD]}


def at(i, status, cat):
    return i.model_copy(update={"status": status, "status_category": cat})


def make(**fake_kw):
    issues = [at(mk(1, "Write docs", assignee=ME), "In Progress", "indeterminate"),
              mk(2, "Second", assignee=ME)]
    store = BoardStore()
    for i in issues:
        store.apply_issue(store.token(), i)
    fake = FakeJira(issues, [DEMO], issue_types={"DEMO": list(STD)}, workflow=WORKFLOW, **fake_kw)
    ctx = AppContext.for_tests(fake, config=CFG)
    ctx.working_context = None
    return JbenchApp(ctx, store, syncer_factory=lambda c, s: None), ctx, fake, store


def board(app) -> Board:
    return app.query_one(Board)


async def select(pilot, app, key):
    b = board(app)
    b.focus()
    b._select(reselect(b._lanes, next(i.id for i in b.store.issues() if i.key == key)))
    await settle(pilot)


def column(app, key, c):
    return [x.issue.key for la in board(app)._lanes if la.project.key == "DEMO" for x in la.visible(c)]


def picker_labels(app) -> list[str]:
    """Plain labels; every prompt must be a Text with no spans (never parsed as markup)."""
    ol = app.screen.query_one(OptionList)
    prompts = [ol.get_option_at_index(n).prompt for n in range(ol.option_count)]
    assert all(isinstance(p, Text) and not p.spans for p in prompts)
    return [p.plain for p in prompts]


def posts(fake):
    return [c for c in fake.calls if c[0] == "transition_issue"]


def log_transition(ctx, key="DEMO-1", frm="In Progress", to="Done", state=None, **extra):
    op = new_op_id()
    ctx.actionlog().append(op, "transition", "sent", key=key, **{"from": frm}, transition="41", to=to)
    if state:
        ctx.actionlog().append(op, "transition", state, **extra)
    return op


def hold_after_post(fake):
    """Every get_issue after the POST hangs (until cancelled); `hit` is set when one is waiting."""
    hit, orig = threading.Event(), fake.get_issue

    async def get_issue(key):
        if posts(fake):
            hit.set()
            await asyncio.sleep(3600)
        return await orig(key)
    fake.get_issue = get_issue
    return hit


async def type_in_console(pilot, app, line):
    app.query_one(ConsoleInput).focus()
    await pilot.press(*line, "enter")


async def test_s_opens_picker_with_jira_transitions_and_echo():
    app, _, fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await select(pilot, app, "DEMO-1")
        await pilot.press("s")
        await wait_for_screen(pilot, app, PromptScreen)
        assert picker_labels(app) == ["Resolve → Done (needs: Resolution)", "Close → Done",
                                      "Back to To Do → To Do"]
        assert "› status DEMO-1   (from board)" in log_text(app)
        await pilot.press("escape")
        await settle(pilot)
        await select(pilot, app, "DEMO-2")
        await pilot.press("s")
        await wait_for_screen(pilot, app, PromptScreen)
        assert picker_labels(app) == ["Start → In Progress", "[b]x[/b] → In Review"]  # literal
        await pilot.press("escape")
        await settle(pilot)
        assert posts(fake) == []


async def test_picking_moves_card_to_done_column():
    app, _, fake, store = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await select(pilot, app, "DEMO-1")
        assert column(app, "DEMO-1", 1) == ["DEMO-1"]
        await pilot.press("s")
        await wait_for_screen(pilot, app, PromptScreen)
        await pilot.press("down", "enter")  # Close → Done
        await wait_for(pilot, lambda: column(app, "DEMO-1", 2) == ["DEMO-1"])
        assert [c[1:3] for c in posts(fake)] == [("DEMO-1", "41")] and store.marks() == {}


@pytest.mark.parametrize("outcome", ["lost", "ok"])
async def test_recovery_does_not_overwrite_newer_mark(monkeypatch, outcome):
    app, ctx, fake, store = make()
    a = log_transition(ctx)  # an earlier run's op A on DEMO-1
    entered, release, first = threading.Event(), threading.Event(), [True]
    real = ActionLog.unresolved

    def held(self):
        got = real(self)  # snapshot with A in it
        if first[0]:
            first[0] = False
            entered.set()
            release.wait(10)  # recovery's log read is held here until the test lets go
        return got
    monkeypatch.setattr(ActionLog, "unresolved", held)
    if outcome == "lost":
        fake.transition_outcome = "lost_before"
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        assert await asyncio.to_thread(entered.wait, 10)
        console = app.query_one(Console)
        await type_in_console(pilot, app, "status DEMO-1 Close")  # op B supersedes A
        await wait_for(pilot, lambda: not console.busy and posts(fake))
        b = store.marks().get("DEMO-1")
        assert (b.op != a and b.state == "unknown") if outcome == "lost" else b is None
        release.set()
        await wait_for(pilot, lambda: "operation" in log_text(app) and "unknown outcome" in log_text(app))
        await settle(pilot)
        got = store.marks().get("DEMO-1")
        if outcome == "ok":
            assert got is None and "? → Done" not in lane_text(app, "DEMO")
            return
        assert got == b  # B's mark, never A's
        await select(pilot, app, "DEMO-1")
        await pilot.press("r")
        await wait_for(pilot, lambda: f"› reconcile {b.op}   (from board)" in log_text(app))


async def test_recovery_does_not_resurrect_observed_op(monkeypatch):
    app, ctx, fake, store = make()
    a = log_transition(ctx)  # earlier run's op A on DEMO-1
    fake.move("DEMO-1", "Done", "done")  # Jira did apply it; no transitions remain
    entered, release, first = threading.Event(), threading.Event(), [True]
    real = ActionLog.unresolved

    def held(self):
        got = real(self)
        if first[0]:
            first[0] = False
            entered.set()
            release.wait(10)
        return got
    monkeypatch.setattr(ActionLog, "unresolved", held)
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        assert await asyncio.to_thread(entered.wait, 10)
        console = app.query_one(Console)
        await type_in_console(pilot, app, "status DEMO-1 Close")  # observes A, exits 6, no send
        await wait_for(pilot, lambda: not console.busy and ActionLog.operations(ctx.actionlog())[a].state == "observed")
        assert posts(fake) == []
        release.set()
        await wait_for(pilot, lambda: "unknown outcome" in log_text(app))
        await settle(pilot)
        assert store.marks()["DEMO-1"].state == "observed"


async def test_in_flight_mark_then_confirmed():
    app, _, fake, store = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await select(pilot, app, "DEMO-1")
        await pilot.press("s")
        await wait_for_screen(pilot, app, PromptScreen)
        fake.delay = 0.4
        await pilot.press("down", "enter")
        await wait_for(pilot, lambda: "◌ → Done" in lane_text(app, "DEMO"))
        assert store.marks()["DEMO-1"].state == "sent"
        await wait_for(pilot, lambda: column(app, "DEMO-1", 2) == ["DEMO-1"])
        assert store.marks() == {} and "◌" not in lane_text(app, "DEMO")


async def test_unknown_mark_r_reconciles_x_dismisses():
    app, ctx, fake, store = make()
    op1, op2 = log_transition(ctx), log_transition(ctx, key="DEMO-2", frm="To Do")
    fake.move("DEMO-1", "Done", "done")  # Jira did apply it
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await wait_for(pilot, lambda: set(store.marks()) == {"DEMO-1", "DEMO-2"})
        assert "? → Done" in lane_text(app, "DEMO") and "r reconcile · x dismiss" in lane_text(app, "DEMO")
        await select(pilot, app, "DEMO-1")
        await pilot.press("r")
        await wait_for(pilot, lambda: f"› reconcile {op1}   (from board)" in log_text(app))
        await wait_for(pilot, lambda: store.marks()["DEMO-1"].state == "observed")
        # T7 carry-over: the card is drawn in DONE with the observed badge
        await wait_for(pilot, lambda: column(app, "DEMO-1", 2) == ["DEMO-1"])
        assert "≈ Done" in lane_text(app, "DEMO")
        await select(pilot, app, "DEMO-2")
        await pilot.press("x")
        await settle(pilot)
        assert "DEMO-2" not in store.marks() and "DEMO-1" in store.marks()
        assert op2 in [r.op for r in ctx.actionlog().unresolved()]  # dismissing forgets nothing
        assert posts(fake) == []


async def test_quit_during_transition_surfaces_on_restart():
    app, _, fake, _ = make()
    hung = threading.Event()
    orig = fake.transition_issue

    async def transition_issue(*a):
        hung.set()
        await asyncio.sleep(3600)
        await orig(*a)
    fake.transition_issue = transition_issue
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await type_in_console(pilot, app, "status DEMO-1 Close")
        await wait_for(pilot, hung.is_set)
        await settle(pilot)
        app.exit()
    app2, _, _, store2 = make()  # a fresh process on the same data dir
    async with app2.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await wait_for(pilot, lambda: "1 operation has an unknown outcome" in log_text(app2))
        await wait_for(pilot, lambda: "? → Done" in lane_text(app2, "DEMO"))
        assert store2.marks()["DEMO-1"].state == "unknown"


async def test_menu_change_status_and_new_subtask():
    app, _, _, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await select(pilot, app, "DEMO-1")
        await pilot.press("m")
        await wait_for_screen(pilot, app, ContextMenu)
        ol = app.screen.query_one(OptionList)
        assert [(o.id, o.disabled) for o in (ol.get_option_at_index(n) for n in range(4))] == [
            ("preview", False), ("open", False), ("status", False), ("child", False)]
        await pilot.press("down", "down", "enter")
        await wait_for_screen(pilot, app, PromptScreen)
        assert "› status DEMO-1   (from board)" in log_text(app)
        await pilot.press("escape")
        await settle(pilot)
        await pilot.press("m")
        await wait_for_screen(pilot, app, ContextMenu)
        await pilot.press("down", "down", "down", "enter")
        await wait_for(pilot, lambda: list(app.query(CaptureEditor)))
        assert next(iter(app.query(CaptureEditor))).border_title == "NEW · Sub-task of DEMO-1"


async def test_s_does_not_fire_while_typing():
    app, _, fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await select(pilot, app, "DEMO-1")
        await pilot.press("n")
        await wait_for(pilot, lambda: list(app.query(CaptureEditor)))
        await pilot.press(*"status")
        assert next(iter(app.query(CaptureEditor))).value == "status"
        await pilot.press("escape")
        await settle(pilot)
        app.query_one(ConsoleInput).focus()
        await pilot.press("s")
        assert app.query_one(ConsoleInput).value == "s"
        assert "status DEMO-1" not in log_text(app) and posts(fake) == []
        assert not isinstance(app.screen, PromptScreen)


async def test_help_lists_s():
    app, _, _, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        board(app).focus()
        await pilot.press("f1")
        await wait_for_screen(pilot, app, HelpScreen)
        text = "\n".join(str(w.render()) for w in app.screen.query("Static"))
        assert "Change status" in text


async def test_marks_readable_at_80x24():
    app, _, _, store = make()
    store.set_mark(StatusMark(op=new_op_id(), key="DEMO-1", state="unknown", to_status="Done"))
    async with app.run_test(size=(80, 24)) as pilot:
        await settle(pilot)
        await wait_for(pilot, lambda: "DEMO-1" in lane_text(app, "DEMO"))
        row = next(ln for ln in lane_text(app, "DEMO").splitlines() if "DEMO-1" in ln)
        assert "?" in row.split("DEMO-1", 1)[1]  # compact: the key and the mark survive
        b = board(app)
        b.view = replace(b.view, compact=False)  # roomy cards at the same width
        await settle(pilot)
        text = lane_text(app, "DEMO")
        assert "DEMO-1" in text and "? → Done" in text and "r reconcile" in text


async def test_s_on_pending_create_card_refused():
    app, _, fake, store = make()
    store.set_pending(PendingOp(op=new_op_id(), project_key="DEMO", summary="Lost", parent_key=None,
                                state="unknown"))
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await select(pilot, app, "DEMO-2")  # TO DO: the pending create card sits above it
        await pilot.press("up")
        assert board(app).selection.pending == 0
        await pilot.press("s")
        await settle(pilot)
        assert any("not created yet" in n.message for n in app._notifications)
        assert "status" not in log_text(app) and posts(fake) == []


async def test_console_cancel_during_confirm_read_shows_acked():
    app, _, fake, store = make()
    hit = hold_after_post(fake)
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await type_in_console(pilot, app, "status DEMO-1 Close")
        await wait_for(pilot, hit.is_set)
        await pilot.press("ctrl+c")
        console = app.query_one(Console)
        await wait_for(pilot, lambda: not console.busy)
        await settle(pilot)
        assert "Jira accepted the change of DEMO-1 to Done" in log_text(app)
        assert app.query_one(ConsoleInput).value == ""  # never offer the line again
        assert store.marks()["DEMO-1"].state == "acked" and "→ Done unconfirmed" in lane_text(app, "DEMO")
        assert len(posts(fake)) == 1


async def test_console_escape_on_conflict_picker_reports_rejection():
    app, _, fake, _ = make()
    orig = fake.transition_issue

    async def hooked(key, tid, fields):
        fake.move(key, "In Review", "indeterminate")  # someone else moved it
        fake.fail_next("transition_issue", JbenchError(ExitCode.CONFLICT, "conflict", "stale"))
        return await orig(key, tid, fields)
    fake.transition_issue = hooked
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await type_in_console(pilot, app, "status DEMO-1")
        await wait_for_screen(pilot, app, PromptScreen)
        await pilot.press("down", "enter")  # Close
        await wait_for(pilot, lambda: len(posts(fake)) == 1)
        await wait_for(pilot, lambda: "changed in Jira" in "".join(n.message for n in app._notifications)
                       or isinstance(app.screen, PromptScreen) and picker_labels(app)[0].startswith("Resolve"))
        await wait_for_screen(pilot, app, PromptScreen)
        await pilot.press("escape")
        console = app.query_one(Console)
        await wait_for(pilot, lambda: not console.busy)
        assert "rejected the status change" in log_text(app)
        assert "\ncancelled" not in "\n" + log_text(app)


async def test_console_cancel_before_send_restores_line():
    app, _, fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await type_in_console(pilot, app, "status DEMO-1")
        await wait_for_screen(pilot, app, PromptScreen)
        await pilot.press("escape")
        console = app.query_one(Console)
        await wait_for(pilot, lambda: not console.busy)
        await settle(pilot)
        assert "cancelled" in log_text(app)
        assert app.query_one(ConsoleInput).value == "status DEMO-1" and posts(fake) == []


async def test_console_cancelled_acked_create_not_refilled():
    app, _, fake, _ = make()
    hit, orig = threading.Event(), fake.get_issue

    async def get_issue(key):
        if any(c[0] == "create_issue" for c in fake.calls):
            hit.set()
            await asyncio.sleep(3600)
        return await orig(key)
    fake.get_issue = get_issue
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await type_in_console(pilot, app, "add -p DEMO -- Fresh")
        await wait_for(pilot, hit.is_set)
        await pilot.press("ctrl+c")
        console = app.query_one(Console)
        await wait_for(pilot, lambda: not console.busy)
        await settle(pilot)
        assert "details" in log_text(app).lower() or "accepted" in log_text(app).lower()
        assert app.query_one(ConsoleInput).value == ""


@pytest.mark.parametrize("width", [120, 80])
def test_recovery_hint_on_child_card_is_not_a_parent_link(width):
    child = mk(5, "Child", assignee=ME).model_copy(update={
        "issue_type": "Sub-task", "hierarchy_level": -1, "parent": IssueRef(key="DEMO-9", summary="Up")})

    def clicks(marks):
        lane = build_lanes([child], ViewState(), marks=marks)[0]
        text = render_lane(lane, None, width, False)
        return text.plain, [sp.style.meta["@click"] for sp in text.spans
                            if not isinstance(sp.style, str) and "@click" in sp.style.meta]
    plain, links = clicks({})
    assert "Sub-task of DEMO-9" in plain
    assert any("DEMO-9" in str(c) for c in links)  # control: an unmarked child links its parent
    mark = StatusMark(op=new_op_id(), key="DEMO-5", state="unknown", to_status="Done")
    plain, links = clicks({"DEMO-5": mark})
    assert "r reconcile" in plain and "Sub-task of" not in plain
    assert not any("DEMO-9" in str(c) for c in links)


async def test_s_picker_does_not_offer_the_current_status():
    # Design note 2026-12-24: a team-managed workflow lets every status go to itself; not offered.
    app, _, fake, _ = make()
    fake.workflow = {**WORKFLOW, "In Progress": [
        TransitionMeta(id="22", name="In Progress", to_status="In Progress",
                       to_category="indeterminate"), *WORKFLOW["In Progress"]]}
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await select(pilot, app, "DEMO-1")
        await pilot.press("s")
        await wait_for_screen(pilot, app, PromptScreen)
        assert picker_labels(app) == ["Resolve → Done (needs: Resolution)", "Close → Done",
                                      "Back to To Do → To Do"]
        await pilot.press("escape")
        await settle(pilot)
        assert posts(fake) == []
