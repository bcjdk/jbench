import asyncio
from datetime import UTC, datetime, timedelta

from rich.cells import cell_len
from textual.app import App

from jbench.models import IssueRef, Project
from jbench.results import IssueList
from jbench.store import BoardStore
from jbench.tui.board import Board, Lane, lane_height
from tests.helpers import DEMO, mk

OPS = Project(id="11", key="OPS", name="Operations")
WEB = Project(id="12", key="WEB", name="Website")
T0 = datetime(2026, 1, 1, tzinfo=UTC)
SIZE = (120, 40)


def iss(n, project=DEMO, cat="new", age=0, **kw):
    upd = {"status_category": cat, "updated": T0 - timedelta(days=age)}
    return mk(n, summary=kw.pop("summary", f"summary {n}"), project=project).model_copy(update={**upd, **kw})


class Host(App):
    def __init__(self, store, **kw):
        super().__init__()
        self.store, self.kw = store, kw
        self.msgs = []

    def compose(self):
        yield Board(self.store, "example.atlassian.net")

    def on_board_preview_requested(self, m):
        self.msgs.append(("preview", m.issue_id))

    def on_board_open_requested(self, m):
        self.msgs.append(("open", m.ref))

    def on_board_refresh_requested(self, m):
        self.msgs.append(("refresh",))

    def on_board_context_menu_requested(self, m):
        self.msgs.append(("menu", m.issue_id))


def make_store(issues):
    s = BoardStore()
    for i in issues:
        s.apply_issue(s.token(), i)
    return s


def base_issues():
    return [
        iss(1, summary="first demo card", priority="High", issue_type="Task"),
        iss(2, cat="indeterminate", summary="sub work", hierarchy_level=-1, parent=IssueRef(key="DEMO-123")),
        iss(3, project=OPS, cat="done", summary="ops done", hierarchy_level=0, parent=IssueRef(key="DEMO-100")),
        iss(4, project=OPS, cat="unknown", status="Weird", summary="odd one"),
        iss(5, project=WEB, summary="web thing"),
    ]


async def settle(pilot):
    await pilot.pause()
    await pilot.pause()


def lanes(app):
    return {la.lane.project.key: la for la in app.query(Lane)}


def lane_text(app, key):
    return lanes(app)[key].text.plain


async def wait_for(pilot, cond, timeout=10.0, poll=0.05):
    end = asyncio.get_running_loop().time() + timeout
    while not cond():
        assert asyncio.get_running_loop().time() < end, "condition not met"
        await pilot.pause(poll)


async def wait_for_screen(pilot, app, cls, poll=0.05):
    """Wait until a pushed screen takes keys: `app.screen` switches on push, before the screen
    mounts and focuses its widget, and a key pressed in between is lost. A screen with
    nothing focusable (a preview whose fetch failed) is ready once mounted."""
    def ready():
        s, f = app.screen, app.focused
        return (isinstance(s, cls) and s.is_mounted
                and (not s.focus_chain or (f is not None and f.screen is s)))
    await wait_for(pilot, ready, poll=poll)


async def test_lanes_columns_and_counts():
    app = Host(make_store(base_issues()))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        assert sorted(lanes(app)) == ["DEMO", "OPS", "WEB"]
        assert [str(w.id) for w in app.query(Lane)] == ["lane-DEMO", "lane-OPS", "lane-WEB"]
        head = app.query_one(Board).header_text
        assert "TO DO  3" in head and "IN PROGRESS  1" in head and "DONE · last 7 days  1" in head
        t = lane_text(app, "OPS")
        assert t.splitlines()[0].startswith("▾ OPS  Operations")


async def test_postit_card_content():
    app = Host(make_store(base_issues()))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        d = lane_text(app, "DEMO")
        assert "┌─ » DEMO-1" in d  # first card selected
        assert "first demo card" in d
        assert "Task · High" in d
        assert "Sub-task of DEMO-123" in d
        assert "Under DEMO-100" in lane_text(app, "OPS")
        la = lanes(app)["DEMO"]
        metas = {s.style.meta["card"] for s in la.text.spans if hasattr(s.style, "meta") and "card" in s.style.meta}
        assert metas == {"1", "2"}


async def test_unknown_category_marker():
    app = Host(make_store(base_issues()))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        assert "⚠ Weird" in lane_text(app, "OPS")


async def test_compact_toggle_and_grouping():
    issues = [iss(1, summary="parent"), iss(2, summary="kid", hierarchy_level=-1, parent=IssueRef(key="DEMO-1")),
              iss(3, summary="orphan", hierarchy_level=-1, parent=IssueRef(key="DEMO-99"))]
    app = Host(make_store(issues))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        board = app.query_one(Board)
        board.focus()
        await pilot.press("v")
        await settle(pilot)
        lines = lane_text(app, "DEMO").splitlines()
        assert len(lines) == 4  # header + 3 one-line cards
        assert any("└ DEMO-2" in ln for ln in lines)
        assert any("DEMO-3 ↑DEMO-99" in ln for ln in lines)
        await pilot.press("v")
        await settle(pilot)
        assert len(lane_text(app, "DEMO").splitlines()) == 1 + 4 * 3


