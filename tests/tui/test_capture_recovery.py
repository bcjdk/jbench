"""Slice 4c / Task 4: reconcile settles kept submissions; `x` prints what you entered; notes."""
import asyncio
import dataclasses
import itertools

import pytest
from textual.widgets import OptionList

from jbench.errors import ExitCode, JbenchError
from jbench.executor import Executor
from jbench.outcome import CreateReport, ExecReport, ReconcileReport
from jbench.requests import AddRequest
from jbench.services import capture
from jbench.tui.board import Board
from jbench.tui.console import Console, Execution
from jbench.tui.tui_ui import PromptScreen
from tests.cli.test_fields_command import fm
from tests.tui.test_app_layout import settle
from tests.tui.test_board_render import wait_for, wait_for_screen
from tests.tui.test_capture_detach import select_demo1, submit
from tests.tui.test_capture_fields import (
    add_field,
    board,
    creates,
    editor,
    log_text,
    make,
    open_card,
    set_region,
    set_text,
)
from tests.tui.test_console_history import disk

_ids = itertools.count(5000)
UNKNOWN = JbenchError(ExitCode.UNKNOWN_OUTCOME, "unknown_outcome", "?")
HEAD = "DEMO · Task · op opA"
SECRET = "zq-unique-7731"  # a distinctive synthetic field value: must never reach a file


def unknown_report(op: str = "opA") -> ExecReport:
    cr = CreateReport()
    cr.sent(op)
    cr.unknown(op)
    return ExecReport(create=cr)


def rexec(op: str, kind, new_op=None, new_key=None, typed: bool = False) -> Execution:
    rep = ExecReport(reconcile=ReconcileReport(op, kind, new_op, new_key))
    return Execution(next(_ids), f"reconcile {op}", typed, rep)


async def keep(pilot, app, op="opA", kind="lane", text="First", region=True):
    """A submission whose outcome came back unknown: its snapshot is kept under `op`."""
    board(app).run_line = app._run_from_board  # a second keep needs the real `fields` request
    draft, stub = await submit(pilot, app, kind, text, region)
    b = board(app)
    ex = stub.sent[-1]
    ex.report = unknown_report(op)
    b.write_done(ex, None, UNKNOWN)
    assert op in b._kept
    return b, draft


def raw(app) -> str:
    return "\n".join(s.text for s in app.query_one("#console-output").lines)


async def reconciled(pilot, app, b, rex):
    """What the settlement added to the console (the form's own `fields` output excluded)."""
    mark = len(raw(app))
    b.write_done(rex, None, None)
    await settle(pilot)
    return raw(app)[mark:].replace(" \n", " ")


def shown(text: str) -> bool:
    return "summary: First" in text and "Region: North, South" in text


# -- the table, one row per test ----------------------------------------------------------
async def test_reconcile_found_drops():
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        b, _ = await keep(pilot, app)
        text = await reconciled(pilot, app, b, rexec("opA", "found", new_key="DEMO-101"))
        assert b._kept == {} and "summary: First" not in text and "what you entered" not in text


async def test_reconcile_unresolved_keeps():
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        b, _ = await keep(pilot, app)
        text = await reconciled(pilot, app, b, rexec("opA", "unresolved"))
        assert list(b._kept) == ["opA"] and "summary: First" not in text


async def test_reconcile_again_not_sent_keeps():
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        b, _ = await keep(pilot, app)
        text = await reconciled(pilot, app, b, rexec("opA", "again_not_sent"))
        assert list(b._kept) == ["opA"] and "summary: First" not in text


async def test_reconcile_again_created_notes_then_drops():
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        b, _ = await keep(pilot, app)
        text = await reconciled(pilot, app, b, rexec("opA", "again_created", "opB", "DEMO-101"))
        assert b._kept == {}
        assert f"not carried over automatically to DEMO-101 — {HEAD}, opB" in text and shown(text)


async def test_reconcile_again_uncertain_notes_once_at_a():
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        b, _ = await keep(pilot, app)
        text = await reconciled(pilot, app, b, rexec("opA", "again_uncertain", "opB"))
        assert b._kept == {} and shown(text)
        assert ("not carried over automatically (replacement opB: outcome unknown) — "
                "DEMO · Task · op opA, opB") in text
        assert text.count("summary: First") == 1


