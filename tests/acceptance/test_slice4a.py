"""Slice 4a acceptance (AC10): status transitions. Public entry points only: CLI `main` and the
workspace driven by Pilot, against FakeJira with the default test workflow. Docstrings quote the
design §10 clause."""
import asyncio
import json

from rich.text import Text
from textual.widgets import OptionList

from jbench.actionlog import ActionLog
from jbench.cli.main import main
from jbench.config import identity_dir
from jbench.context import AppContext
from jbench.errors import ExitCode, JbenchError
from jbench.jira.fake import FakeJira
from jbench.store import BoardStore
from jbench.tui.app import JbenchApp
from jbench.tui.board import Board
from jbench.tui.board_model import reselect
from jbench.tui.console import Console, ConsoleInput
from jbench.tui.tui_ui import PromptScreen
from tests.cli.test_read_commands import CFG, mkctx
from tests.helpers import DEFAULT_WORKFLOW, DEMO, ME, mk
from tests.tui.test_app_layout import log_text, settle
from tests.tui.test_board_render import lane_text, wait_for, wait_for_screen


def issue(n=1, status="In Progress", category="indeterminate", summary="Task"):
    return mk(n, summary=summary, assignee=ME).model_copy(
        update={"status": status, "status_category": category})


def log() -> ActionLog:
    return ActionLog(identity_dir("data", CFG.identity) / "actions.log")


def cli_fake(*issues, **kw) -> FakeJira:
    return FakeJira(list(issues), [DEMO], workflow=DEFAULT_WORKFLOW, **kw)


def posts(fake):
    return [c for c in fake.calls if c[0] == "transition_issue"]


def make(issues, stale=()):
    """Workspace with cards in the store; `stale` are copies shown on the board instead."""
    shown = {s.key: s for s in stale}
    store = BoardStore()
    for i in issues:
        store.apply_issue(store.token(), shown.get(i.key, i))
    fake = FakeJira(list(issues), [DEMO], workflow=DEFAULT_WORKFLOW)
    ctx = AppContext.for_tests(fake, config=CFG)
    ctx.working_context = None
    app = JbenchApp(ctx, store, syncer_factory=lambda c, s: None)
    return app, ctx, fake, store


def board(app) -> Board:
    return app.query_one(Board)


async def select(pilot, app, key):
    b = board(app)
    b.focus()
    b._select(reselect(b._lanes, next(i.id for i in b.store.issues() if i.key == key)))
    await settle(pilot)


def picker_labels(app) -> list[str]:
    """Plain labels; every prompt must be a Text with no spans (never parsed as markup)."""
    ol = app.screen.query_one(OptionList)
    prompts = [ol.get_option_at_index(n).prompt for n in range(ol.option_count)]
    assert all(isinstance(p, Text) and not p.spans for p in prompts)
    return [p.plain for p in prompts]


def column(app, key, c):
    return [x.issue.key for la in board(app)._lanes if la.project.key == "DEMO"
            for x in la.visible(c)]


async def type_in_console(pilot, app, line):
    app.query_one(ConsoleInput).focus()
    await pilot.press(*line, "enter")


# -- AC10 ---------------------------------------------------------------------------------
async def test_ac10_only_available_transitions_offered(capsys):
    """AC10: Only Jira-available transitions offered."""
    app, _, fake, _ = make([issue(1, "In Progress"), issue(2, "To Do", "new")])
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await select(pilot, app, "DEMO-1")
        await pilot.press("s")
        await wait_for_screen(pilot, app, PromptScreen)
        assert picker_labels(app) == ["Resolve → Done (needs: Resolution)",
                                      "Close → Done", "Back to To Do → To Do"]
        await pilot.press("escape")
        await wait_for(pilot, lambda: not app.query_one(Console).busy)
        await select(pilot, app, "DEMO-2")
        await pilot.press("s")
        await wait_for_screen(pilot, app, PromptScreen)
        assert picker_labels(app) == ["Start → In Progress"]
        await pilot.press("escape")
        await wait_for(pilot, lambda: not app.query_one(Console).busy)
        assert posts(fake) == []
    f = cli_fake(issue(1, "In Progress"))
    assert await asyncio.to_thread(main, ["status", "DEMO-1", "--no-input"], mkctx(f), True, True) == 3
    err = capsys.readouterr().err
    assert "Resolve → Done" in err and "Close → Done" in err
    assert "Back to To Do → To Do" in err
    assert f.transitioned == [] and log().lines(10) == []


