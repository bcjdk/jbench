"""Slice 2 / Task 10: issue preview, context menu and board opens through the executor."""
import asyncio
import re

from rich.style import Style
from textual.widgets import OptionList, Static

from jbench.context import AppContext
from jbench.errors import ExitCode, JbenchError
from jbench.jira.fake import FakeJira
from jbench.models import IssueRef
from jbench.store import BoardStore
from jbench.tui.app import JbenchApp
from jbench.tui.console import Console
from jbench.tui.preview import ContextMenu, PreviewScreen, RefItem
from tests.cli.test_read_commands import CFG
from tests.helpers import DEMO, ME, fake_browser, mk
from tests.tui.test_app_layout import focus_pane, log_text, settle
from tests.tui.test_board_mouse import at
from tests.tui.test_board_render import OPS, lanes, wait_for

SITE = "https://example.atlassian.net/browse/"
LINK_RE = re.compile(r"open_ref\('[A-Z][A-Z0-9_]+(-[0-9]+)?'\)")
FULL = mk(1, summary="Parent work", assignee=ME).model_copy(update={
    "parent": IssueRef(key="DEMO-100", summary="Epic one"),
    "subtasks": [IssueRef(key="DEMO-2", summary="child task")],
    "links": [IssueRef(key="OPS-3", summary="linked thing", relation="blocks")],
    "priority": "High"})


def make_app(issue=FULL, fake=None):
    fake = fake or FakeJira([issue, mk(2), mk(100), mk(3, project=OPS)], [DEMO, OPS])
    store = BoardStore()
    # what a board search returns: no subtasks or links
    store.apply_issue(store.token(), issue.model_copy(update={"subtasks": [], "links": []}))
    ctx = AppContext.for_tests(fake, config=CFG)
    return JbenchApp(ctx, store, syncer_factory=lambda c, s: None), fake, store


def preview_text(app) -> str:
    return "\n".join(w.content.plain for w in app.screen.query(Static) if hasattr(w.content, "plain"))


def preview_clicks(app) -> list[str]:
    return [s.style.meta["@click"] for w in app.screen.query(Static) if hasattr(w.content, "spans")
            for s in w.content.spans if isinstance(s.style, Style) and "@click" in s.style.meta]


async def open_preview(pilot, app):
    await settle(pilot)
    await app.run_action("focus_board")
    await pilot.press("enter")
    await wait_for(pilot, lambda: isinstance(app.screen, PreviewScreen))


def idle(app, urls, n):
    return len(urls) == n and not app.query_one(Console).busy


async def test_preview_fetches_full_issue():
    gate = asyncio.Event()

    class Slow(FakeJira):
        async def get_issue(self, key, *a, **k):
            await gate.wait()
            return await super().get_issue(key, *a, **k)
    app, fake, store = make_app(fake=Slow([FULL], [DEMO]))
    async with app.run_test(size=(120, 40)) as pilot:
        assert store.get("1").subtasks == []
        await open_preview(pilot, app)
        await wait_for(pilot, lambda: "loading DEMO-1…" in preview_text(app))
        gate.set()
        await wait_for(pilot, lambda: "DEMO-2" in preview_text(app))
        text = preview_text(app)
        for s in ("DEMO-1", "Parent work", "To Do", "Task", "High", "Demo", "DEMO-100", "Epic one",
                  "DEMO-2", "child task", "blocks", "OPS-3", "linked thing"):
            assert s in text, s
        assert "loading" not in text
        assert ("get_issue", "DEMO-1") in fake.calls
        assert [r.key for r in store.get("1").subtasks] == ["DEMO-2"]  # preview upserts the store
        assert "› show DEMO-1   (from board)" in log_text(app)


async def test_preview_numbered_references_keyboard_and_mouse(monkeypatch):
    urls = fake_browser(monkeypatch)
    app, *_ = make_app()
    async with app.run_test(size=(120, 40)) as pilot:
        await open_preview(pilot, app)
        await wait_for(pilot, lambda: "DEMO-2" in preview_text(app))
        items = list(app.screen.query(RefItem))
        assert [w.content.plain.split()[0] for w in items] == ["[1]", "[2]", "[3]", "[4]"]
        assert [w.ref for w in items] == ["DEMO", "DEMO-100", "DEMO-2", "OPS-3"]
        await pilot.press("4")
        await wait_for(pilot, lambda: idle(app, urls, 1))
        assert app.focused is items[0]  # enter alone opens [1]
        await pilot.press("tab", "enter")
        await wait_for(pilot, lambda: idle(app, urls, 2))
        item = items[2]
        await pilot.click(item, offset=(item.content.plain.index("DEMO-2"), 0))
        await wait_for(pilot, lambda: idle(app, urls, 3))
        await pilot.press("o")
        await wait_for(pilot, lambda: idle(app, urls, 4))
        assert urls == [SITE + k for k in ("OPS-3", "DEMO-100", "DEMO-2", "DEMO-1")]
        assert isinstance(app.screen, PreviewScreen)
        assert "› open OPS-3   (from board)" in log_text(app)
        assert f"Opened {SITE}DEMO-1" in log_text(app)  # the URL is always logged


async def test_preview_fetch_failure_shown():
    fake = FakeJira([FULL], [DEMO])
    fake.fail_next("get_issue", JbenchError(ExitCode.NETWORK, "network", "boom \x1b[31mred"))
    app, _, store = make_app(fake=fake)
    async with app.run_test(size=(120, 40)) as pilot:
        await open_preview(pilot, app)
        await wait_for(pilot, lambda: "error: boom" in preview_text(app))
        assert "\x1b" not in preview_text(app) and "loading" not in preview_text(app)
        await settle(pilot)
        assert isinstance(app.screen, PreviewScreen)
        assert store.get("1").subtasks == []


