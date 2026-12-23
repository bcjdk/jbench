"""Slice 3 / Task 11: board capture — inline editor, pending cards, recovery keys."""
from jbench.actionlog import new_op_id
from jbench.context import AppContext
from jbench.errors import ExitCode, JbenchError
from jbench.jira.fake import FakeJira
from jbench.store import BoardStore, PendingOp
from jbench.tui.app import JbenchApp
from jbench.tui.board import Board
from jbench.tui.board_model import Selection, reselect
from jbench.tui.capture import CaptureEditor
from jbench.tui.console import Console
from tests.cli.test_read_commands import CFG
from tests.helpers import DEMO, ME, OTHER, mk
from tests.services.test_destination import OPS, STD, hier
from tests.tui.test_app_layout import log_text, settle
from tests.tui.test_board_render import lane_text, wait_for

BUSY_NOTE = "console busy — try again when the current command finishes"


def mine(i):
    return i.model_copy(update={"assignee_account_id": ME})


def make(**fake_kw):
    issues = [mk(1, "Write docs", assignee=ME), mine(hier(100, 1)), mine(hier(5, -1)),
              mk(9, "Patch hosts", assignee=ME, project=OPS)]
    store = BoardStore()
    for i in issues:
        store.apply_issue(store.token(), i)
    fake = FakeJira(issues, [DEMO, OPS], issue_types={"DEMO": list(STD), "OPS": list(STD)}, **fake_kw)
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


def editor(app) -> CaptureEditor | None:
    found = list(app.query(CaptureEditor))
    return found[0] if found else None


def creates(fake):
    return [c for c in fake.calls if c[0] == "create_issue"]


def toasts(app):
    return [n.message for n in app._notifications]


async def test_n_in_ops_lane_creates_in_ops_with_echo():
    app, ctx, fake, _ = make()
    ctx.working_context = "DEMO"  # AC7: browsing OPS, `n` goes to OPS regardless of context
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await select(pilot, app, "OPS-9")
        await pilot.press("n")
        await wait_for(pilot, lambda: editor(app) is not None)
        ed = editor(app)
        assert app.focused is ed
        assert ed.border_title == "NEW · Task in OPS Operations"
        assert ed.border_subtitle == "enter create · tab fields · esc keep · ^u clear"
        await pilot.press(*"Rotate prod certs", "enter")
        await wait_for(pilot, lambda: creates(fake))
        assert creates(fake)[0][1]["project"] == {"key": "OPS"}
        assert "› add -p OPS -- 'Rotate prod certs'   (from board)" in log_text(app)
        await wait_for(pilot, lambda: "OPS-10" in lane_text(app, "OPS"))
        # the card can appear a tick before the board drops the draft (on_write_done)
        await wait_for(pilot, lambda: board(app).drafts == {})
        assert editor(app) is None


async def test_N_on_epic_shows_task_under_epic_label():
    app, _, fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await select(pilot, app, "DEMO-1")
        await pilot.press("N")
        await wait_for(pilot, lambda: editor(app) is not None)
        assert editor(app).border_title == "NEW · Sub-task of DEMO-1"
        await pilot.press("escape")
        await select(pilot, app, "DEMO-100")
        await pilot.press("N")
        await wait_for(pilot, lambda: editor(app) is not None)
        assert editor(app).border_title == "NEW · Task under epic DEMO-100"
        await pilot.press(*"Child", "enter")
        await wait_for(pilot, lambda: creates(fake))
        assert creates(fake)[0][1]["parent"] == {"key": "DEMO-100"}
        assert "› sub DEMO-100 -- Child   (from board)" in log_text(app)


async def test_pending_card_then_real_card():
    app, _, fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await select(pilot, app, "DEMO-1")
        await pilot.press("n", *"Slow one")
        fake.delay = 0.3
        await pilot.press("enter")
        await wait_for(pilot, lambda: "◌ creating…" in lane_text(app, "DEMO"))
        await wait_for(pilot, lambda: "DEMO-101" in lane_text(app, "DEMO"))
        assert "◌" not in lane_text(app, "DEMO")


async def test_rejected_reopens_editor_with_text():
    app, _, fake, store = make()
    fake.fail_next("create_issue", JbenchError(ExitCode.PERMISSION, "permission_denied", "no"))
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await select(pilot, app, "DEMO-1")
        await pilot.press("n", *"Keep me", "enter")
        await wait_for(pilot, lambda: creates(fake))
        await wait_for(pilot, lambda: editor(app) is not None)
        assert editor(app).value == "Keep me" and app.focused is editor(app)
        assert store.pending() == []


async def test_esc_keeps_draft_ctrl_u_clears():
    app, _, _, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await select(pilot, app, "DEMO-1")
        await pilot.press("n", *"abc", "escape")
        await settle(pilot)
        assert editor(app) is None and app.focused is board(app)
        await pilot.press("n")
        await wait_for(pilot, lambda: editor(app) is not None)
        assert editor(app).value == "abc"
        await pilot.press("ctrl+u")
        assert editor(app).value == ""
        await pilot.press("escape", "n")
        await wait_for(pilot, lambda: editor(app) is not None)
        assert editor(app).value == ""


