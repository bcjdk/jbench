"""Slice 2 acceptance (AC3-AC6b + bare launch). Real default AppContext + respx where HTTP is
involved; FakeJira only for store-level ordering rules."""
import asyncio
import copy
import json

import pytest
import respx
from textual.widgets import Static

from jbench.cache import (
    Snapshot,
    clear_cache,
    load_snapshot,
    save_snapshot,
    snapshot_path,
)
from jbench.cli.main import main
from jbench.config import load_config
from jbench.context import AppContext
from jbench.history import History
from jbench.jira.fake import FakeJira
from jbench.results import IssueList
from jbench.store import BoardStore
from jbench.tui.app import JbenchApp
from jbench.tui.board import Board, Lane
from jbench.tui.console import Console
from jbench.tui.preview import PreviewScreen, RefItem
from jbench.tui.sync import Syncer
from tests.acceptance.test_slice1 import (
    CLOUD_A,
    TOKEN,
    do_init,
    fx,
    routes,
)
from tests.cli.test_read_commands import CFG
from tests.helpers import DEMO, ME, OTHER, fake_browser, mk
from tests.tui.test_app_layout import log_text, settle
from tests.tui.test_board_render import iss, wait_for, wait_for_screen

SITE = "example.atlassian.net"
BROWSE = f"https://{SITE}/browse/"
ISSUE_PATH = f"https://{SITE}/rest/api/3/issue/"


def setup_site(monkeypatch, account=ME):
    monkeypatch.setenv("JBENCH_TEST_TOKEN", TOKEN)
    do_init(SITE, CLOUD_A, account)


@pytest.fixture
def site(monkeypatch):
    setup_site(monkeypatch)


def card_keys(app) -> list[str]:
    return sorted(k for k in (i.key for i in app.store.issues()))


def lane_clicks(app) -> set[str]:
    out = set()
    for lane in app.query(Lane):
        for s in lane.text.spans:
            click = getattr(s.style, "meta", {}).get("@click")
            if click:
                out.add(click)
    return out


async def run_command(pilot, app, line):
    inp = app.query_one("#console-input")
    inp.focus()
    inp.value = line
    await pilot.press("enter")
    await wait_for(pilot, lambda: not app.query_one(Console).busy)


# -- AC4 ----------------------------------------------------------------------------------
async def test_ac4_console_list_equals_cli_list(site, monkeypatch, capsys):
    with respx.mock(assert_all_mocked=True, assert_all_called=False) as r:
        routes(r, SITE, CLOUD_A, ME)
        assert await asyncio.to_thread(main, ["list", "--json"], None, False, False) == 0
        cli_out = capsys.readouterr().out
        import jbench.tui.console as console_mod
        rendered, real = [], console_mod.render
        monkeypatch.setattr(console_mod, "render", lambda *a, **k: rendered.append(real(*a, **k)) or rendered[-1])
        app = JbenchApp(AppContext(), syncer_factory=lambda c, s: None)
        async with app.run_test(size=(120, 40)) as pilot:
            await settle(pilot)
            await run_command(pilot, app, "list --json")
    assert json.loads(cli_out)["issues"], cli_out
    assert rendered == [cli_out.rstrip("\n")] or rendered == [cli_out]  # identical JSON text
    assert json.loads(cli_out) == json.loads(rendered[0])


# -- AC6: typing never triggers a shortcut ------------------------------------------------
BOARD_KEYS = ["h", "j", "k", "l", "o", "z", "v", "R", "n", "s", "colon", "slash", "question_mark"]
TYPED = "hjklozvRns:/?"


async def test_ac6_typing_never_triggers_shortcuts(monkeypatch):
    urls = fake_browser(monkeypatch)
    from tests.tui.test_app_layout import make
    app = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await app.run_action("focus_console")
        sel, mode, view = app.query_one(Board).selection, app.mode, app.query_one(Board).view
        await pilot.press(*BOARD_KEYS)
        await settle(pilot)
        assert app.query_one("#console-input").value == TYPED
        assert app._pane() == "console" and len(app.screen_stack) == 1
        board = app.query_one(Board)
        assert (board.selection, app.mode, board.view) == (sel, mode, view)
        assert app.query_one("#filter").value == "" and urls == []
        assert "from board" not in log_text(app)  # no board action echoed


# -- AC6a: ordering rules through the app --------------------------------------------------
async def test_ac6a_reorder_and_partial_through_app():
    old, new = iss(1, summary="old title", age=2), iss(1, summary="new title", age=0)
    other = iss(2, summary="other")
    store = BoardStore()
    ctx = AppContext.for_tests(FakeJira([new, other], [DEMO]), config=CFG)
    class Idle(Syncer):  # header status only: the test drives the store
        async def run_forever(self):
            await asyncio.Event().wait()
    app = JbenchApp(ctx, store, syncer_factory=lambda c, s: Idle(c, s, 60))
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)

        def board_text():
            return "\n".join(la.text.plain for la in app.query(Lane))

        t_old, t_new = store.begin_collection(), store.begin_collection()
        store.apply_collection(t_new, IssueList(issues=[new, other], complete=True, title="t"))
        store.apply_collection(t_old, IssueList(issues=[old], complete=True, title="t"))  # late, older
        await settle(pilot)
        assert "new title" in board_text() and "old title" not in board_text()
        assert "DEMO-2" in board_text()  # the older run's smaller result did not delete it
        # a stale refresh started before a console `show` never regresses what it showed
        t_refresh = store.begin_collection()
        fresh = new.model_copy(update={"summary": "shown title", "updated": new.updated})
        app.ctx._adapter.issues[0] = fresh
        await run_command(pilot, app, "show DEMO-1")  # the real console path updates the card
        await settle(pilot)
        assert "shown title" in board_text()
        store.apply_collection(t_refresh, IssueList(issues=[new, other], complete=True, title="t"))
        await settle(pilot)
        assert "shown title" in board_text() and "new title" not in board_text()
        # partial results never remove cards, and the header says so
        store.apply_collection(store.begin_collection(),
                               IssueList(issues=[fresh], complete=False, title="t"))
        await settle(pilot)
        assert "DEMO-2" in board_text() and store.state == "partial"
        assert "partial" in str(app.query_one("#header-text", Static).render())


