"""Synthetic workspace demo: JbenchApp against FakeJira data; no config, keychain or network.

Usage: uv run python scripts/demo_workspace.py --interactive   (run the TUI in your terminal)
       uv run python scripts/demo_workspace.py                 (export SVGs to docs/screenshots/)
"""
import asyncio
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from jbench.cache import Snapshot
from jbench.config import Config
from jbench.context import AppContext
from jbench.jira.fake import FakeJira
from jbench.models import Issue, IssueRef, Project
from jbench.store import BoardStore
from jbench.tui.app import JbenchApp

ACCOUNT = "557058:00000000-0000-0000-0000-0000000000aa"
OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
CJK = "模拟服务路由验证任务"
CATS = [("To Do", "new"), ("In Progress", "indeterminate"), ("Done", "done"), ("Blocked-ish", "unknown")]
PRIOS = ["Highest", "High", "Medium", "Low", None]


def dataset(n_issues: int = 200, n_projects: int = 30) -> FakeJira:
    projects = [Project(id=str(i), key=f"P{i:02d}", name=f"Project {i}") for i in range(n_projects)]
    projects[1] = Project(id="1", key="P01", name="Synthetic Platform Reliability and Observability Programme")
    issues = []
    for n in range(n_issues):
        p = projects[n % n_projects]
        status, cat = CATS[n % 4]
        kw = {}
        if n == 5:
            kw = {"summary": CJK, "issue_type": "Task"}
        issues.append(Issue(
            id=str(n), key=f"{p.key}-{n}", summary=kw.get("summary", f"Synthetic task {n} for demo"),
            status=status, status_category=cat, issue_type="Task", hierarchy_level=None, project=p,
            assignee_account_id=ACCOUNT, creator_account_id=ACCOUNT, priority=PRIOS[n % 5],
            updated=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=n)))
    p0 = projects[0]
    issues[0] = issues[0].model_copy(update={"issue_type": "Epic", "hierarchy_level": 1,
                                             "summary": "Synthetic epic: routing overhaul"})
    issues[30] = issues[30].model_copy(update={"hierarchy_level": 0, "parent": IssueRef(key=issues[0].key)})
    issues[60] = issues[60].model_copy(update={"issue_type": "Sub-task", "hierarchy_level": -1,
                                               "parent": IssueRef(key=issues[30].key)})
    assert issues[30].project == p0
    return FakeJira(issues, projects, account_id=ACCOUNT, page_size=100)


def build() -> JbenchApp:
    fake = dataset()
    cfg = Config(site_host="example.atlassian.net", api_base="https://example.atlassian.net",
                 token_type="classic", email="user@example.com",
                 cloud_id="00000000-0000-0000-0000-000000000001", account_id=ACCOUNT,
                 display_name="Example User")
    store = BoardStore()
    store.load_snapshot(Snapshot(list(fake.issues), datetime.now(UTC)))
    return JbenchApp(AppContext.for_tests(fake, config=cfg), store, syncer_factory=lambda c, s: None)


async def shot(name: str, size: tuple[int, int], setup=None) -> None:
    app = build()
    async with app.run_test(size=size) as pilot:
        await pilot.pause()
        if setup:
            await setup(app, pilot)
        await pilot.pause(0.3)
        (OUT / f"{name}.svg").write_text(app.export_screenshot(title=name))
    print("wrote", f"{name}.svg")


async def console_list(app, pilot):
    app.action_set_mode("console")
    await pilot.pause()
    await pilot.press(*"list", "enter")
    await pilot.pause(0.5)


async def compact(app, pilot):
    await app.run_action("focus_board")
    await pilot.press("v")


async def preview(app, pilot):
    await app.run_action("focus_board")
    await pilot.press("down", "enter")
    await pilot.pause(0.5)


async def menu(app, pilot):
    from jbench.tui.preview import ContextMenu
    await app.run_action("focus_board")
    await pilot.press("down")
    iid = next(iter(app.store.issues())).id
    app.push_screen(ContextMenu(iid, (30, 8)))
    await pilot.pause()


async def main_export() -> None:
    OUT.mkdir(parents=True, exist_ok=True)

    async def board(app, pilot):
        app.action_set_mode("board")
    await shot("split-120x40", (120, 40))
    await shot("split-100x24", (100, 24))
    await shot("board-only-120x40", (120, 40), board)
    await shot("console-only-120x40", (120, 40), console_list)
    await shot("compact-120x40", (120, 40), compact)
    await shot("small-80x24", (80, 24))
    await shot("preview-120x40", (120, 40), preview)
    await shot("context-menu-120x40", (120, 40), menu)


if __name__ == "__main__":
    if "--interactive" in sys.argv:
        build().run()
    else:
        asyncio.run(main_export())