async def test_ac10_invalid_target_lists_valid_ones(capsys):
    """AC10: invalid target → error listing valid ones."""
    f = cli_fake(issue(1, "In Progress"))
    assert await asyncio.to_thread(main, ["status", "DEMO-1", "Archived", "--no-input"], mkctx(f), True, True) == 6
    err = capsys.readouterr().err
    assert "Archived" in err
    assert "Resolve → Done" in err and "Close → Done" in err and "Back to To Do → To Do" in err
    assert posts(f) == [] and log().lines(10) == []
    done = cli_fake(issue(3, "Done", "done"))
    assert await asyncio.to_thread(main, ["status", "DEMO-3", "In Progress", "--no-input"], mkctx(done), True, True) == 6
    err = capsys.readouterr().err
    assert "no transitions are available to you for DEMO-3" in err and "permission" in err
    assert await asyncio.to_thread(main, ["done", "DEMO-3", "--no-input"], mkctx(done), True, True) == 6
    # design note 2026-12-24: `done` on an already-Done issue is "already there" (exit 6), not "none available"
    assert "DEMO-3 is already Done (Done); nothing was changed" in capsys.readouterr().err
    assert posts(done) == [] and log().lines(10) == []

    app, _, fake, store = make([issue(1, "In Progress")])
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await type_in_console(pilot, app, "status DEMO-1 Archived")
        await wait_for(pilot, lambda: not app.query_one(Console).busy)
        await settle(pilot)
        text = log_text(app)
        assert "Archived" in text
        assert "Resolve → Done" in text and "Close → Done" in text
        assert "Back to To Do → To Do" in text
        assert posts(fake) == [] and store.get("1").status == "In Progress"
        assert "DEMO-1" in column(app, "DEMO-1", 1)


async def test_ac10_changed_in_jira_rejected_refreshed_reoffered(capsys):
    """AC10: changed-in-Jira → rejected, refresh, re-offer."""
    f = cli_fake(issue(1, "In Progress"))
    orig = f.transition_issue

    async def conflict(key, tid, fields):
        f.move(key, "In Review", "indeterminate")  # another user moved it before the POST
        f.fail_next("transition_issue", JbenchError(ExitCode.CONFLICT, "conflict", "stale"))
        return await orig(key, tid, fields)

    f.transition_issue = conflict
    assert await asyncio.to_thread(main, ["status", "DEMO-1", "Close", "--no-input"], mkctx(f), True, True) == 7
    err = capsys.readouterr().err
    assert "DEMO-1 changed in Jira (now In Review)" in err
    assert "Resolve → Done" in err and "Back to To Do → To Do" in err
    rows = [ActionLog.parse(ln) for ln in log().lines(10)]
    assert [(r["state"], r.get("reason")) for r in rows] == [
        ("sent", None), ("rejected", "conflict"), ("rejected", "conflict")]
    assert rows[-1]["status"] == "In Review"
    assert len(posts(f)) == 1 and f.transitioned == []

    log().clear(force=True)
    issues = [issue(1, "In Progress"), issue(2, "In Review")]
    stale = [issue(2, "In Progress")]
    app, _, fake, store = make(issues, stale=stale)
    orig = fake.transition_issue

    async def reoffer(key, tid, fields):
        if key == "DEMO-1" and not reoffer.done:
            reoffer.done = True
            fake.move(key, "In Review", "indeterminate")
            fake.fail_next("transition_issue", JbenchError(ExitCode.CONFLICT, "conflict", "stale"))
        return await orig(key, tid, fields)

    reoffer.done = False
    fake.transition_issue = reoffer
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await select(pilot, app, "DEMO-1")
        await pilot.press("s")
        await wait_for_screen(pilot, app, PromptScreen)
        assert picker_labels(app)[1] == "Close → Done"
        await pilot.press("down", "enter")  # Close: Jira says the issue changed in the meantime
        await wait_for(pilot, lambda: isinstance(app.screen, PromptScreen)
                       and picker_labels(app)[0].startswith("Resolve"))
        await wait_for_screen(pilot, app, PromptScreen)
        assert picker_labels(app) == ["Resolve → Done (needs: Resolution)",
                                      "Back to To Do → To Do"]
        assert store.get("1").status == "In Review"  # the card was refreshed
        await pilot.press("down", "enter")  # Back to To Do
        await wait_for(pilot, lambda: "DEMO-1" in column(app, "DEMO-1", 0))
        await wait_for(pilot, lambda: not app.query_one(Console).busy)
        await settle(pilot)
        assert "DEMO-1 changed in Jira: now In Review" in log_text(app)
        assert len(posts(fake)) == 2 and fake.transitioned == [("DEMO-1", "21", {})]
        # a card that was stale before the picker: note shown, picker built from fresh data
        await select(pilot, app, "DEMO-2")
        await pilot.press("s")
        await wait_for_screen(pilot, app, PromptScreen)
        assert picker_labels(app) == ["Resolve → Done (needs: Resolution)",
                                      "Back to To Do → To Do"]
        await pilot.press("down", "enter")
        await wait_for(pilot, lambda: "DEMO-2" in column(app, "DEMO-2", 0))
        await wait_for(pilot, lambda: not app.query_one(Console).busy)
        await settle(pilot)
        assert "DEMO-2 changed in Jira: now In Review" in log_text(app)


