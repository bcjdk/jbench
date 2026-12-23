"""Slice 4c / Task 5: Enter on a `?` card shows what you entered (this session), or the log's ids."""
import asyncio
import dataclasses

import pytest

from jbench.store import PendingOp
from jbench.tui.board import Board
from jbench.tui.board_model import Selection
from jbench.tui.preview import PendingPreviewScreen, PreviewScreen
from tests.tui.test_app_layout import settle
from tests.tui.test_board_render import wait_for, wait_for_screen
from tests.tui.test_capture_detach import select_demo1, submit
from tests.tui.test_capture_fields import board, log_text, make
from tests.tui.test_capture_recovery import _echo_off, keep, outcome_seam, shown

SIZES = pytest.mark.parametrize("size", [(120, 40), (80, 24)], ids=["120x40", "80x24"])


def on_screen(app) -> str:
    """Everything visible on the top screen, row by row."""
    return "\n".join(s.text for s in app.screen._compositor.render_strips())


def preview_head(app) -> str:
    return app.screen.query_one("#pending-head").render().plain


async def real_unknown(pilot, app):
    """A real create whose outcome is unknown: the `?` card, a kept snapshot, a `sent` log line."""
    await submit(pilot, app, stub=False)
    b = board(app)
    await wait_for(pilot, lambda: b._kept and not b._submitted)
    (op,) = b._kept
    return b, op


async def open_pending(pilot, app):
    await select_demo1(pilot, app)
    await pilot.press("up")  # the `?` card sits above DEMO-1
    assert board(app).selected_pending() is not None
    await pilot.press("enter")
    await wait_for_screen(pilot, app, PendingPreviewScreen)
    await settle(pilot)


def lost(fake):
    fake.create_outcome = "lost_after_create"


@SIZES
async def test_preview_on_pending_shows_snapshot(size):
    app, _ctx, fake, _store = make()
    lost(fake)
    async with app.run_test(size=size) as pilot:
        await settle(pilot)
        _b, op = await real_unknown(pilot, app)
        await open_pending(pilot, app)
        text = on_screen(app)
        assert "What you entered (this session)" in text and f"op {op}" in text
        assert "DEMO" in text and "Task" in text and "summary: First" in text
        assert "Region: North, South" in text


@SIZES
async def test_preview_after_restart_shows_log_ids(size):
    app, ctx, fake, _store = make()
    lost(fake)
    async with app.run_test(size=size) as pilot:
        await settle(pilot)
        b, op = await real_unknown(pilot, app)
        ids = ctx.actionlog().operations()[op].fields["fields"]
        b._kept.clear()  # what a restart leaves: the card and the log, not the snapshot
        await open_pending(pilot, app)
        text = on_screen(app)
        assert "From the action log" in text and "What you entered" not in text
        assert "summary: First" in text and f"fields: {ids}" in text
        assert "North" not in text and "South" not in text and "Region:" not in text


@SIZES
async def test_preview_before_outcome(size, monkeypatch):
    gate = outcome_seam(monkeypatch)
    app, _ctx, fake, store = make()
    lost(fake)
    try:
        async with app.run_test(size=size) as pilot:
            await settle(pilot)
            await submit(pilot, app, stub=False)
            b = board(app)
            await asyncio.wait_for(gate.reached.wait(), 5)
            await wait_for(pilot, lambda: [p.state for p in store.pending()] == ["unknown"])
            assert b._kept == {}
            await open_pending(pilot, app)
            text = on_screen(app)
            assert "From the action log" in text and "summary: First" in text
            assert "North" not in text and "What you entered" not in text
            await pilot.press("escape")
            await wait_for(pilot, lambda: not isinstance(app.screen, PendingPreviewScreen))
            gate.release.set()
            await wait_for(pilot, lambda: b._kept and not b._submitted)
            await settle(pilot)
            await pilot.press("enter")
            await wait_for_screen(pilot, app, PendingPreviewScreen)
            await settle(pilot)
            assert "What you entered (this session)" in on_screen(app)
    finally:
        gate.release.set()


