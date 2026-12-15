"""Slice 3 acceptance (AC7-AC9): task capture. Public entry points only: CLI `main` and the
workspace driven by Pilot, against FakeJira. Docstrings quote the design §10 clauses."""
import asyncio
import json
from datetime import timedelta

from jbench.cli.main import main
from jbench.errors import ExitCode, JbenchError
from jbench.models import AllowedValue
from jbench.tui.console import Console
from jbench.tui.tui_ui import FieldsScreen
from tests.cli.test_capture_commands import fake, log
from tests.cli.test_read_commands import mkctx
from tests.helpers import ME, OTHER, mk
from tests.services.test_capture import fm
from tests.services.test_destination import TASK
from tests.tui.test_app_layout import log_text, settle
from tests.tui.test_board_render import lane_text, wait_for
from tests.tui.test_capture import (
    board,
    creates,
    editor,
    make,
    select,
)


async def run_command(pilot, app, line):
    await submit(pilot, app, line)
    await wait_for(pilot, lambda: not app.query_one(Console).busy)


async def submit(pilot, app, line):
    inp = app.query_one("#console-input")
    inp.focus()
    inp.value = line
    await pilot.press("enter")


# -- AC7 ----------------------------------------------------------------------------------
async def test_ac7_context_capture_and_board_creation():
    """AC7: `context DEMO`; `add "X"` -> `◌` then card in DEMO lane after confirmation;
    browsing OPS does not change destination; `n` in OPS creates in OPS; `N` on DEMO-123
    creates a subtask; `N` on an epic shows "Task under epic" before submission."""
    app, ctx, fake_, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await run_command(pilot, app, "context DEMO")
        assert ctx.working_context == "DEMO"
        fake_.delay = 0.3
        await submit(pilot, app, 'add "X"')
        await wait_for(pilot, lambda: "◌ creating…" in lane_text(app, "DEMO"))
        await wait_for(pilot, lambda: "DEMO-101" in lane_text(app, "DEMO"))
        assert "◌" not in lane_text(app, "DEMO")
        await wait_for(pilot, lambda: not app.query_one(Console).busy)
        fake_.delay = 0.0
        # browsing OPS does not change the destination
        await select(pilot, app, "OPS-9")
        assert ctx.working_context == "DEMO"
        await run_command(pilot, app, 'add "Y"')
        assert creates(fake_)[-1][1]["project"] == {"key": "DEMO"}
        # `n` in OPS creates in OPS
        await select(pilot, app, "OPS-9")
        await pilot.press("n")
        await wait_for(pilot, lambda: editor(app) is not None)
        assert editor(app).border_title == "NEW · Task in OPS Operations"
        await pilot.press(*"Z", "enter")
        await wait_for(pilot, lambda: len(creates(fake_)) == 3)
        assert creates(fake_)[-1][1]["project"] == {"key": "OPS"}
        assert ctx.working_context == "DEMO"
        await wait_for(pilot, lambda: not app.query_one(Console).busy)
        # N on a standard issue creates a subtask; on an epic it says "Task under epic"
        await select(pilot, app, "DEMO-1")
        await pilot.press("N")
        await wait_for(pilot, lambda: editor(app) is not None)
        assert editor(app).border_title == "NEW · Sub-task of DEMO-1"
        await pilot.press("escape")
        await select(pilot, app, "DEMO-100")
        await pilot.press("N")
        await wait_for(pilot, lambda: editor(app) is not None)
        assert editor(app).border_title == "NEW · Task under epic DEMO-100"
        await pilot.press("escape")


def test_ac7_cli_context_line_and_assignee_default(capsys):
    """AC7 (CLI side): `jbench context DEMO` prints the shell line; `add` assigns `me` by default."""
    f = fake()
    assert main(["context", "DEMO"], mkctx(f)) == 0
    assert capsys.readouterr().out.strip() == "export JBENCH_CONTEXT=DEMO"
    assert main(["add", "-p", "DEMO", "X", "--json"], mkctx(f)) == 0
    assert json.loads(capsys.readouterr().out)["assignee"] == "me"
    assert next(c for c in f.calls if c[0] == "create_issue")[1]["assignee"] == {"accountId": ME}


async def test_ac7_assignee_rejection_offers_default_and_none_and_places_by_assignee():
    """AC7: Assignee: `me` default; rejection offers `default`/`none`; project default assignee
    -> card placed by actual assignee."""
    app, _, fake_, store = make(reject_assignee_me={"OPS"}, default_assignee={"OPS": OTHER})
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await submit(pilot, app, "add -p OPS Mine")
        await wait_for(pilot, lambda: len(app.screen_stack) > 1)
        assert "efault" in "".join(str(o.prompt) for o in app.screen.query("OptionList").first().options)
        await pilot.press("enter")  # use the project's default assignee
        await wait_for(pilot, lambda: "not on your board" in log_text(app))
        await settle(pilot)
        assert store.pending() == [] and "OPS-10" not in lane_text(app, "OPS")
        assert "assignee" not in creates(fake_)[-1][1]  # omitted: the project default applies