async def test_ac10_uncertain_observed():
    """AC10: an uncertain transition becomes `observed` when Jira already shows the change."""
    app, ctx, fake, _ = make([issue(1, "In Progress")])
    fake.transition_outcome = "lost_after"  # Close applied, response lost
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await type_in_console(pilot, app, "status DEMO-1 Close")
        await wait_for(pilot, lambda: not app.query_one(Console).busy)
        await wait_for(pilot, lambda: "? → Done" in lane_text(app, "DEMO"))
        assert "reconcile" in log_text(app)
        unresolved = ctx.actionlog().unresolved()
        assert len(unresolved) == 1
        op = unresolved[0].op
        assert len(posts(fake)) == 1
        await select(pilot, app, "DEMO-1")
        await pilot.press("r")
        await wait_for(pilot, lambda: column(app, "DEMO-1", 2) == ["DEMO-1"])
        await wait_for(pilot, lambda: "≈ Done" in lane_text(app, "DEMO"))
        await wait_for(pilot, lambda: not app.query_one(Console).busy)
        await settle(pilot)
        assert "is Done (observed" in log_text(app)
        assert ctx.actionlog().operations()[op].state == "observed"
        assert ctx.actionlog().unresolved() == []
        assert len(posts(fake)) == 1 and fake.transitioned == [("DEMO-1", "41", {})]


async def test_ac10_uncertain_still_unknown_never_auto_retried(capsys):
    """AC10: still at the from-status → stays `unknown` and is never retried automatically."""
    f = cli_fake(issue(1, "In Progress"))
    f.transition_outcome = "lost_before"
    assert await asyncio.to_thread(main, ["status", "DEMO-1", "Close", "--json"], mkctx(f)) == 10
    err = json.loads(capsys.readouterr().err)["error"]
    assert err["code"] == 10 and "jbench reconcile" in err["message"]
    op = err["op"]
    assert f.issues[0].status == "In Progress" and len(posts(f)) == 1
    assert await asyncio.to_thread(main, ["reconcile", op, "--no-input"], mkctx(f), True, True) == 10
    err_text = capsys.readouterr().err
    assert 'still in "In Progress"' in err_text and "jbench status DEMO-1" in err_text
    assert len(posts(f)) == 1 and f.transitioned == []
    rows = [ActionLog.parse(ln) for ln in log().lines(10)]
    assert [(r["op"], r["state"]) for r in rows] == [(op, "sent"), (op, "unknown")]

    app, ctx, fake, _ = make([issue(1, "In Progress")])
    async with app.run_test(size=(120, 40)) as pilot:  # next start: surfaced, nothing resent
        await settle(pilot)
        await wait_for(pilot, lambda: "1 operation has an unknown outcome" in log_text(app))
        await wait_for(pilot, lambda: "? → Done" in lane_text(app, "DEMO"))
        assert posts(fake) == []  # recovery and reconcile only read
        await select(pilot, app, "DEMO-1")
        await pilot.press("r")
        await wait_for_screen(pilot, app, PromptScreen)
        await pilot.press("down", "enter")  # Decide later: stays unknown, no new POST
        await wait_for(pilot, lambda: not app.query_one(Console).busy)
        await settle(pilot)
        assert "still in \"In Progress\"" in log_text(app)
        assert app.query_one(ConsoleInput).value == ""  # never offered again
        assert "? → Done" in lane_text(app, "DEMO")
        assert posts(fake) == [] and fake.transitioned == []
        assert ctx.actionlog().operations()[op].state == "unknown"
        await select(pilot, app, "DEMO-1")
        await pilot.press("r")
        await wait_for_screen(pilot, app, PromptScreen)
        await pilot.press("enter")  # choose from current transitions: a picker, still nothing sent
        await wait_for(pilot, lambda: isinstance(app.screen, PromptScreen)
                       and picker_labels(app)[0].startswith("Resolve"))
        await wait_for_screen(pilot, app, PromptScreen)
        await pilot.press("escape")
        await wait_for(pilot, lambda: not app.query_one(Console).busy)
        await settle(pilot)
        assert posts(fake) == [] and fake.transitioned == []
        assert ctx.actionlog().operations()[op].state == "unknown"