async def test_shortcuts_do_not_fire_while_typing_in_editor():
    app, _, fake, store = make()
    op = new_op_id()
    store.set_pending(PendingOp(op=op, project_key="DEMO", summary="Lost", parent_key=None, state="unknown"))
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await select(pilot, app, "DEMO-1")
        await pilot.press("up")  # the pending row sits above the cards in TO DO
        assert board(app).selection.pending == 0
        await pilot.press("n")
        await wait_for(pilot, lambda: editor(app) is not None)
        await pilot.press(*"nxrN:/?")
        await settle(pilot)
        assert editor(app).value == "nxrN:/?" and len(app.query(CaptureEditor)) == 1
        assert [p.op for p in store.pending()] == [op] and creates(fake) == []
        assert "reconcile" not in log_text(app)


async def test_pending_card_removed_when_assigned_elsewhere():
    app, _, _, store = make(reject_assignee_me={"OPS"}, default_assignee={"OPS": OTHER})
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await select(pilot, app, "OPS-9")
        await pilot.press("n", *"Theirs", "enter")
        await wait_for(pilot, lambda: len(app.screen_stack) > 1)  # me rejected: pick a fallback
        await pilot.press("enter")  # "Use the project's default assignee"
        await wait_for(pilot, lambda: "not on your board" in log_text(app))
        await settle(pilot)
        assert store.pending() == [] and "OPS-10" not in lane_text(app, "OPS")
        await wait_for(pilot, lambda: board(app).drafts == {})


async def test_quit_during_create_surfaces_on_restart():
    _, ctx, _, _ = make()
    op = new_op_id()
    ctx.actionlog().append(op, "create", "sent", project="DEMO", type="Task", parent=None,
                           assignee="me", summary="Lost on quit")  # quit before any outcome line
    app, _, _, store = make()  # a fresh process on the same data dir
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await wait_for(pilot, lambda: "1 operation has an unknown outcome — log pending · reconcile OP"
                       in log_text(app))
        await wait_for(pilot, lambda: "? outcome unknown" in lane_text(app, "DEMO"))
        assert [(p.op, p.state) for p in store.pending()] == [(op, "unknown")]


async def test_r_on_unknown_runs_reconcile(monkeypatch):
    monkeypatch.setattr("jbench.services.reconcile.DELAYS", (0,))
    app, ctx, fake, store = make()
    op = new_op_id()
    ctx.actionlog().append(op, "create", "sent", project="OPS", type="Task", parent=None,
                           assignee="me", summary="Patch hosts")
    hit = next(i for i in fake.issues if i.key == "OPS-9")
    fake.issues[fake.issues.index(hit)] = hit.model_copy(update={"creator_account_id": ME,
                                                                 "created": fake.now})
    fake.properties[("OPS-9", "jbench.op")] = {"op": op}
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await wait_for(pilot, lambda: store.pending())
        await select(pilot, app, "OPS-9")
        await pilot.press("up")
        assert board(app).selection == Selection(board(app).selection.lane, 0, 0, pending=0)
        await pilot.press("r")
        await wait_for(pilot, lambda: f"› reconcile {op}   (from board)" in log_text(app))
        await wait_for(pilot, lambda: store.pending() == [])
        assert creates(fake) == []


async def test_x_dismisses_pending_but_keeps_it_in_the_log():
    app, ctx, _, store = make()
    op = new_op_id()
    ctx.actionlog().append(op, "create", "sent", project="DEMO", type="Task", parent=None,
                           assignee="me", summary="Lost")
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await wait_for(pilot, lambda: store.pending())
        await select(pilot, app, "DEMO-1")
        await pilot.press("up", "x")
        await settle(pilot)
        assert store.pending() == [] and [r.op for r in ctx.actionlog().unresolved()] == [op]


async def test_summary_starting_with_dash():
    app, _, fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await select(pilot, app, "DEMO-1")
        await pilot.press("n", *"-v flag is ignored", "enter")
        await wait_for(pilot, lambda: creates(fake))
        assert creates(fake)[0][1]["summary"] == "-v flag is ignored"


async def test_busy_console_keeps_editor_open():
    app, _, fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        fake.delay = 5
        console = app.query_one(Console)
        assert console.start("show DEMO-1")
        await select(pilot, app, "DEMO-1")
        await pilot.press("n", *"Wait", "enter")
        await settle(pilot)
        ed = editor(app)
        assert ed is not None and ed.value == "Wait" and app.focused is ed
        assert ed.border_subtitle == BUSY_NOTE
        console.cancel()
        assert creates(fake) == []


async def test_N_on_subtask_refused_at_keypress():
    app, _, _, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await select(pilot, app, "DEMO-5")
        await pilot.press("N")
        await settle(pilot)
        assert editor(app) is None and app.focused is board(app)
        assert "sub-tasks cannot have children" in toasts(app)