# -- AC6b: keyboard reaches every reference -------------------------------------------------
async def test_ac6b_keyboard_reaches_every_reference(site, monkeypatch):
    urls = fake_browser(monkeypatch)
    search = {"issues": [copy.deepcopy(fx("search_page1.json")["issues"][0])], "isLast": True}
    search["issues"][0]["fields"].pop("subtasks")
    search["issues"][0]["fields"].pop("issuelinks")

    def issue(request, route=None):
        key = request.url.path.rsplit("/", 1)[1]
        body = copy.deepcopy(fx("issue_full.json"))
        body["key"] = key
        return respx.MockResponse(200, json=body)
    with respx.mock(assert_all_mocked=True, assert_all_called=False) as r:
        routes(r, SITE, CLOUD_A, ME)
        r.post(f"https://{SITE}/rest/api/3/search/jql").respond(200, json=search)
        r.get(f"https://{SITE}/rest/api/3/project/DEMO").respond(200, json=fx("project.json"))
        r.get(url__startswith=ISSUE_PATH).mock(side_effect=issue)
        app = JbenchApp(AppContext())
        async with app.run_test(size=(120, 40)) as pilot:
            await wait_for(pilot, lambda: app.store.state == "complete")
            await settle(pilot)
            await app.run_action("focus_board")
            await pilot.press("enter")
            await wait_for_screen(pilot, app, PreviewScreen)
            await wait_for(pilot, lambda: len(app.screen.query(RefItem)) >= 5)
            refs = [w.ref for w in app.screen.query(RefItem)]
            assert refs == ["DEMO", "DEMO-100", "DEMO-2", "DEMO-3", "DEMO-4"], refs
            for n in range(1, len(refs) + 1):
                await pilot.press(str(n))
                await wait_for(pilot, lambda n=n: len(urls) == n and not app.query_one(Console).busy)
    assert urls == [BROWSE + k for k in refs]


# -- AC3: cache + history isolation ---------------------------------------------------------
def test_ac3_cache_and_history_isolated(monkeypatch):
    setup_site(monkeypatch, ME)
    a = load_config().identity
    do_init(SITE, CLOUD_A, OTHER)
    b = load_config().identity
    assert a != b and a.site_host == b.site_host
    cfg = load_config()
    save_snapshot(a, Snapshot([mk(1, assignee=ME)], mk(1).updated))
    History.for_identity(a, cfg.history).append("show DEMO-1")
    assert load_snapshot(b) is None and History.for_identity(b, cfg.history).load() == []
    save_snapshot(b, Snapshot([mk(2, assignee=OTHER)], mk(2).updated))
    History.for_identity(b, cfg.history).append("list")
    assert [i.key for i in load_snapshot(a).issues] == ["DEMO-1"]
    assert [i.key for i in load_snapshot(b).issues] == ["DEMO-2"]
    assert snapshot_path(a) != snapshot_path(b)
    clear_cache(b)
    History.for_identity(b, cfg.history).clear()
    assert load_snapshot(b) is None and [i.key for i in load_snapshot(a).issues] == ["DEMO-1"]
    assert History.for_identity(a, cfg.history).load() == ["show DEMO-1"]


# -- bare `jbench` end to end ---------------------------------------------------------------
async def test_bare_jbench_end_to_end(site, monkeypatch):
    issues = []
    for n, p in enumerate(["DEMO", "DEMO", "OPS", "WEB", "WEB"], start=1):
        i = copy.deepcopy(fx("search_page1.json")["issues"][0])
        i["key"], i["id"] = f"{p}-{n}", str(20000 + n)
        i["fields"]["project"].update(key=p, name=p.title(), id=str(10000 + len(p) + n))
        i["fields"].pop("parent", None)
        issues.append(i)
    launched = []
    monkeypatch.setattr(JbenchApp, "run", lambda self, *a, **k: launched.append(self))
    with respx.mock(assert_all_mocked=True, assert_all_called=False) as r:
        routes(r, SITE, CLOUD_A, ME)
        r.post(f"https://{SITE}/rest/api/3/search/jql").respond(
            200, json={"issues": issues, "isLast": True})
        assert await asyncio.to_thread(main, [], None, True, True) == 0
        app = launched[0]
        async with app.run_test(size=(120, 50)) as pilot:
            await wait_for(pilot, lambda: "5 issues · 3 projects · synced" in str(
                app.query_one("#header-text", Static).render()))
            await settle(pilot)
            keys = {f"open_ref('{k}')" for k in ("DEMO-1", "DEMO-2", "OPS-3", "WEB-4", "WEB-5",
                                                 "DEMO", "OPS", "WEB")}
            assert lane_clicks(app) == keys, lane_clicks(app)