async def test_reconcile_again_rejected_notes():
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        b, _ = await keep(pilot, app)
        text = await reconciled(pilot, app, b, rexec("opA", "again_rejected", "opB"))
        assert b._kept == {} and shown(text)
        assert ("the replacement was rejected; nothing was created by that attempt — "
                f"what you entered — {HEAD}, opB") in text


async def test_reconcile_already_created_drops_silently():
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        b, _ = await keep(pilot, app)
        text = await reconciled(pilot, app, b, rexec("opA", "already_created"))
        assert b._kept == {} and "summary: First" not in text and "what you entered" not in text


async def test_reconcile_already_failed_notes():
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        b, _ = await keep(pilot, app)
        text = await reconciled(pilot, app, b, rexec("opA", "already_failed"))
        assert b._kept == {} and shown(text) and f"what you entered — {HEAD}" in text


async def test_reconcile_error_keeps():
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        b, _ = await keep(pilot, app)
        ex = rexec("opA", None)
        b.write_done(ex, None, JbenchError(ExitCode.NETWORK, "network", "down"))
        await settle(pilot)
        assert list(b._kept) == ["opA"] and "summary: First" not in log_text(app)


# -- a reconcile whose replacement failed after sending keeps the snapshot (real flow) -----
def _flaky_refetch(fake):
    orig, calls = fake.create_fields, []

    async def flaky(*a):
        calls.append(a)
        if len(calls) > 1:  # the refetch after Jira named a field
            raise JbenchError(ExitCode.NETWORK, "network", "down")
        return await orig(*a)

    fake.create_fields = flaky


def _unsupported_required(fake):
    fake.required_server_fields = {"DEMO": ["reporter"]}
    for key, specs in fake.field_meta.items():
        fake.field_meta[key] = [*specs, fm("reporter", "Reporter", required=False,
                                           schema_type="user")]


@pytest.mark.parametrize("how", [_flaky_refetch, _unsupported_required], ids=["metadata", "fields"])
async def test_again_rejected_then_follow_up_error_keeps(how, monkeypatch):
    monkeypatch.setattr("jbench.services.reconcile.DELAYS", (0,))
    app, _ctx, fake, _store = make()
    fake.create_outcome = "lost_before_create"
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await submit(pilot, app, stub=False)
        b = board(app)
        console = app.query_one(Console)
        await wait_for(pilot, lambda: b._kept and not b._submitted)
        (op,) = b._kept
        fake.required_server_fields = {"DEMO": ["customfield_9"]}
        how(fake)
        inp = app.query_one("#console-input")
        inp.value = f"reconcile {op}"
        inp.focus()
        await pilot.press("enter")
        await wait_for_screen(pilot, app, PromptScreen)
        app.screen.query_one(OptionList).highlighted = 0  # create it again
        await pilot.press("enter")
        await wait_for(pilot, lambda: not console.busy)
        await settle(pilot)
        assert list(b._kept) == [op] and "what you entered" not in log_text(app)
        assert "not carried over" not in log_text(app)


@pytest.mark.parametrize("kind", ["found", "unresolved", "again_not_sent", "again_created",
                                  "again_uncertain", "again_rejected", "already_created",
                                  "already_failed", None])
async def test_newer_draft_survives_every_reconcile_row(kind):
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        b, draft = await keep(pilot, app)
        b.drafts[draft] = "Newer"
        b.draft_fields[draft] = {"customfield_10010": "2"}
        b.draft_meta[draft] = b._kept["opA"].meta
        before = (dict(b.drafts), dict(b.draft_fields), dict(b.draft_meta))
        await reconciled(pilot, app, b, rexec("opA", kind, "opB", "DEMO-101"))
        assert (dict(b.drafts), dict(b.draft_fields), dict(b.draft_meta)) == before
        assert editor(app) is None


# -- typed reconcile is the same handler ----------------------------------------------------
async def test_typed_reconcile_same_as_r():
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        b, _ = await keep(pilot, app)
        text = await reconciled(pilot, app, b, rexec("opA", "again_created", "opB", "DEMO-101",
                                                     typed=True))
        assert b._kept == {} and "not carried over automatically to DEMO-101" in text