async def test_lane_header_plus_and_pending_rendering():
    app, _, _, store = make()
    for state in ("sent", "unknown", "acked"):
        store.set_pending(PendingOp(op=new_op_id(), project_key="WEB", summary=f"S {state}",
                                    parent_key=None, state=state, key="WEB-1" if state == "acked" else None))
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        text = lane_text(app, "WEB")
        head = text.splitlines()[0]
        assert head.rstrip().endswith("(0) [+]")
        for marker in ("◌ creating…", "? outcome unknown", "r reconcile · x dismiss",
                       "acked WEB-1", "r retry"):
            assert marker in text, marker
        await pilot.click("#lane-WEB", offset=(head.index("[+]") + 1, 0))
        await wait_for(pilot, lambda: editor(app) is not None)
        assert editor(app).border_title == "NEW · Task in WEB"


# -- fix round 1 ----------------------------------------------------------------------------
def console_input(app):
    return app.query_one("#console-input")


async def _submit_failing(pilot, app, fake, text="Keep me"):
    fake.fail_next("create_issue", JbenchError(ExitCode.PERMISSION, "permission_denied", "no"))
    await select(pilot, app, "DEMO-1")
    await pilot.press("n", *text)
    fake.delay = 0.5
    await pilot.press("enter")


async def test_failed_create_does_not_steal_focus_from_console_only_mode():
    app, _, fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await _submit_failing(pilot, app, fake)
        await pilot.press("f2")
        await settle(pilot)
        assert app.focused is console_input(app)
        await pilot.press(*"lis")
        await wait_for(pilot, lambda: any("draft kept" in m for m in toasts(app)))
        await pilot.press("t")
        await settle(pilot)
        assert app.focused is console_input(app) and console_input(app).value == "list"
        assert editor(app) is None and board(app).drafts == {"lane:DEMO": "Keep me"}
        assert "DEMO: create failed — draft kept, press n to edit" in toasts(app)


async def test_failed_create_does_not_steal_focus_in_split_mode():
    app, _, fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await _submit_failing(pilot, app, fake)
        await pilot.press("ctrl+t", *"ab")
        await wait_for(pilot, lambda: any("draft kept" in m for m in toasts(app)))
        await settle(pilot)
        assert app.focused is console_input(app) and console_input(app).value == "ab"
        assert editor(app) is None and board(app).drafts == {"lane:DEMO": "Keep me"}


async def test_unknown_outcome_keeps_draft_without_reopening():
    app, _, fake, store = make()
    fake.create_outcome = "lost_after_create"
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await select(pilot, app, "DEMO-1")
        await pilot.press("n", *"Maybe", "enter")
        await wait_for(pilot, lambda: "? outcome unknown" in lane_text(app, "DEMO"))
        await settle(pilot)
        assert editor(app) is None and app.focused is board(app)
        assert board(app).drafts == {}  # the draft left with the submit; the unknown create holds it
        assert [p.state for p in store.pending()] == ["unknown"]


async def test_store_updates_while_typing_keep_the_editor():
    app, _, _, store = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await select(pilot, app, "DEMO-1")
        await pilot.press("n", *"abc")
        store.apply_issue(store.token(), mk(7, "New one", assignee=ME))
        store.set_pending(PendingOp(op=new_op_id(), project_key="DEMO", summary="Other",
                                    parent_key=None, state="sent"))
        await settle(pilot)
        await pilot.press("d")
        ed = editor(app)
        assert ed is not None and app.focused is ed and ed.value == "abcd"


async def test_typed_console_line_does_not_drop_board_draft():
    app, _, _, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await select(pilot, app, "DEMO-1")
        await pilot.press("n", *"Same", "escape")
        console_input(app).value = "add -p DEMO -- Same"
        console_input(app).focus()
        await pilot.press("enter")
        await wait_for(pilot, lambda: "DEMO-101" in log_text(app))
        assert board(app).drafts == {"lane:DEMO": "Same"}


async def test_editor_warns_when_text_matches_an_unknown_create():
    app, _, _, store = make()
    store.set_pending(PendingOp(op=new_op_id(), project_key="DEMO", summary="Lost", parent_key=None,
                                state="unknown"))
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await select(pilot, app, "DEMO-1")
        await pilot.press("n", *"Los")
        assert editor(app).border_subtitle == "enter create · tab fields · esc keep · ^u clear"
        await pilot.press("t")
        assert editor(app).border_subtitle == (
            "an earlier create of this text has an unknown outcome — r to reconcile first")


async def test_recover_drops_invalid_parent_and_reports_unreadable_log(monkeypatch):
    app, ctx, _, store = make()
    op = new_op_id()
    ctx.actionlog().append(op, "create", "sent", project="DEMO", type="Task", parent="not a key",
                           assignee="me", summary="Odd")
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await wait_for(pilot, lambda: store.pending())
        assert store.pending()[0].parent_key is None
    app2, ctx2, _, _ = make()

    def boom():
        raise OSError("permission denied \x1b[31m")
    monkeypatch.setattr(ctx2, "actionlog", boom)
    async with app2.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await wait_for(pilot, lambda: "could not read the action log: permission denied" in log_text(app2))
        assert "\x1b" not in log_text(app2)