# -- AC8 ----------------------------------------------------------------------------------
def _required_field_app():
    pri = fm("priority", "Priority", schema_type="priority",
             allowed_values=[AllowedValue(id="1", name="High"), AllowedValue(id="2", name="Low")])
    return make(fields={("DEMO", TASK.id): [fm("customfield_10010", "Team name"), pri]})


async def test_ac8_missing_required_fields_one_dialog_summary_preserved():
    """AC8: Missing required single-select and text fields -> one dialog for both, summary
    preserved."""
    app, _, fake_, _ = _required_field_app()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await submit(pilot, app, 'add -p DEMO "Keep this summary"')
        await wait_for(pilot, lambda: isinstance(app.screen, FieldsScreen))
        await pilot.press(*"core", "tab", "enter", "down", "enter", "ctrl+s")
        await wait_for(pilot, lambda: creates(fake_))
        assert len(creates(fake_)) == 1
        f = creates(fake_)[0][1]
        assert f["summary"] == "Keep this summary" and f["customfield_10010"] == "core"
        assert f["priority"] == {"id": "1"}


async def test_ac8_unsupported_field_values_preserved_field_named_jira_path_offered():
    """AC8: unsupported field -> values preserved, field named, Jira path offered."""
    app, _, fake_, _ = make(fields={("DEMO", TASK.id): [fm("customfield_1", "Team", schema_type="team")]})
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await select(pilot, app, "DEMO-1")
        await pilot.press("n", *"Keep me", "enter")
        await wait_for(pilot, lambda: "open DEMO" in log_text(app))
        await settle(pilot)
        assert "(Team)" in log_text(app) and creates(fake_) == []
        assert board(app).drafts == {"lane:DEMO": "Keep me"}


async def test_ac8_repeated_rejection_stops_after_loop_guard():
    """AC8: repeated rejection stops after the loop guard."""
    app, _, fake_, _ = make(fields={("DEMO", TASK.id): [fm("customfield_2", "Approver note", required=False)]})

    async def always(fields, properties):
        fake_.calls.append(("create_issue", fields, properties))
        raise JbenchError(ExitCode.REJECTED, "rejected", "Jira rejected the request: Approver note is invalid",
                          field_errors={"customfield_2": "Approver note is invalid"})
    fake_.create_issue = always
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await submit(pilot, app, 'add -p DEMO "Loop"')
        await wait_for(pilot, lambda: isinstance(app.screen, FieldsScreen))
        await pilot.press(*"x", "enter")
        await wait_for(pilot, lambda: not app.query_one(Console).busy and not isinstance(app.screen, FieldsScreen))
        assert len(creates(fake_)) == 2 and "Approver note is invalid" in log_text(app)
        await settle(pilot)
        assert not isinstance(app.screen, FieldsScreen) and len(creates(fake_)) == 2


async def test_ac8_permission_error_visible_input_preserved():
    """AC8: Permission error -> visible, input preserved."""
    app, _, fake_, _ = make()
    fake_.fail_next("create_issue", JbenchError(ExitCode.PERMISSION, "permission_denied",
                                                "You do not have permission to create issues in DEMO"))
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await select(pilot, app, "DEMO-1")
        await pilot.press("n", *"Keep me", "enter")
        await wait_for(pilot, lambda: "permission" in log_text(app))
        await wait_for(pilot, lambda: editor(app) is not None)
        assert editor(app).value == "Keep me"


# -- AC9 ----------------------------------------------------------------------------------
def _reconcile_fast(monkeypatch):
    from jbench.services import reconcile
    monkeypatch.setattr(reconcile, "DELAYS", (0,))


def _op() -> str:
    return log().unresolved()[0].op


def test_ac9_a_marker_present_exact_match_no_duplicate(capsys, monkeypatch):
    """AC9 (a): server-side created, marker present -> exact match, no duplicate."""
    _reconcile_fast(monkeypatch)
    f = fake()
    f.create_outcome = "lost_after_create"
    assert main(["add", "-p", "DEMO", "Investigate timeout"], mkctx(f)) == 10
    op = _op()
    assert main(["reconcile", op, "--json"], mkctx(f)) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["state"] == "confirmed" and out["key"] == "DEMO-6"
    assert len(f.created) == 1 and len(creates(f)) == 1 and log().unresolved() == []