async def _typed(pilot, app, line):
    inp = app.query_one("#console-input")
    inp.value = line
    inp.focus()
    await pilot.press("enter")


@pytest.mark.parametrize("word", ["reconcile", '"reconcile"', "'reconcile'"])
async def test_quoted_reconcile_settles_like_plain(word, monkeypatch):
    """Routing follows the parsed command, not the raw first word (echo off: no echoed line)."""
    monkeypatch.setattr("jbench.services.reconcile.DELAYS", (0,))
    app, _ctx, fake, _store = make(cfg=_echo_off())
    fake.create_outcome = "lost_before_create"
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await submit(pilot, app, stub=False)
        b, console = board(app), app.query_one(Console)
        await wait_for(pilot, lambda: b._kept and not b._submitted)
        (op,) = b._kept
        fake.create_outcome = "ok"
        await _typed(pilot, app, f"{word} {op}")
        await wait_for_screen(pilot, app, PromptScreen)
        app.screen.query_one(OptionList).highlighted = 0
        await pilot.press("enter")
        await wait_for(pilot, lambda: not b._kept and not console.busy)
        await settle(pilot)
        text = log_text(app)
        assert text.count("not carried over automatically to DEMO-") == 1 and shown(text)
        assert b._kept == {} and b._early == {}


async def test_quoted_add_runs_and_leaves_the_board_alone():
    app, _ctx, fake, _store = make(cfg=_echo_off())
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await _typed(pilot, app, '"add" -p DEMO -- Quoted')
        console, b = app.query_one(Console), board(app)
        await wait_for(pilot, lambda: creates(fake) and not console.busy)
        await settle(pilot)
        assert len(creates(fake)) == 1 and b._kept == {} and b._submitted == {} and b.drafts == {}


async def test_malformed_line_never_crashes_routing():
    app, *_ = make(cfg=_echo_off())
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await _typed(pilot, app, 'add "unbalanced')
        console = app.query_one(Console)
        await wait_for(pilot, lambda: "unbalanced quotes" in log_text(app) and not console.busy)
        assert board(app)._kept == {}


async def test_typed_reconcile_after_x():
    app, _ctx, fake, store = make()
    fake.create_outcome = "lost_after_create"
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await submit(pilot, app, stub=False)
        b = board(app)
        await wait_for(pilot, lambda: b._kept and not b._submitted)
        (op,) = b._kept
        await select_demo1(pilot, app)
        await pilot.press("up", "x")
        await wait_for(pilot, lambda: store.pending() == [])
        assert op in b._dismissed
        text = await reconciled(pilot, app, b, rexec(op, "found", new_key="DEMO-101", typed=True))
        assert b._kept == {} and "what you entered" not in text  # `x` printed it; nothing more
        assert log_text(app).count("what you entered") == 1


async def test_typed_reconcile_of_unknown_op_does_nothing():
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        b, _ = await keep(pilot, app)
        text = await reconciled(pilot, app, b, rexec("opZ", "found", typed=True))
        assert list(b._kept) == ["opA"] and b._early == {} and text == ""
        text = await reconciled(pilot, app, b, rexec("opZ", "again_created", "opB", "DEMO-1"))
        assert list(b._kept) == ["opA"] and b._early == {} and text == ""


# -- `x` ---------------------------------------------------------------------------------------
async def test_x_prints_snapshot_then_hides():
    app, _ctx, fake, store = make()
    fake.create_outcome = "lost_after_create"
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await submit(pilot, app, stub=False)
        b = board(app)
        await wait_for(pilot, lambda: b._kept and not b._submitted)
        (op,) = b._kept
        await select_demo1(pilot, app)
        await pilot.press("up", "x")
        await wait_for(pilot, lambda: store.pending() == [])
        await settle(pilot)
        text = log_text(app)
        assert f"what you entered — DEMO · Task · op {op}" in text and shown(text)
        assert text.count("what you entered") == 1 and op in b._kept and op in b._dismissed


class Gate:
    def __init__(self):
        self.reached, self.release = asyncio.Event(), asyncio.Event()