@SIZES
async def test_preview_escapes_and_keeps_paragraphs(size):
    app, _ctx, fake, _store = make()
    lost(fake)
    async with app.run_test(size=size) as pilot:
        await settle(pilot)
        b, op = await real_unknown(pilot, app)
        evil = "[bold red]x[/] \x1b[31mred\u202eevil\n\nalpha\n\nbeta"
        b._kept[op] = dataclasses.replace(b._kept[op], summary=evil)
        await open_pending(pilot, app)
        text = on_screen(app)
        assert "[bold red]x[/]" in text
        assert "\\x1b[31mred\\u202eevil" in text and "\x1b" not in text and "\u202e" not in text
        assert "(control characters shown escaped)" in text
        body = app.screen.query_one("#pending-body").region
        strips = app.screen._compositor.render_strips()
        rows = [s.text[body.x:body.right].strip() for s in strips[body.y:body.bottom]]
        a = rows.index("alpha")
        assert rows[a + 1] == "" and rows[a + 2] == "beta"  # a blank line between paragraphs


@SIZES
async def test_preview_two_equal_summaries_by_op(size):
    app, _ctx, _fake, store = make()
    async with app.run_test(size=size) as pilot:
        await settle(pilot)
        b, _ = await keep(pilot, app, op="opA", text="Same")
        await keep(pilot, app, op="opB", text="Same")
        b._kept["opB"] = dataclasses.replace(b._kept["opB"], fields={})
        for op in ("opA", "opB"):
            store.set_pending(PendingOp(op=op, project_key="DEMO", summary="Same",
                                        parent_key=None, state="unknown"))
        await settle(pilot)
        li = next(i for i, la in enumerate(b._lanes) if la.project.key == "DEMO")
        for op, has_region in (("opB", False), ("opA", True)):
            pi = next(i for i, p in enumerate(b._lanes[li].pending) if p.op == op)
            b.focus()
            b._select(Selection(li, 0, 0, pending=pi))
            await settle(pilot)
            await pilot.press("enter")
            await wait_for_screen(pilot, app, PendingPreviewScreen)
            await settle(pilot)
            text = on_screen(app)
            assert f"op {op}" in text and ("Region: North, South" in text) is has_region
            other = "opA" if op == "opB" else "opB"
            assert f"op {other}" not in text
            await pilot.press("escape")
            await wait_for(pilot, lambda: not isinstance(app.screen, PendingPreviewScreen))


@SIZES
async def test_preview_long_value_scrolls(size):
    app, _ctx, fake, _store = make()
    lost(fake)
    async with app.run_test(size=size) as pilot:
        await settle(pilot)
        b, op = await real_unknown(pilot, app)
        long = "\n\n".join(f"paragraph {n} " + "word " * 40 for n in range(24)) + "THE END"
        b._kept[op] = dataclasses.replace(b._kept[op], summary=long)
        await open_pending(pilot, app)
        assert "paragraph 0" in on_screen(app) and "THE END" not in on_screen(app)
        await pilot.press("pagedown")
        await settle(pilot)
        assert "paragraph 0" not in on_screen(app)
        await pilot.press("end")
        await settle(pilot)
        text = on_screen(app)
        assert "THE END" in text and "Region: North, South" in text


@SIZES
async def test_preview_escape_returns_focus_no_links(size):
    app, _ctx, fake, _store = make()
    lost(fake)
    async with app.run_test(size=size) as pilot:
        await settle(pilot)
        b, _op = await real_unknown(pilot, app)
        await open_pending(pilot, app)
        screen = app.screen
        assert screen.body.spans == [] and not hasattr(screen, "open_ref")
        await pilot.press("escape")
        await wait_for(pilot, lambda: not isinstance(app.screen, PendingPreviewScreen))
        await settle(pilot)
        assert app.focused is b


@SIZES
async def test_preview_with_echo_off(size):
    app, _ctx, fake, _store = make(cfg=_echo_off())
    lost(fake)
    async with app.run_test(size=size) as pilot:
        await settle(pilot)
        await real_unknown(pilot, app)
        await open_pending(pilot, app)
        assert shown(on_screen(app))
        assert "What you entered" not in log_text(app)  # the preview is not a console note


@SIZES
async def test_preview_issue_card_unchanged(size):
    app, *_ = make()
    async with app.run_test(size=size) as pilot:
        await settle(pilot)
        await select_demo1(pilot, app)
        await pilot.press("enter")
        await wait_for_screen(pilot, app, PreviewScreen)
        assert not isinstance(app.screen, PendingPreviewScreen)
        assert isinstance(board(app), Board)
