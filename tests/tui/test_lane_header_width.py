"""Every lane header keeps its `[+]`: lanes render at the board's real content width,
including after a vertical scrollbar appears or the terminal is resized."""
import pytest
from rich.cells import cell_len

from jbench.models import Project
from jbench.tui.board import Board, Lane
from tests.tui.test_board_render import Host, iss, make_store, settle


def many(n_projects=5, per=6):
    out, n = [], 0
    for p in range(n_projects):
        proj = Project(id=str(100 + p), key=f"P{p}", name=f"Project number {p}")
        for _ in range(per):
            n += 1
            out.append(iss(n, project=proj, summary=f"card {n}"))
    return out


def screen_lines(app):
    return ["".join(seg.text for seg in strip).rstrip() for strip in app.screen._compositor.render_strips()]


def assert_plus_everywhere(app):
    """Each lane's header, as drawn on screen, ends with `[+]` on its own line."""
    shown = screen_lines(app)
    for la in app.query(Lane):
        if la.lane is None or not la.text.plain:
            continue
        key = la.lane.project.key
        head = la.text.plain.splitlines()[0]
        assert cell_len(head) <= la.content_region.width, (key, cell_len(head), la.content_region.width)
        y = la.region.y
        if 0 <= y < len(shown):
            assert shown[y].endswith("[+]"), (key, shown[y])


def feed(app, store, issues):
    for i in issues:
        store.apply_issue(store.token(), i)


@pytest.mark.parametrize("size", [(120, 40), (80, 24)])
@pytest.mark.parametrize("late", [False, True])
async def test_every_header_keeps_plus(size, late):
    store = make_store([] if late else many())
    app = Host(store)
    async with app.run_test(size=size) as pilot:
        await settle(pilot)
        if late:  # the scrollbar appears after the board first drew at the full width
            feed(app, store, many())
            await settle(pilot)
        board = app.query_one(Board)
        assert board.max_scroll_y > 0  # scrollbar present
        assert_plus_everywhere(app)
        await pilot.press("down", "down")
        await settle(pilot)
        assert_plus_everywhere(app)
        await pilot.resize_terminal(size[0] - 7, size[1])
        await settle(pilot)
        assert_plus_everywhere(app)
        await pilot.resize_terminal(*size)
        await settle(pilot)
        assert_plus_everywhere(app)
