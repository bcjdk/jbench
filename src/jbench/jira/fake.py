import asyncio
import re
import time
from datetime import UTC, datetime, timedelta
from typing import Literal

from ..errors import ExitCode, JbenchError, unknown_outcome
from ..models import (
    FieldMeta,
    Issue,
    IssueRef,
    IssueTypeMeta,
    Project,
    SearchPage,
    TransitionMeta,
)

_CREATED_RE = re.compile(r"created >= -(\d+)m")


class FakeJira:
    def __init__(self, issues: list[Issue], projects: list[Project],
                 account_id: str = "557058:00000000-0000-0000-0000-0000000000aa",
                 display_name: str = "Example User", delay: float = 0.0,
                 blocking_delay: float = 0.0, page_size: int = 100,
                 issue_types: dict[str, list[IssueTypeMeta]] | None = None,
                 fields: dict[tuple[str, str], list[FieldMeta]] | None = None,
                 properties_supported: bool = True, default_assignee: dict[str, str | None] | None = None,
                 reject_assignee_me: set[str] | None = None,
                 required_server_fields: dict[str, list[str]] | None = None, search_lag: int = 0,
                 workflow: dict[str, list[TransitionMeta]] | None = None,
                 names: dict[str, str] | None = None, status_ids: bool = True):
        """`status_ids=False` stops the fake from *generating* status ids (a site that sends none);
        ids supplied explicitly on issues or transitions are always kept."""
        self.status_ids = status_ids  # False: behave like a site that sends no status ids
        self._ids: dict[str, str] = {}  # status name -> id, for issues/transitions without one
        for i in issues:
            if i.status_id is not None:
                self._ids.setdefault(i.status, i.status_id)
        for ts in (workflow or {}).values():
            for t in ts:
                if t.to_status_id is not None:
                    self._ids.setdefault(t.to_status, t.to_status_id)
        self.issues = [self._fill(i) for i in issues]
        self.projects = list(projects)
        self.account_id = account_id
        self.display_name = display_name
        self.names = {account_id: display_name} if names is None else dict(names)
        self.delay = delay
        self.blocking_delay = blocking_delay
        self.page_size = page_size
        self.jql_results: dict[str, list[Issue]] = {}
        self.calls: list[tuple] = []
        self._fail: dict[str, Exception] = {}
        self._fail_page: dict[int, Exception] = {}
        self.closed = False
        self.issue_type_meta = issue_types or {}
        self.field_meta = fields or {}
        self.properties_supported = properties_supported
        self.default_assignee = default_assignee or {}
        self.reject_assignee_me = reject_assignee_me or set()
        self.required_server_fields = required_server_fields or {}
        self.search_lag = search_lag
        self.now = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
        self.create_outcome: Literal["ok", "lost_after_create", "lost_before_create", "ack_unreadable"] = "ok"
        self.created: list[Issue] = []
        self.properties: dict[tuple[str, str], dict] = {}
        self.workflow = workflow or {}
        self.transition_outcome: Literal["ok", "lost_before", "lost_after"] = "ok"
        self.transitioned: list[tuple[str, str, dict]] = []
        self.post_functions: dict[str, dict] = {}
        self._lagged: dict[str, int] = {}  # issue key -> searches still hiding it

    def _sid(self, name: str) -> str | None:
        if not self.status_ids:
            return None
        if name not in self._ids:
            used = set(self._ids.values())
            n = len(used) + 1
            while f"s{n}" in used:  # never collide with an explicit id
                n += 1
            self._ids[name] = f"s{n}"
        return self._ids[name]

    def _fill(self, i: Issue) -> Issue:
        if i.status_id is not None or not self.status_ids:
            return i
        return i.model_copy(update={"status_id": self._sid(i.status)})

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
                return self._fill(i)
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
            if m := re.search(r"\bproject = ([A-Z][A-Z0-9_]*)", jql):
                found = [i for i in found if i.project.key == m.group(1)]
            if m := _CREATED_RE.search(jql):
                cutoff = self.now - timedelta(minutes=int(m.group(1)))
                found = [i for i in found if i.created and i.created >= cutoff]
            if "ORDER BY created DESC" in jql:
                found = sorted(found, key=lambda i: i.created or datetime.min.replace(tzinfo=UTC), reverse=True)
            hidden = {k for k, n in self._lagged.items() if n > 0}
            for k in hidden:
                self._lagged[k] -= 1
            found = [i for i in found if i.key not in hidden]
            if m := re.search(r'text ~ "([^"]*)"', jql):
                t = m.group(1).lower()
                found = [i for i in found if t in i.summary.lower()]
        start = int(page_token.removeprefix("tok")) if page_token else 0
        page_no = start // self.page_size
        if err := self._fail_page.pop(page_no, None):
            raise err
        end = start + self.page_size
        last = end >= len(found)
        return SearchPage(issues=[self._fill(i).model_copy(update={"subtasks": [], "links": []})
                                for i in found[start:end]],
                          next_page_token=None if last else f"tok{end}", is_last=last)

    async def issue_types(self, project_key: str) -> list[IssueTypeMeta]:
        await self._enter("issue_types", project_key)
        return list(self.issue_type_meta.get(project_key, []))

    async def create_fields(self, project_key: str, issuetype_id: str) -> list[FieldMeta]:
        await self._enter("create_fields", project_key, issuetype_id)
        return list(self.field_meta.get((project_key, issuetype_id), []))

    async def get_issue_property(self, key: str, prop: str) -> dict | None:
        await self._enter("get_issue_property", key, prop)
        return self.properties.get((key, prop))

    async def create_issue(self, fields: dict, properties: list[dict] | None) -> tuple[str, str]:
        await self._enter("create_issue", fields, properties)
        outcome, self.create_outcome = self.create_outcome, "ok"
        if outcome == "lost_before_create":
            raise unknown_outcome("?")
        project = fields["project"]["key"]
        errors: dict[str, str] = {}
        if properties and not self.properties_supported:
            errors["properties"] = "Field 'properties' cannot be set"
        assignee = fields.get("assignee", ...)
        if isinstance(assignee, dict) and assignee.get("accountId") == self.account_id \
                and project in self.reject_assignee_me:
            errors["assignee"] = "User cannot be assigned issues in this project"
        errors.update({f: f"{f} is required" for f in self.required_server_fields.get(project, [])
                       if f not in fields})
        if errors:
            raise JbenchError(ExitCode.REJECTED, "rejected", "Jira rejected the request: " + "; ".join(errors),
                              field_errors=errors)
        if assignee is ...:
            who = self.default_assignee.get(project)
        else:
            who = assignee.get("accountId") if isinstance(assignee, dict) else None
        n = 1 + max([int(i.key.rsplit("-", 1)[1]) for i in self.issues if i.project.key == project], default=0)
        n_id = 1 + max([int(i.id) for i in self.issues if i.id.isdigit()], default=10099)
        meta = next((t for t in self.issue_type_meta.get(project, [])
                     if t.id == (fields.get("issuetype") or {}).get("id")), None)
        parent = fields.get("parent")
        proj = next((p for p in self.projects if p.key == project), Project(id="0", key=project, name=project))
        issue = Issue(
            id=str(n_id), key=f"{project}-{n}", summary=fields.get("summary", ""), status="To Do",
            status_category="new", status_id=self._sid("To Do"), issue_type=meta.name if meta else "Task",
            hierarchy_level=meta.hierarchy_level if meta else 0, project=proj,
            parent=IssueRef(key=parent["key"], relation="parent") if isinstance(parent, dict) else None,
            assignee_account_id=who, assignee_name=self.names.get(who) if who else None,
            creator_account_id=self.account_id, updated=self.now, created=self.now)
        self.issues.append(issue)
        self.created.append(issue)
        for p in properties or []:
            self.properties[(issue.key, p["key"])] = p["value"]
        if self.search_lag:
            self._lagged[issue.key] = self.search_lag
        if outcome == "lost_after_create":
            raise unknown_outcome("?")
        if outcome == "ack_unreadable":
            raise JbenchError(ExitCode.ACKED_DETAILS_UNAVAILABLE, "ack_unreadable",
                              "Jira accepted the request but the response was unreadable; check Jira")
        return issue.id, issue.key

    async def aclose(self) -> None:
        self.closed = True

    def _locate(self, key: str) -> tuple[int, Issue]:
        for idx, i in enumerate(self.issues):
            if i.key == key:
                return idx, i
        raise JbenchError(ExitCode.NOT_FOUND, "not_found", f"issue {key} not found")

    def move(self, key: str, status: str, category: str) -> None:
        idx, issue = self._locate(key)
        self.issues[idx] = issue.model_copy(update={"status": status, "status_category": category,
                                                    "status_id": self._sid(status)})

    async def transitions(self, key: str) -> list[TransitionMeta]:
        await self._enter("transitions", key)
        _, issue = self._locate(key)
        return [self._fill_to(t) for t in self.workflow.get(issue.status, [])]

    def _fill_to(self, t: TransitionMeta) -> TransitionMeta:
        if t.to_status_id is not None or not self.status_ids:
            return t
        return t.model_copy(update={"to_status_id": self._sid(t.to_status)})

    async def transition_issue(self, key: str, transition_id: str, fields: dict) -> None:
        await self._enter("transition_issue", key, transition_id, fields)
        outcome, self.transition_outcome = self.transition_outcome, "ok"
        if outcome == "lost_before":
            raise unknown_outcome("?")
        idx, issue = self._locate(key)
        t = next((t for t in self.workflow.get(issue.status, []) if t.id == transition_id), None)
        if t is None:
            raise JbenchError(
                ExitCode.REJECTED, "rejected",
                f"Jira rejected the request: Transition id '{transition_id}' is not valid for this issue.",
                field_errors={})
        errors = {f.field_id: f"{f.name} is required" for f in t.fields
                  if f.required and f.field_id not in fields}
        if errors:
            raise JbenchError(ExitCode.REJECTED, "rejected",
                              "Jira rejected the request: " + "; ".join(f"{k}: {v}" for k, v in errors.items()),
                              field_errors=errors)
        update = {"status": t.to_status, "status_category": t.to_category, "updated": self.now,
                  "status_id": self._fill_to(t).to_status_id}
        post = self.post_functions.get(transition_id, {})
        if "status" in post and "status_id" not in post:
            update["status_id"] = self._sid(post["status"])
        update.update(post)
        self.issues[idx] = issue.model_copy(update=update)
        self.transitioned.append((key, transition_id, dict(fields)))
        if outcome == "lost_after":
            raise unknown_outcome("?")

    async def list_projects(self, start_at: int = 0, query: str | None = None) -> tuple[list[Project], bool]:
        await self._enter("list_projects", start_at, *([query] if query is not None else []))
        found = self.projects
        if query is not None:  # assumed Jira Cloud semantics (register V31): key/name substring, lower()
            q = query.lower()
            found = [p for p in found if q in p.key.lower() or q in p.name.lower()]
        end = start_at + self.page_size
        return found[start_at:end], end >= len(found)
