import asyncio
import re

import pytest

from jbench.models import IssueRef, Project
from jbench.tui import board as board_mod
from jbench.tui.board import Board, Lane
from jbench.tui.board_model import ViewState
from tests.tui.test_board_render import (
    OPS,
    SIZE,
    Host,
    base_issues,
    iss,
    lane_text,
    lanes,
    make_store,
    settle,
    wait_for,
)

LINK_RE = re.compile(r"open_ref\('[A-Z][A-Z0-9_]+(-[0-9]+)?'\)")


def at(app, key, needle, nth=0):
    """Widget-relative (x, y) of the nth occurrence of `needle` in lane `key`."""
    hits = [(ln.index(needle), y) for y, ln in enumerate(lane_text(app, key).splitlines()) if needle in ln]
    return hits[nth]


async def click(pilot, app, key, needle, button=1, nth=0):
    await pilot.click(lanes(app)[key], offset=at(app, key, needle, nth), button=button)
    await settle(pilot)


def opens(app):
    return [m for m in app.msgs if m[0] == "open"]


async def test_click_key_opens_without_selecting():
    app = Host(make_store(base_issues()))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        board = app.query_one(Board)
        assert board.selected_issue().key == "DEMO-1"
        await click(pilot, app, "DEMO", "DEMO-2")
        assert app.msgs == [("open", "DEMO-2")]
        assert board.selected_issue().key == "DEMO-1"
        await click(pilot, app, "DEMO", "sub work")  # summary is a link too
        assert app.msgs[-1] == ("open", "DEMO-2") and board.selected_issue().key == "DEMO-1"


async def test_click_body_selects():
    app = Host(make_store(base_issues()))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        board = app.query_one(Board)
        await click(pilot, app, "DEMO", "│ sub work")  # left border of the DEMO-2 card
        assert board.selected_issue().key == "DEMO-2"
        assert "» DEMO-2" in lane_text(app, "DEMO")
        assert opens(app) == []


async def test_click_collapsed_header_selects_it():
    app = Host(make_store(base_issues()))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        board = app.query_one(Board)
        board.view = ViewState(collapsed=frozenset({"OPS"}))
        await settle(pilot)
        await click(pilot, app, "OPS", "▸")
        assert board.selection.lane == 1 and board.selection.row == -1
        assert "» OPS" in lane_text(app, "OPS") and opens(app) == []


async def test_click_more_line_expands_lane():
    app = Host(make_store([iss(n, age=n) for n in range(1, 7)]))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await click(pilot, app, "DEMO", "+3 more")
        assert "DEMO-6" in lane_text(app, "DEMO") and "more" not in lane_text(app, "DEMO")
        assert opens(app) == []


async def test_click_parent_reference_opens_parent():
    issues = base_issues() + [iss(9, project=OPS, summary="orphan", hierarchy_level=-1,
                                  parent=IssueRef(key="DEMO-99"))]
    app = Host(make_store(issues))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        board = app.query_one(Board)
        await click(pilot, app, "DEMO", "Sub-task of DEMO-123")
        assert opens(app) == [("open", "DEMO-123")]
        await click(pilot, app, "OPS", "Under DEMO-100")
        assert opens(app)[-1] == ("open", "DEMO-100")
        assert board.selected_issue().key == "DEMO-1"
        board.focus()
        await pilot.press("v")
        await settle(pilot)
        await click(pilot, app, "OPS", "↑DEMO-99")
        assert opens(app)[-1] == ("open", "DEMO-99")
        assert board.selected_issue().key == "DEMO-1"


async def test_click_lane_header_opens_project():
    app = Host(make_store(base_issues()))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        board = app.query_one(Board)
        await click(pilot, app, "OPS", "OPS")
        await click(pilot, app, "OPS", "Operations")
        assert opens(app) == [("open", "OPS"), ("open", "OPS")]
        assert board.selected_issue().key == "DEMO-1"


async def test_right_click_on_key_menu_not_browser():
    app = Host(make_store(base_issues()))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        board = app.query_one(Board)
        await click(pilot, app, "DEMO", "DEMO-2", button=3)
        assert app.msgs == [("menu", "2")]
        await click(pilot, app, "OPS", "Operations", button=3)  # header: no card, no link
        await click(pilot, app, "DEMO", "DEMO-2", button=2)  # middle: nothing at all
        assert app.msgs == [("menu", "2")]
        assert board.selected_issue().key == "DEMO-1"