def outcome_seam(monkeypatch) -> Gate:
    """`capture._outcome` waits for the test after the `?` card was set to unknown."""
    gate, orig = Gate(), capture._outcome

    async def held(*a, **kw):
        gate.reached.set()
        await gate.release.wait()
        return await orig(*a, **kw)

    monkeypatch.setattr(capture, "_outcome", held)
    return gate


def completion_seam(monkeypatch) -> Gate:
    """The first `add` returns (or raises) only after the test says so, once the service is done
    and the write lock released; a cancellation meanwhile wins."""
    gate, orig, used = Gate(), Executor.run, []

    async def run(self, req, ui):
        if used or not isinstance(req, AddRequest):
            return await orig(self, req, ui)
        used.append(1)
        res = exc = None
        try:
            res = await orig(self, req, ui)
        except Exception as e:  # noqa: BLE001
            exc = e
        gate.reached.set()
        cancelled = False
        while not gate.release.is_set():
            try:
                await gate.release.wait()
            except asyncio.CancelledError:
                cancelled = True
        if cancelled:
            raise asyncio.CancelledError
        if exc is not None:
            raise exc
        return res

    monkeypatch.setattr(Executor, "run", run)
    return gate


def count_completions(monkeypatch) -> list[str]:
    calls, orig = [], Board.write_done

    def wd(self, execution, result, error):
        calls.append(execution.line.split()[0])
        return orig(self, execution, result, error)

    monkeypatch.setattr(Board, "write_done", wd)
    return calls


async def test_x_before_outcome_still_reaches_snapshot(monkeypatch):
    gate = outcome_seam(monkeypatch)
    app, _ctx, fake, store = make()
    fake.create_outcome = "lost_after_create"
    try:
        async with app.run_test(size=(120, 40)) as pilot:
            await settle(pilot)
            await submit(pilot, app, stub=False)
            b = board(app)
            await asyncio.wait_for(gate.reached.wait(), 5)
            await wait_for(pilot, lambda: [p.state for p in store.pending()] == ["unknown"])
            (op,) = [p.op for p in store.pending()]
            await select_demo1(pilot, app)
            await pilot.press("up", "x")
            await wait_for(pilot, lambda: store.pending() == [])
            assert b._kept == {} and op in b._dismissed
            assert "what you entered" not in log_text(app)
            gate.release.set()
            await wait_for(pilot, lambda: b._kept and not b._submitted)
            await settle(pilot)
            text = log_text(app)
            assert text.count("what you entered") == 1 and f"op {op}" in text and shown(text)
    finally:
        gate.release.set()


async def _type_reconcile(pilot, app, op):
    inp = app.query_one("#console-input")
    inp.value = f"reconcile {op}"
    inp.focus()
    await pilot.press("enter")


async def _scenario(monkeypatch, again: bool, dismiss: bool, second=None):
    monkeypatch.setattr("jbench.services.reconcile.DELAYS", (0,))
    gate = completion_seam(monkeypatch)
    calls = count_completions(monkeypatch)
    app, ctx, fake, store = make()
    fake.create_outcome = "lost_before_create" if again else "lost_after_create"
    try:
        async with app.run_test(size=(120, 40)) as pilot:
            await settle(pilot)
            await submit(pilot, app, stub=False)
            b, console = board(app), app.query_one(Console)
            await asyncio.wait_for(gate.reached.wait(), 5)
            await wait_for(pilot, lambda: [p.state for p in store.pending()] == ["unknown"])
            (op,) = [p.op for p in store.pending()]
            console.cancel()
            await wait_for(pilot, lambda: not console.busy)
            if dismiss:
                await select_demo1(pilot, app)
                await pilot.press("up", "x")
                await wait_for(pilot, lambda: store.pending() == [])
            await _type_reconcile(pilot, app, op)
            if again:
                await wait_for_screen(pilot, app, PromptScreen)
                app.screen.query_one(OptionList).highlighted = 0
                await pilot.press("enter")
            await wait_for(pilot, lambda: calls == ["reconcile"])
            await wait_for(pilot, lambda: not console.busy)
            assert calls == ["reconcile"] and not b._kept and op in b._early
            if second is not None:
                await second(pilot, app, ctx, console, calls)
            n = len(calls)
            gate.release.set()
            await wait_for(pilot, lambda: len(calls) == n + 1)
            await settle(pilot)
            assert calls[-1] == "add" and calls.count("add") == 1
            assert b._kept == {} and b._submitted == {} and b._early == {}
            return log_text(app)
    finally:
        gate.release.set()