async def test_selection_marker_and_moves():
    app = Host(make_store(base_issues()))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        board = app.query_one(Board)
        board.focus()
        assert board.selected_issue().key == "DEMO-1"
        await pilot.press("right")
        await settle(pilot)
        assert board.selected_issue().key == "DEMO-2"
        assert "» DEMO-2" in lane_text(app, "DEMO") and "» DEMO-1" not in lane_text(app, "DEMO")
        await pilot.press("left", "j")
        await settle(pilot)
        assert board.selected_issue().key == "OPS-4"
        await pilot.press("enter")
        await settle(pilot)
        assert app.msgs[-1] == ("preview", "4")
        await pilot.press("o")
        await settle(pilot)
        assert app.msgs[-1] == ("open", "OPS-4")
        await pilot.press("R")
        await settle(pilot)
        assert app.msgs[-1] == ("refresh",)


async def test_collapse_then_expand_by_keyboard():
    app = Host(make_store(base_issues()))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        board = app.query_one(Board)
        board.focus()
        await pilot.press("z")
        await settle(pilot)
        t = lane_text(app, "DEMO")
        assert t.startswith("▸ » DEMO  Demo") and len(t.splitlines()) == 1
        assert board.selection.row == -1 and board.selection.lane == 0
        assert board.selected_issue() is None
        await pilot.press("z")
        await settle(pilot)
        assert lane_text(app, "DEMO").startswith("▾ DEMO") and board.selected_issue().key == "DEMO-1"
        await pilot.press("z", "enter")  # enter on a header expands too
        await settle(pilot)
        assert lane_text(app, "DEMO").startswith("▾ DEMO") and board.selected_issue().key == "DEMO-1"


async def test_collapse_last_open_lane_keeps_header_selected():
    app = Host(make_store([iss(1)]))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        board = app.query_one(Board)
        board.focus()
        await pilot.press("z")
        await settle(pilot)
        assert board.selection.row == -1 and "» DEMO" in lane_text(app, "DEMO")
        await pilot.press("z")
        await settle(pilot)
        assert board.selected_issue().key == "DEMO-1"


async def test_navigate_across_collapsed_lane_header():
    app = Host(make_store(base_issues()))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        board = app.query_one(Board)
        board.focus()
        await pilot.press("down", "z")  # OPS-4 -> collapse OPS
        await settle(pilot)
        assert board.selection.lane == 1 and board.selection.row == -1
        await pilot.press("down")
        assert board.selected_issue().key == "WEB-5"
        await pilot.press("up", "up")
        assert board.selected_issue().key == "DEMO-1"
        await pilot.press("down")
        assert board.selection.row == -1 and "» OPS" in lane_text(app, "OPS")


async def test_plus_n_more_and_auto_expand_on_down():
    issues = [iss(n, age=n, summary=f"card {n}") for n in range(1, 7)]
    app = Host(make_store(issues))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        board = app.query_one(Board)
        board.focus()
        assert "+3 more (↓ to expand)" in lane_text(app, "DEMO")
        assert "DEMO-4" not in lane_text(app, "DEMO")
        await pilot.press("down", "down", "down")
        await settle(pilot)
        assert board.selected_issue().key == "DEMO-4"
        assert "more" not in lane_text(app, "DEMO")
        assert "» DEMO-4" in lane_text(app, "DEMO")


async def test_refresh_preserves_selection_scroll_collapsed():
    store = make_store(base_issues() + [iss(n, project=WEB, age=n, summary=f"w{n}") for n in range(10, 16)])
    app = Host(store)
    async with app.run_test(size=(120, 20)) as pilot:
        await settle(pilot)
        board = app.query_one(Board)
        board.focus()
        await pilot.press("down")  # DEMO-1 -> OPS-4 (col 0)
        await settle(pilot)
        sel_id = board.selected_issue().id
        await pilot.press("down")
        await pilot.press("down")
        await settle(pilot)
        sel_id = board.selected_issue().id
        before_lane = lanes(app)["DEMO"]
        ops_before = lanes(app)["OPS"]
        scroll = board.scroll_y
        assert scroll > 0
        store.apply_issue(store.token(), iss(5, project=WEB, summary="web thing changed"))
        await settle(pilot)
        assert lanes(app)["DEMO"] is before_lane and lanes(app)["OPS"] is ops_before
        assert board.selected_issue().id == sel_id
        assert board.scroll_y == scroll
        assert "web thing changed" in lane_text(app, "WEB")
        # every untouched lane keeps the very same rendered Text
        texts = {k: la.text for k, la in lanes(app).items()}
        store.apply_issue(store.token(), iss(5, project=WEB, summary="again"))
        await settle(pilot)
        now = {k: la.text for k, la in lanes(app).items()}
        assert now["DEMO"] is texts["DEMO"] and now["OPS"] is texts["OPS"]
        assert now["WEB"] is not texts["WEB"] and "again" in now["WEB"].plain
        # a gone lane is removed, a new one mounted
        store.apply_issue(store.token(), iss(77, project=Project(id="13", key="NEW", name="N")))
        await settle(pilot)
        assert "NEW" in lanes(app)