async def test_invalid_key_has_no_click_action():
    bad_proj = Project(id="66", key="Bad Proj", name="bad project")
    evil = "DEMO-1');x('"
    issues = [iss(1).model_copy(update={"key": evil}),
              iss(2, summary="kid", hierarchy_level=-1, parent=IssueRef(key="demo-1")),
              iss(3, project=bad_proj, summary="in bad project")]
    app = Host(make_store(issues))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        actions = [s.style.meta["@click"] for la in app.query(Lane) for s in la.text.spans
                   if not isinstance(s.style, str) and "@click" in s.style.meta]
        assert actions and all(LINK_RE.fullmatch(a) for a in actions)
        assert "open_ref('DEMO-2')" in actions and "open_ref('DEMO')" in actions
        assert not any("demo-1" in a or "Bad" in a or "x(" in a for a in actions)
        await click(pilot, app, "DEMO", evil)
        await click(pilot, app, "DEMO", "Sub-task of demo-1")
        await click(pilot, app, "Bad Proj", "bad project")
        assert opens(app) == []
        lane = lanes(app)["DEMO"]
        lane.action_open_ref("DEMO-1');x('")
        lane.action_open_ref("demo-1")
        await settle(pilot)
        assert opens(app) == []
        lane.action_open_ref("DEMO-5")
        await settle(pilot)
        assert opens(app) == [("open", "DEMO-5")]


async def test_set_filter_debounced():
    app = Host(make_store(base_issues()))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        board = app.query_one(Board)
        board.set_filter("w")
        board.set_filter("web")
        await settle(pilot)
        assert sorted(lanes(app)) == ["DEMO", "OPS", "WEB"]  # not applied yet
        await wait_for(pilot, lambda: sorted(lanes(app)) == ["WEB"])
        assert board.view.filter_text == "web"


def big_store(n_issues=2000, n_projects=300):
    projects = [Project(id=str(100 + p), key=f"P{p:03d}", name=f"Project {p}") for p in range(n_projects)]
    cats = ("new", "indeterminate", "done")
    return make_store([iss(n, project=projects[n % n_projects], cat=cats[n % 3], age=n % 7)
                       for n in range(1, n_issues + 1)])


async def test_large_board_update_is_incremental(monkeypatch):
    store = big_store()
    app = Host(store)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        board = app.query_one(Board)
        assert len(lanes(app)) == 300
        # lanes far below the viewport are placeholders: correct height, nothing rendered
        last = lanes(app)["P299"]
        assert last.text.plain == "" and last.size.height > 1
        assert sum(la.text.plain == "" for la in app.query(Lane)) > 250

        calls = []
        real = board_mod.render_lane
        monkeypatch.setattr(board_mod, "render_lane", lambda lane, *a: calls.append(lane.project.key) or real(lane, *a))
        first = lanes(app)["P000"].lane.columns[0][0].issue
        store.apply_issue(store.token(), first.model_copy(update={"summary": "changed!"}))
        await settle(pilot)
        assert calls == ["P000"]
        assert "changed!" in lane_text(app, "P000")

        # scrolling near a placeholder renders it
        board.scroll_end(animate=False, immediate=True)
        await wait_for(pilot, lambda: lane_text(app, "P299") != "")
        assert "P299" in lane_text(app, "P299")


@pytest.mark.slow
async def test_board_large_dataset_navigation():
    async def body():
        app = Host(big_store())
        async with app.run_test(size=SIZE) as pilot:
            await settle(pilot)
            board = app.query_one(Board)
            board.focus()
            loop = asyncio.get_running_loop()
            start = loop.time()
            for _ in range(50):
                await pilot.press("down")
            await settle(pilot)
            elapsed = loop.time() - start
            sel = board.selected_issue()
            assert board.selection.lane > 5 and sel is not None
            key = board._lanes[board.selection.lane].project.key
            assert f"» {sel.key}" in lane_text(app, key)
            assert board.scroll_y > 0
            region = lanes(app)[key].region
            assert board.region.contains_region(region) or board.region.overlaps(region)
            print(f"50 downs over 2000 issues/300 projects: {elapsed:.2f}s")

    await asyncio.wait_for(body(), timeout=60)