async def test_preview_untrusted_text_literal(monkeypatch):
    urls = fake_browser(monkeypatch)
    evil = "[@click=app.quit]x[/] \x1b]8;;https://evil.example\x07click\x1b]8;;\x07 \u202edone"
    issue = FULL.model_copy(update={
        "summary": evil, "status": "[b]St[/b]",
        "subtasks": [IssueRef(key="DEMO-2", summary="[@click=app.bell]s[/]")],
        "links": [IssueRef(key="evil') or app.quit('", summary="x", relation="[i]rel[/i]")]})
    app, *_ = make_app(issue=issue)
    async with app.run_test(size=(120, 40)) as pilot:
        await open_preview(pilot, app)
        await wait_for(pilot, lambda: "DEMO-2" in preview_text(app))
        text = preview_text(app)
        assert "[@click=app.quit]x[/]" in text and "[b]St[/b]" in text and "[i]rel[/i]" in text
        assert "\x1b" not in text and "\u202e" not in text and "evil.example" in text
        assert preview_clicks(app) and all(LINK_RE.fullmatch(c) for c in preview_clicks(app))
        head = app.screen.query_one("#preview-head", Static)
        await pilot.click(head, offset=(head.content.plain.index("[@click"), 0))
        await settle(pilot)
        assert app.is_running and isinstance(app.screen, PreviewScreen)
        await wait_for(pilot, lambda: idle(app, urls, 1))
        assert urls == [SITE + "DEMO-1"]  # the summary links to its own issue, nothing else


async def test_preview_escape_returns_focus_to_board():
    app, *_ = make_app()
    async with app.run_test(size=(120, 40)) as pilot:
        await open_preview(pilot, app)
        await pilot.press("escape")
        await wait_for(pilot, lambda: not isinstance(app.screen, PreviewScreen))
        await settle(pilot)
        assert focus_pane(app) == "board"
        # also when the preview came from the context menu while the console had focus
        await app.run_action("toggle_focus")
        await settle(pilot)
        assert focus_pane(app) == "console"
        await pilot.click(lanes(app)["DEMO"], offset=at(app, "DEMO", "│ Parent"), button=3)
        await wait_for(pilot, lambda: isinstance(app.screen, ContextMenu))
        await pilot.press("enter")  # "Preview" is highlighted first
        await wait_for(pilot, lambda: isinstance(app.screen, PreviewScreen))
        await pilot.press("escape")
        await wait_for(pilot, lambda: not isinstance(app.screen, PreviewScreen))
        await settle(pilot)
        assert focus_pane(app) == "board"


async def test_context_menu_items_and_disabled(monkeypatch):
    urls = fake_browser(monkeypatch)
    app, *_ = make_app()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await pilot.click(lanes(app)["DEMO"], offset=at(app, "DEMO", "│ Parent"), button=3)
        await wait_for(pilot, lambda: isinstance(app.screen, ContextMenu))
        menu = app.screen.query_one(OptionList)
        opts = [menu.get_option_at_index(i) for i in range(menu.option_count)]
        assert [str(o.prompt) for o in opts] == [
            "Preview", "Open in Jira", "Change status… (coming)", "New subtask… (coming)"]
        assert [o.disabled for o in opts] == [False, False, True, True]
        await pilot.press("down", "down", "down", "enter")  # disabled items are skipped
        await wait_for(pilot, lambda: not isinstance(app.screen, ContextMenu))
        await wait_for(pilot, lambda: idle(app, urls, 1))
        assert urls == [SITE + "DEMO-1"]
        assert "› open DEMO-1   (from board)" in log_text(app)
        await pilot.click(lanes(app)["DEMO"], offset=at(app, "DEMO", "│ Parent"), button=3)
        await wait_for(pilot, lambda: isinstance(app.screen, ContextMenu))
        await pilot.press("escape")
        await wait_for(pilot, lambda: not isinstance(app.screen, ContextMenu))
        assert urls == [SITE + "DEMO-1"]


async def test_board_open_uses_executor(monkeypatch):
    urls = fake_browser(monkeypatch)
    app, fake, _ = make_app(fake=FakeJira([], [DEMO]))  # DEMO-1 is gone from Jira
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await app.run_action("focus_board")
        await pilot.press("o")
        await wait_for(pilot, lambda: "error: issue DEMO-1 not found" in log_text(app))
        assert urls == [] and ("get_issue", "DEMO-1") in fake.calls
        assert "› open DEMO-1   (from board)" in log_text(app)


async def test_open_not_launched_toasts_url_in_board_mode():
    app, *_ = make_app()
    app.ctx.env = {"SSH_CONNECTION": "10.0.0.1 50000 10.0.0.2 22"}  # no usable browser
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await app.run_action("set_mode('board')")
        await settle(pilot)
        assert not app.query_one(Console).display
        await pilot.press("o")
        msg = f"Open in your browser: {SITE}DEMO-1"
        await wait_for(pilot, lambda: any(n.message == msg for n in app._notifications))
        assert msg in log_text(app)  # still logged in the (hidden) console


async def test_m_opens_card_menu_from_keyboard(monkeypatch):
    urls = fake_browser(monkeypatch)
    app, *_ = make_app()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await app.run_action("focus_board")
        await pilot.press("m")
        await wait_for(pilot, lambda: isinstance(app.screen, ContextMenu))
        menu = app.screen.query_one(OptionList)
        lane = lanes(app)["DEMO"]
        assert menu.region.y > lane.region.y  # next to the selected card, not the screen corner
        await pilot.press("down", "enter")  # "Open in Jira"
        await wait_for(pilot, lambda: idle(app, urls, 1))
        assert urls == [SITE + "DEMO-1"]
