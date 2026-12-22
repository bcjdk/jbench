from collections.abc import Mapping

from ..errors import ExitCode, JbenchError
from ..jira.adapter import JiraAdapter
from ..links import ISSUE_RE, PROJECT_RE, issue_url, project_url
from ..models import Issue, Project
from ..opener import open_url
from ..results import IssueDetail, IssueList, Opened, ProjectList
from .destination import resolve_project

DONE_WINDOW = "statusCategoryChangedDate >= -7d"
DONE_WINDOW_FALLBACK = "resolutiondate >= -7d"
MAX_PAGES = 100


def board_jql(created: bool, projects: list[str], done_window: str) -> str:
    for p in projects:
        if not PROJECT_RE.fullmatch(p):
            raise JbenchError(ExitCode.USAGE, "usage", f"invalid project key: {p!r}")
    who = "creator" if created else "assignee"
    jql = f"{who} = currentUser() AND (statusCategory != Done OR {done_window})"
    if projects:
        jql += f" AND project in ({', '.join(projects)})"
    return jql + " ORDER BY updated DESC"


class WorkloadService:
    def __init__(self, adapter: JiraAdapter, capabilities: dict[str, bool] | None = None,
                 aliases: Mapping[str, str] | None = None):
        self.adapter = adapter
        self.aliases = dict(aliases or {})
        self.capabilities = dict(capabilities or {})  # updated when a fallback is learned

    async def show(self, key: str) -> IssueDetail:
        return IssueDetail(issue=await self.adapter.get_issue(key))

    async def _collect(self, jql: str) -> tuple[list[Issue], bool]:
        issues: dict[str, Issue] = {}
        token: str | None = None
        seen: set[str] = set()
        for page_no in range(MAX_PAGES):
            try:
                page = await self.adapter.search(jql, token)
            except JbenchError as e:
                if page_no > 0 and e.code == ExitCode.NETWORK:
                    return list(issues.values()), False
                raise
            for i in page.issues:
                issues.setdefault(i.id, i)
            token = page.next_page_token
            if page.is_last or not token:
                return list(issues.values()), True
            if token in seen:
                break
            seen.add(token)
        return list(issues.values()), False

    async def list_issues(self, created: bool, projects: list[str]) -> IssueList:
        # names -> keys; only Jira-returned keys that pass PROJECT_RE reach the JQL
        resolved = [await resolve_project(self.adapter, p, aliases=self.aliases) for p in projects]
        projects = [r.project.key for r in resolved]
        notes = [n for r in resolved for n in r.notes]
        title = "Created by me" if created else "Assigned to me"
        changed: dict[str, bool] = {}
        window = (DONE_WINDOW if self.capabilities.get("done_window_field", True)
                  else DONE_WINDOW_FALLBACK)
        try:
            issues, complete = await self._collect(board_jql(created, projects, window))
        except JbenchError as e:
            if not (window == DONE_WINDOW and e.code == ExitCode.REJECTED
                    and "statusCategoryChangedDate" in e.message):
                raise
            issues, complete = await self._collect(
                board_jql(created, projects, DONE_WINDOW_FALLBACK))
            changed = {"done_window_field": False}
            self.capabilities.update(changed)
        return IssueList(issues=issues, complete=complete, title=title,
                         capabilities_changed=changed, warnings=notes)

    async def search(self, text: str) -> IssueList:
        esc = text.replace("\\", "\\\\").replace('"', '\\"')
        page = await self.adapter.search(f'text ~ "{esc}" ORDER BY updated DESC', None, 50)
        issues = list(page.issues)
        key = text.strip().upper()
        if ISSUE_RE.fullmatch(key):
            try:
                hit = await self.adapter.get_issue(key)
                issues = [hit] + [i for i in issues if i.id != hit.id]
            except JbenchError as e:
                if e.code != ExitCode.NOT_FOUND:
                    raise
        return IssueList(issues=issues, complete=True, truncated=not page.is_last,
                         title=f"Search: {text}")

    async def projects(self, all: bool) -> ProjectList:
        if all:
            out: list[Project] = []
            start = 0
            for _ in range(MAX_PAGES):
                batch, last = await self.adapter.list_projects(start)
                out += batch
                if last or not batch:
                    break
                start += len(batch)
            return ProjectList(projects=out)
        counts: dict[str, int] = {}
        by_key: dict[str, Project] = {}
        changed: dict[str, bool] = {}
        for created in (False, True):
            r = await self.list_issues(created, [])
            changed.update(r.capabilities_changed)
            for i in r.issues:
                by_key.setdefault(i.project.key, i.project)
                counts[i.project.key] = counts.get(i.project.key, 0) + 1
        keys = sorted(counts, key=lambda k: -counts[k])  # stable: ties keep first-seen order
        return ProjectList(projects=[by_key[k] for k in keys], capabilities_changed=changed)

    async def open(self, ref: str, site: str, env: Mapping[str, str]) -> Opened:
        key = ref.strip().upper()
        notes: list[str] = []
        if ref.strip().isascii() and ISSUE_RE.fullmatch(key):
            await self.adapter.get_issue(key)
            url = issue_url(site, key)
        else:
            found = await resolve_project(self.adapter, ref, aliases=self.aliases)
            url, notes = project_url(site, found.project.key), found.notes
        if url is None:
            raise JbenchError(ExitCode.INTERNAL, "internal", "cannot build a Jira URL")
        return Opened(url=url, launched=await open_url(url, env), warnings=notes)