async def test_card_untrusted_text_literal():
    evil = "[bold red]x[/] \x1b]8;;http://evil\x1b\\click\x1b]8;;\x1b\\ \u202eabc [link=http://e]z"
    app = Host(make_store([iss(1, summary=evil)]))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        t = lane_text(app, "DEMO")
        assert "[bold red]x[/]" in t
        assert "\x1b" not in t and "\u202e" not in t
        assert app.is_running


async def test_resize_rerenders_all_lanes():
    app = Host(make_store(base_issues()))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        before = {k: la.text for k, la in lanes(app).items()}
        await pilot.resize_terminal(80, 40)
        await wait_for(pilot, lambda: all(la.text is not before[k] for k, la in lanes(app).items()))
        w = {max(cell_len(ln) for ln in la.text.plain.splitlines()) for la in app.query(Lane)}
        assert max(w) <= 80
        assert {la._key[2] for la in app.query(Lane)} == {app.query_one(Board).scrollable_content_region.width}


async def test_cjk_summary_keeps_card_borders_aligned():
    app = Host(make_store([iss(1, summary="日本語のとても長い要約テキストですよ" * 3), iss(2, summary="短い")]))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        lines = lane_text(app, "DEMO").splitlines()[1:]
        assert len({cell_len(ln) for ln in lines}) == 1


async def test_selected_issue_changing_column_stays_selected():
    store = make_store(base_issues())
    app = Host(store)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        board = app.query_one(Board)
        assert board.selected_issue().key == "DEMO-1"
        moved = iss(1, cat="indeterminate", summary="first demo card", age=-1)
        store.apply_issue(store.token(), moved)
        await settle(pilot)
        assert board.selected_issue().id == "1" and board.selection.column == 1
        assert "» DEMO-1" in lane_text(app, "DEMO")


async def test_lane_removed_when_project_has_no_issues():
    store = make_store(base_issues())
    app = Host(store)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        keep = [i for i in base_issues() if i.project.key != "WEB"]
        store.apply_collection(store.token(), IssueList(issues=keep, complete=True, title="t"))
        await wait_for(pilot, lambda: "WEB" not in lanes(app))
        assert sorted(lanes(app)) == ["DEMO", "OPS"]


async def _assert_header_one_line(name, size, compact=False):
    proj = Project(id="20", key="LONG", name=name)
    issues = [iss(n, project=proj, cat=("new", "indeterminate", "done")[n % 3]) for n in range(1, 7)]
    app = Host(make_store(issues))
    async with app.run_test(size=size) as pilot:
        await settle(pilot)
        board = app.query_one(Board)
        if compact:
            board.focus()
            await pilot.press("v")
            await settle(pilot)
        la = lanes(app)["LONG"]
        lines = la.text.plain.splitlines()
        width = board.scrollable_content_region.width
        assert len(lines) == lane_height(la.lane, compact) == la.size.height
        assert max(cell_len(ln) for ln in lines) <= width
        assert lines[0].startswith("▾ LONG  ") and lines[0].rstrip().endswith("(6) [+]")
        if not compact:
            assert la.text.plain.count("└") == 6  # every card's bottom border is present
        actions = {s.style.meta["@click"] for s in la.text.spans
                   if hasattr(s.style, "meta") and "@click" in s.style.meta and s.start < len(lines[0])}
        assert actions == {"open_ref('LONG')"}


async def test_long_project_name_header_is_one_line():
    await _assert_header_one_line("A very long project name " * 3, (60, 40))
    await _assert_header_one_line("A very long project name " * 6, (120, 40))
    await _assert_header_one_line("A very long project name " * 3, (60, 40), compact=True)


async def test_cjk_project_name_header_is_one_line():
    await _assert_header_one_line("日本語のとても長いプロジェクト名です" * 3, (60, 40))


def test_card_summary_wraps_at_word_boundaries():
    from jbench.tui.board import wrap_cells
    assert wrap_cells("Investigate intermittent 502s on the routing service", 30) == [
        "Investigate intermittent 502s", "on the routing service"]
    assert wrap_cells("Supercalifragilistic", 8) == ["Supercal", "ifragili", "stic"]  # too long: chop
    assert all(cell_len(x) <= 6 for x in wrap_cells("模拟服务路由验证", 6))  # wide glyphs by cells
    assert wrap_cells("", 10) == []