def test_ac9_b_preexisting_same_summary_not_confirmed(capsys, monkeypatch):
    """AC9 (b): pre-existing issue with identical summary from 30 s earlier -> not confirmed
    (different/no marker)."""
    _reconcile_fast(monkeypatch)
    f = fake()
    f.issues.append(mk(7, "Investigate timeout", assignee=ME, creator=ME).model_copy(
        update={"created": f.now - timedelta(seconds=30)}))
    log().append("0123456789ABC", "create", "sent", project="DEMO", type="Task", parent="-",
                 assignee="me", summary="Investigate timeout")
    before = len(creates(f))
    assert main(["reconcile", "0123456789ABC", "--json"], mkctx(f), stdin_tty=False) == 10
    err = json.loads(capsys.readouterr().err)["error"]
    assert err["candidates"] == ["DEMO-7"]  # offered as a candidate only
    assert log().operations()["0123456789ABC"].state == "sent" and len(creates(f)) == before


async def test_ac9_c_no_marker_support_multiple_candidates_user_decides(capsys, monkeypatch):
    """AC9 (c): marker unsupported, multiple candidates -> shown, user decides."""
    _reconcile_fast(monkeypatch)
    app, ctx, fake_, _ = make(properties_supported=False)
    for n, ago in ((7, 5), (8, 20)):
        fake_.issues.append(mk(n, "Investigate timeout" if n == 8 else "Something else", assignee=ME,
                               creator=ME).model_copy(
            update={"created": fake_.now - timedelta(seconds=ago)}))
    ctx.actionlog().append("0123456789ABC", "create", "sent", project="DEMO", type="Task", parent="-",
                           assignee="me", summary="Investigate timeout")
    assert await asyncio.to_thread(main, ["reconcile", "0123456789ABC", "--json"], mkctx(fake_), stdin_tty=False) == 10
    assert len(json.loads(capsys.readouterr().err)["error"]["candidates"]) == 2
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await submit(pilot, app, "reconcile 0123456789ABC")
        await wait_for(pilot, lambda: len(app.screen_stack) > 1)
        await pilot.press("enter")  # the user picks the first candidate
        await wait_for(pilot, lambda: not app.query_one(Console).busy)
        assert ctx.actionlog().unresolved() == [] and creates(fake_) == []


async def test_ac9_d_nothing_created_stays_unknown_create_again_explicit(monkeypatch):
    """AC9 (d): nothing created -> stays `unknown`, explicit "create again" required."""
    _reconcile_fast(monkeypatch)
    app, ctx, fake_, _ = make()
    op = "0123456789ABC"
    ctx.actionlog().append(op, "create", "sent", project="DEMO", type="Task", parent="-",
                           assignee="me", summary="Draft rollback steps")
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await submit(pilot, app, f"reconcile {op}")
        await wait_for(pilot, lambda: len(app.screen_stack) > 1)
        await pilot.press("down", "enter")  # decide later
        await wait_for(pilot, lambda: not app.query_one(Console).busy)
        assert [r.op for r in ctx.actionlog().unresolved()] == [op] and creates(fake_) == []
        await submit(pilot, app, f"reconcile {op}")
        await wait_for(pilot, lambda: len(app.screen_stack) > 1)
        await pilot.press("enter")  # create it again
        await wait_for(pilot, lambda: creates(fake_))
        await wait_for(pilot, lambda: not app.query_one(Console).busy)
        assert len(creates(fake_)) == 1 and ctx.actionlog().operations()[op].state == "abandoned"


async def test_ac9_e_killed_after_sent_surfaces_on_next_start(capsys):
    """AC9 (e): process killed after `sent` -> next start surfaces the op."""
    app, ctx, fake_, _ = make()
    ctx.actionlog().append("0123456789ABC", "create", "sent", project="DEMO", type="Task", parent="-",
                           assignee="me", summary="Lost")
    assert await asyncio.to_thread(main, ["log", "pending", "--json"], mkctx(fake_)) == 0
    assert [(o["op"], o["state"]) for o in json.loads(capsys.readouterr().out)["ops"]] == [
        ("0123456789ABC", "unknown")]
    async with app.run_test(size=(120, 40)) as pilot:  # the next start of the workspace
        await settle(pilot)
        await wait_for(pilot, lambda: "1 operation has an unknown outcome" in log_text(app))
        await wait_for(pilot, lambda: "? outcome unknown" in lane_text(app, "DEMO"))


def test_ac9_f_acked_then_failed_retrieval_no_resubmit(capsys):
    """AC9 (f): acknowledged create followed by failed retrieval -> `acked`, no resubmit offered."""
    f = fake()
    f.fail_next("get_issue", JbenchError(ExitCode.NETWORK, "network", "could not connect"))
    assert main(["add", "-p", "DEMO", "Acked one", "--json"], mkctx(f)) == 12
    assert "DEMO-6" in capsys.readouterr().out
    (op,) = log().operations().values()
    assert (op.state, op.fields["key"]) == ("acked", "DEMO-6")
    assert len(creates(f)) == 1
    assert main(["reconcile", op.op], mkctx(f)) == 0  # retries retrieval only
    assert "create it again" not in capsys.readouterr().out.lower()
    assert len(creates(f)) == 1 and log().operations()[op.op].state == "confirmed"