@pytest.mark.parametrize("again", [False, True], ids=["found", "create_again"])
async def test_cancelled_create_then_reconcile_settles_before_outcome(monkeypatch, again):
    text = await _scenario(monkeypatch, again, dismiss=False)
    assert text.count("not carried over automatically to DEMO-") == (1 if again else 0)
    assert "what you entered" not in text


async def test_early_found_then_failed_reconcile_stays_settled(monkeypatch):
    async def second(pilot, app, ctx, console, calls):
        def broken():
            raise JbenchError(ExitCode.INTERNAL, "internal", "action log unreadable")

        monkeypatch.setattr(ctx, "actionlog", broken)
        (op,) = board(app)._early
        await _type_reconcile(pilot, app, op)
        await wait_for(pilot, lambda: calls == ["reconcile", "reconcile"])
        await wait_for(pilot, lambda: not console.busy)
        assert board(app)._early[op].kind == "found"

    text = await _scenario(monkeypatch, False, dismiss=False, second=second)
    assert "summary: First" not in text and "what you entered" not in text


async def test_dismissed_then_early_found_prints_nothing(monkeypatch):
    text = await _scenario(monkeypatch, False, dismiss=True)
    assert "summary: First" not in text and "what you entered" not in text


async def test_dismissed_then_early_create_again_prints_once(monkeypatch):
    text = await _scenario(monkeypatch, True, dismiss=True)
    assert text.count("not carried over automatically to DEMO-") == 1
    assert text.count("summary: First") == 1 and "what you entered" not in text


# -- early results: a drop is final, a keep is replaceable ----------------------------------
async def _early_board(pilot, app, ops=("opA",)):
    _draft, stub = await submit(pilot, app)
    b = board(app)
    ex = stub.sent[0]
    ex.report = unknown_report(ops[0])
    return b, ex


async def test_early_keep_result_replaced_by_later_drop():
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        b, ex = await _early_board(pilot, app)
        b.write_done(rexec("opA", "unresolved"), None, None)
        assert b._early["opA"].kind == "unresolved"
        b.write_done(rexec("opA", "found", new_key="DEMO-9"), None, None)
        assert b._early["opA"].kind == "found"
        b.write_done(rexec("opA", "unresolved"), None, None)  # a drop is final
        assert b._early["opA"].kind == "found"
        b.write_done(ex, None, UNKNOWN)
        await settle(pilot)
        assert b._kept == {} and b._early == {} and "summary: First" not in log_text(app)


async def test_early_keep_alone_keeps_the_snapshot():
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        b, ex = await _early_board(pilot, app)
        b.write_done(rexec("opA", "again_not_sent"), None, None)
        b.write_done(ex, None, UNKNOWN)
        assert list(b._kept) == ["opA"] and b._early == {}


async def test_early_found_match_is_by_attempts_not_summary():
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        b, _ex = await _early_board(pilot, app)
        b.write_done(rexec("opOther", "found"), None, None)
        assert b._early == {}


# -- notes ------------------------------------------------------------------------------------
async def test_returned_note_without_ops_has_no_op_label():
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        _draft, stub = await submit(pilot, app)
        b = board(app)
        snap = b._submitted[stub.sent[0].id][1]
        mark = len(raw(app))
        b._returned(snap, ())
        await settle(pilot)
        text = raw(app)[mark:]
        assert "not restored — this card has a newer draft — DEMO · Task" in text
        assert " · op" not in text and shown(text)
        b._returned(snap, ("opA", "opB"))
        await settle(pilot)
        assert "this card has a newer draft — DEMO · Task · op opA, opB" in raw(app)


