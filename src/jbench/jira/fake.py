import asyncio
import re
import time

from ..errors import ExitCode, JbenchError
from ..models import Issue, Project, SearchPage


class FakeJira:
    def __init__(self, issues: list[Issue], projects: list[Project],
                 account_id: str = "557058:00000000-0000-0000-0000-0000000000aa",
                 display_name: str = "Example User", delay: float = 0.0,
                 blocking_delay: float = 0.0, page_size: int = 100):
        self.issues = list(issues)
        self.projects = list(projects)
        self.account_id = account_id
        self.display_name = display_name
        self.delay = delay
        self.blocking_delay = blocking_delay
        self.page_size = page_size
        self.jql_results: dict[str, list[Issue]] = {}
        self.calls: list[tuple] = []
        self._fail: dict[str, Exception] = {}
        self._fail_page: dict[int, Exception] = {}
        self.closed = False

    def fail_next(self, method: str, error: Exception) -> None:
        self._fail[method] = error

    def fail_on_page(self, n: int, error: Exception) -> None:
        self._fail_page[n] = error

    async def _enter(self, method: str, *args) -> None:
        self.calls.append((method, *args))
        if self.blocking_delay:
            time.sleep(self.blocking_delay)  # noqa: ASYNC251 - deliberately blocks the loop to test responsiveness
        if self.delay:
            await asyncio.sleep(self.delay)
        if err := self._fail.pop(method, None):
            raise err

    async def myself(self) -> tuple[str, str]:
        await self._enter("myself")
        return self.account_id, self.display_name

    async def get_issue(self, key: str) -> Issue:
        await self._enter("get_issue", key)
        for i in self.issues:
            if i.key == key:
                return i
        raise JbenchError(ExitCode.NOT_FOUND, "not_found", f"issue {key} not found")

    async def get_project(self, key: str) -> Project:
        await self._enter("get_project", key)
        for p in self.projects:
            if p.key == key:
                return p
        raise JbenchError(ExitCode.NOT_FOUND, "not_found", f"project {key} not found")

    async def search(self, jql: str, page_token: str | None = None,
                     max_results: int = 100) -> SearchPage:
        await self._enter("search", jql, page_token)
        if jql in self.jql_results:
            found = self.jql_results[jql]
        else:
            found = self.issues
            if "creator = currentUser()" in jql:
                found = [i for i in found if i.creator_account_id == self.account_id]
            elif "assignee = currentUser()" in jql:
                found = [i for i in found if i.assignee_account_id == self.account_id]
            if m := re.search(r'text ~ "([^"]*)"', jql):
                t = m.group(1).lower()
                found = [i for i in found if t in i.summary.lower()]
        start = int(page_token.removeprefix("tok")) if page_token else 0
        page_no = start // self.page_size
        if err := self._fail_page.pop(page_no, None):
            raise err
        end = start + self.page_size
        last = end >= len(found)
        return SearchPage(issues=[i.model_copy(update={"subtasks": [], "links": []}) for i in found[start:end]],
                          next_page_token=None if last else f"tok{end}", is_last=last)

    async def aclose(self) -> None:
        self.closed = True

    async def list_projects(self, start_at: int = 0) -> tuple[list[Project], bool]:
        await self._enter("list_projects", start_at)
        end = start_at + self.page_size
        return self.projects[start_at:end], end >= len(self.projects)
