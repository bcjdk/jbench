"""Synthetic workspace demo: JbenchApp against FakeJira data; no config, keychain or network.

Usage: uv run python scripts/demo_workspace.py --interactive   (run the TUI in your terminal)
       uv run python scripts/demo_workspace.py                 (export SVGs to docs/screenshots/)
       uv run python scripts/demo_workspace.py --readme        (README screenshots: readme-*.svg)
Add --readme to --interactive to browse the README dataset.
"""
import asyncio
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from jbench.cache import Snapshot
from jbench.config import Config
from jbench.context import AppContext
from jbench.jira.fake import FakeJira
from jbench.models import (
    AllowedValue,
    FieldMeta,
    Issue,
    IssueRef,
    IssueTypeMeta,
    Project,
    TransitionMeta,
)
from jbench.results import IssueList
from jbench.store import BoardStore
from jbench.tui.app import JbenchApp

README = "--readme" in sys.argv
ACCOUNT = "557058:00000000-0000-0000-0000-0000000000aa"
OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
CJK = "模拟服务路由验证任务"
CATS = [("To Do", "new"), ("In Progress", "indeterminate"), ("Done", "done"), ("Blocked-ish", "unknown")]
# What `s` offers in the demo (a copy of the test workflow; the demo never imports test code).
WORKFLOW = {
    "To Do": [TransitionMeta(id="11", name="Start", to_status="In Progress", to_category="indeterminate")],
    "In Progress": [
        TransitionMeta(id="41", name="Close", to_status="Done", to_category="done"),
        TransitionMeta(id="21", name="Back to To Do", to_status="To Do", to_category="new"),
    ],
}
PRIOS = ["Highest", "High", "Medium", "Low", None]
# What `n` / `N` then `tab` offers in the demo: optional fields only, so a plain `enter` still creates.
TASK_TYPE = IssueTypeMeta(id="10001", name="Task", subtask=False, hierarchy_level=0)
SUB_TYPE = IssueTypeMeta(id="10003", name="Sub-task", subtask=True, hierarchy_level=-1)
CREATE_FIELDS = [
    FieldMeta(field_id="description", name="Description", required=False, has_default=False,
              schema_type="string"),
    FieldMeta(field_id="priority", name="Priority", required=False, has_default=True,
              schema_type="priority",
              allowed_values=[AllowedValue(id=str(i), name=n) for i, n in enumerate(["High", "Medium", "Low"], 1)]),
    FieldMeta(field_id="customfield_10010", name="Region", required=False, has_default=False,
              schema_type="option", allowed_values=[AllowedValue(id="1", name="North"),
                                                    AllowedValue(id="2", name="South")]),
]


def capture_meta(projects) -> dict:
    return {"issue_types": {p.key: [TASK_TYPE, SUB_TYPE] for p in projects},
            "fields": {(p.key, t.id): list(CREATE_FIELDS) for p in projects for t in (TASK_TYPE, SUB_TYPE)}}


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
    return FakeJira(issues, projects, account_id=ACCOUNT, page_size=100,
                    workflow=WORKFLOW, **capture_meta(projects))


README_ISSUES = [  # (key, summary, status, category, priority, type, parent)
    ("DEMO-142", "Investigate intermittent 502s on the routing service", "In Progress", "indeterminate", "High", "Task", None),
    ("DEMO-151", "Verify return path after failover", "To Do", "new", "Medium", "Sub-task", "DEMO-142"),
    ("DEMO-138", "Review proposed retry policy change", "In Review", "indeterminate", "Medium", "Task", None),
    ("DEMO-155", "Add timeout metrics to the gateway dashboard", "To Do", "new", "Low", "Task", None),
    ("DEMO-120", "Rotate service certificates", "Done", "done", "High", "Task", None),
    ("OPS-84", "Test backup restore for the billing database", "To Do", "new", "Highest", "Task", None),
    ("OPS-77", "Patch staging hosts for the kernel update", "To Do", "new", "High", "Task", None),
    ("OPS-81", "Document on-call escalation steps", "In Progress", "indeterminate", "Low", "Task", None),
    ("OPS-69", "Remove unused DNS records", "Done", "done", "Low", "Task", None),
    ("WEB-312", "Fix cart total rounding for multi-currency orders", "In Progress", "indeterminate", "Highest", "Bug", None),
    ("WEB-321", "Accessibility pass on the checkout form", "To Do", "new", "Medium", "Story", "WEB-300"),
    ("WEB-318", "Update cookie banner copy", "To Do", "new", "Low", "Task", None),
    ("WEB-305", "Lazy-load product images on category pages", "Done", "done", "Medium", "Story", None),
]


PARENTS = {"DEMO-142": README_ISSUES[0][1], "WEB-300": "Checkout redesign"}


def readme_dataset() -> FakeJira:
    names = {"DEMO": "Demo Platform", "OPS": "Operations", "WEB": "Web Storefront"}
    projects = {k: Project(id=str(i), key=k, name=n) for i, (k, n) in enumerate(names.items())}
    issues = []
    for n, (key, summary, status, cat, prio, itype, parent) in enumerate(README_ISSUES):
        issues.append(Issue(
            id=str(n), key=key, summary=summary, status=status, status_category=cat,
            issue_type=itype, hierarchy_level=-1 if itype == "Sub-task" else 0,
            project=projects[key.split("-")[0]], assignee_account_id=ACCOUNT,
            creator_account_id=ACCOUNT, priority=prio,
            parent=IssueRef(key=parent, summary=PARENTS[parent]) if parent else None,
            updated=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=100 - n)))
    return FakeJira(issues, list(projects.values()), account_id=ACCOUNT, page_size=100,
                    workflow=WORKFLOW, **capture_meta(projects.values()))


def build() -> JbenchApp:
    fake = readme_dataset() if README else dataset()
    cfg = Config(site_host="example.atlassian.net", api_base="https://example.atlassian.net",
                 token_type="classic", email="user@example.com",
                 cloud_id="00000000-0000-0000-0000-000000000001", account_id=ACCOUNT,
                 display_name="Example User")
    store = BoardStore()
    if README:  # a fresh, complete sync rather than a stale cached start
        store.apply_collection(store.begin_collection(),
                               IssueList(issues=list(fake.issues), complete=True, title="Assigned to me"))
    else:
        store.load_snapshot(Snapshot(list(fake.issues), datetime.now(UTC)))
    app = JbenchApp(AppContext.for_tests(fake, config=cfg), store, syncer_factory=lambda c, s: None)
    if README:  # the demo has no background sync; show what a synced board says
        app.sync_status = lambda: "synced 12s ago"
    return app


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


async def readme_export() -> None:
    async def show(app, pilot):
        app.action_set_mode("console")
        await pilot.pause()
        await pilot.press(*"list", "enter")
        await pilot.pause(0.5)
        await pilot.press(*"show WEB-312", "enter")
        await pilot.pause(0.5)

    async def card_preview(app, pilot):
        await app.run_action("focus_board")
        await pilot.press("enter")
        await pilot.pause(0.5)
    async def split(app, pilot):
        await pilot.press(*"show DEMO-142", "enter")
        await pilot.pause(0.5)
        await app.run_action("focus_board")
    await shot("readme-split", (124, 48), split)
    await shot("readme-preview", (124, 34), card_preview)
    await shot("readme-console", (124, 26), show)


if __name__ == "__main__":
    if "--interactive" in sys.argv:
        build().run()
    elif README:
        asyncio.run(readme_export())
    else:
        asyncio.run(main_export())