async def test_notes_identify_by_op():
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        b, _ = await keep(pilot, app, op="opA", text="Same")
        await keep(pilot, app, op="opB", text="Same")
        assert set(b._kept) == {"opA", "opB"}
        text = await reconciled(pilot, app, b, rexec("opB", "already_failed"))
        assert "what you entered — DEMO · Task · op opB" in text and "op opA" not in text
        assert list(b._kept) == ["opA"]


async def test_note_long_multiparagraph_value():
    app, *_ = make()
    async with app.run_test(size=(80, 40)) as pilot:
        await settle(pilot)
        long = "\n\n".join(f"paragraph {n} " + "word " * 40 for n in range(5)) + "THE END"
        b, _ = await keep(pilot, app)  # an editor takes one line: set the value directly
        b._kept["opA"] = dataclasses.replace(b._kept["opA"], summary=long)
        mark = len(raw(app))
        text = await reconciled(pilot, app, b, rexec("opA", "already_failed"))
        lines = raw(app)[mark:].split("\n")
        assert "" in lines[3:-2]  # a blank line between paragraphs survives
        assert "paragraph 0" in text and "paragraph 4" in text and text.rstrip().endswith("THE END\nRegion: North, South")


async def test_note_shown_with_echo_off():
    app, *_ = make(cfg=_echo_off())
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        b, _ = await keep(pilot, app)
        text = await reconciled(pilot, app, b, rexec("opA", "already_failed"))
        assert "what you entered" in text and shown(text)


def _echo_off():
    from tests.cli.test_read_commands import CFG
    return CFG.model_copy(update={"echo_commands": False})


async def test_note_markup_and_controls_literal():
    app, *_ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        evil = "[bold red]x[/] \x1b[31mred\u202eevil"
        b, _ = await keep(pilot, app)  # the editor would not take the controls: set them directly
        b._kept["opA"] = dataclasses.replace(b._kept["opA"], summary=evil)
        text = await reconciled(pilot, app, b, rexec("opA", "already_failed"))
        assert "[bold red]x[/]" in text
        assert "\\x1b[31mred\\u202eevil" in text and "\x1b" not in text and "\u202e" not in text
        assert text.rstrip().endswith("(control characters shown escaped)")


async def test_notes_never_persisted(tmp_path, monkeypatch):
    """A real unknown create, `x` (prints the note), then a typed reconcile: every file under
    `tmp_path` (the conftest redirects data, cache and config there) — action log, history, any
    cache — holds none of the note's text."""
    monkeypatch.setattr("jbench.services.reconcile.DELAYS", (0,))
    app, _ctx, fake, store = make()
    fake.create_outcome = "lost_after_create"
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await open_card(pilot, app, "DEMO-1", "n")
        await pilot.press(*"First")
        await add_field(pilot, app, "Region", set_region)
        await add_field(pilot, app, "Description", set_text(SECRET))  # a text-field value
        await pilot.press("enter")
        b = board(app)
        console = app.query_one(Console)
        await wait_for(pilot, lambda: b._kept and not b._submitted)
        (op,) = b._kept
        assert SECRET in b._kept[op].fields.values()
        await select_demo1(pilot, app)
        await pilot.press("up", "x")
        await wait_for(pilot, lambda: store.pending() == [])
        await _type_reconcile(pilot, app, op)
        await wait_for(pilot, lambda: not console.busy and "reconcile" in " ".join(disk()))
        await settle(pilot)
        text = log_text(app)
        assert "what you entered" in text and shown(text) and SECRET in text
        entries = app.query_one("#console-input").entries
        assert entries == [f"reconcile {op}"] and disk() == entries
    files = [p for p in tmp_path.rglob("*") if p.is_file()]
    by_name = {p.name: p.read_text() for p in files}
    # the files really exist and hold what they should (so the scan below cannot be vacuous);
    # this flow writes no cache file, any that did appear is scanned too
    assert op in by_name["actions.log"] and "summary" in by_name["actions.log"]
    assert f"reconcile {op}" in by_name["history"]
    note_only = (b"what you entered", b"summary: First", b"Region: North, South",
                 b"control characters shown escaped", SECRET.encode())
    for path in files:
        data = path.read_bytes()
        for needle in note_only:
            assert needle not in data, (path, needle)
