"""REST client: Basic auth, never follows redirects, never retries non-idempotent requests."""
import asyncio
import math
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any
from urllib.parse import quote

import httpx

from ..errors import ExitCode, JbenchError
from ..links import sanitize
from ..models import Issue, IssueRef, Project, SearchPage
from ..trust import validate_account_id

_NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
_MAX_ATTEMPTS = 3
_MAX_WAIT = 30.0


def _detail(r: httpx.Response) -> str:
    try:
        body = r.json()
    except ValueError:
        return ""
    if not isinstance(body, dict):
        return ""
    msgs = body.get("errorMessages")
    parts = [str(m) for m in msgs] if isinstance(msgs, list) else []
    if isinstance(body.get("errors"), dict):
        parts += [f"{k}: {v}" for k, v in body["errors"].items()]
    return sanitize("; ".join(parts))[:500]


def _retry_after(r: httpx.Response) -> float:
    try:
        v = float(r.headers.get("Retry-After", "1"))
    except ValueError:
        return 1.0
    if math.isnan(v):
        return 1.0
    return min(max(v, 0.0), _MAX_WAIT)


def _check_request(path: str, kw: dict) -> None:
    """Programming-error guards: the path must not change host; kw must not override trust settings."""
    head = path.split("?", 1)[0].split("#", 1)[0]
    if (not path.startswith("/") or path.startswith("//") or "@" in head or "\\" in head
            or any(ord(c) < 0x20 or ord(c) == 0x7F for c in path)):
        raise ValueError(f"invalid request path: {path!r}")
    if {"follow_redirects", "auth"} & kw.keys() or "authorization" in httpx.Headers(kw.get("headers")):
        raise ValueError("request may not override client trust settings")


def _s(v: Any) -> str:
    return sanitize(v) if isinstance(v, str) else ""


def project_from_json(d: dict) -> Project:
    return Project(id=_s(str(d["id"])), key=_s(d["key"]), name=_s(d.get("name")))


def _ref(d: dict, relation: str = "") -> IssueRef:
    return IssueRef(key=_s(d["key"]), summary=_s((d.get("fields") or {}).get("summary")), relation=relation)


def _time(s: str) -> datetime:
    try:
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S.%f%z")
    except ValueError:
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S%z")


def _account(d: dict | None) -> str | None:
    return validate_account_id(d["accountId"]) if d else None


def issue_from_json(d: dict) -> Issue:
    f = d["fields"]
    cat = ((f["status"].get("statusCategory") or {}).get("key"))
    links = []
    for lk in f.get("issuelinks") or []:
        if "outwardIssue" in lk:
            links.append(_ref(lk["outwardIssue"], _s(lk["type"].get("outward"))))
        elif "inwardIssue" in lk:
            links.append(_ref(lk["inwardIssue"], _s(lk["type"].get("inward"))))
    return Issue(
        id=_s(str(d["id"])), key=_s(d["key"]), summary=_s(f["summary"]), status=_s(f["status"]["name"]),
        status_category=cat if cat in ("new", "indeterminate", "done") else "unknown",
        issue_type=_s(f["issuetype"]["name"]), hierarchy_level=f["issuetype"].get("hierarchyLevel"),
        project=project_from_json(f["project"]),
        parent=_ref(f["parent"], "parent") if f.get("parent") else None,
        assignee_account_id=_account(f.get("assignee")), creator_account_id=_account(f.get("creator")),
        updated=_time(f["updated"]),
        subtasks=[_ref(x, "subtask") for x in f.get("subtasks") or []], links=links)


_LIST_FIELDS = ["summary", "status", "issuetype", "project", "parent", "assignee", "creator", "updated"]


class RestJira:
    def __init__(self, api_base: str, email: str, token: str,
                 transport: httpx.AsyncBaseTransport | None = None,
                 on_auth_failure: Callable[[int], None] | None = None,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep):
        self._base = api_base.rstrip("/")
        self._on_auth_failure = on_auth_failure
        self._sleep = sleep
        self._client = httpx.AsyncClient(auth=httpx.BasicAuth(email, token), transport=transport,
                                         follow_redirects=False, timeout=20.0,
                                         headers={"Accept": "application/json"})

    async def aclose(self) -> None:
        await self._client.aclose()

    async def myself(self) -> tuple[str, str]:
        d = await self._request("GET", "/rest/api/3/myself", idempotent=True)
        return validate_account_id(d["accountId"]), _s(d.get("displayName"))

    async def get_issue(self, key: str) -> Issue:
        fields = ",".join([*_LIST_FIELDS, "subtasks", "issuelinks"])
        d = await self._request("GET", f"/rest/api/3/issue/{quote(key, safe='')}?fields={fields}", idempotent=True)
        return issue_from_json(d)

    async def get_project(self, key: str) -> Project:
        return project_from_json(
            await self._request("GET", f"/rest/api/3/project/{quote(key, safe='')}", idempotent=True))

    async def search(self, jql: str, page_token: str | None = None, max_results: int = 100) -> SearchPage:
        body: dict[str, Any] = {"jql": jql, "fields": _LIST_FIELDS, "maxResults": max_results}
        if page_token:
            body["nextPageToken"] = page_token
        d = await self._request("POST", "/rest/api/3/search/jql", idempotent=True, json=body)
        token = d.get("nextPageToken")
        if token is not None and not isinstance(token, str):
            raise JbenchError(ExitCode.NETWORK, "bad_response", "Jira returned an unreadable response")
        token = _s(token) or None
        if d.get("isLast") is False and not token:
            raise JbenchError(ExitCode.NETWORK, "bad_response", "Jira returned an incomplete page without a continuation token")
        return SearchPage(issues=[issue_from_json(i) for i in d.get("issues", [])],
                          next_page_token=token, is_last=bool(d.get("isLast", True)) or not token)

    async def list_projects(self, start_at: int = 0) -> tuple[list[Project], bool]:
        d = await self._request("GET", f"/rest/api/3/project/search?startAt={start_at}&maxResults=50",
                                idempotent=True)
        return [project_from_json(p) for p in d.get("values", [])], bool(d.get("isLast", True))

    async def _request(self, method: str, path: str, *, idempotent: bool, **kw) -> Any:
        _check_request(path, kw)
        for attempt in range(1, _MAX_ATTEMPTS + 1):
            try:
                r = await self._client.request(method, self._base + path, **kw)
            except _NOT_SENT:
                raise JbenchError(ExitCode.NETWORK, "network", "could not connect to Jira") from None
            except httpx.RequestError:
                if idempotent:
                    raise JbenchError(ExitCode.NETWORK, "network", "network error talking to Jira") from None
                raise JbenchError(ExitCode.UNKNOWN_OUTCOME, "unknown_outcome",
                                  "the request may or may not have been applied; check Jira before retrying") from None
            if r.status_code == 429:
                # 429 means not processed, but only reads are retried automatically.
                if idempotent and attempt < _MAX_ATTEMPTS:
                    await self._sleep(_retry_after(r))
                    continue
                raise JbenchError(ExitCode.NETWORK, "rate_limited", "Jira rate limit reached; try again later")
            return self._map(r, idempotent)
        raise AssertionError("unreachable")

    def _map(self, r: httpx.Response, idempotent: bool) -> Any:
        s = r.status_code
        if s < 300:
            if not r.content:
                return None
            try:
                return r.json()
            except ValueError:
                if idempotent:
                    raise JbenchError(ExitCode.NETWORK, "bad_response",
                                      "Jira returned an unreadable response") from None
                raise JbenchError(ExitCode.ACKED_DETAILS_UNAVAILABLE, "bad_response",
                                  "Jira accepted the request but the response was unreadable; check Jira") from None
        d = _detail(r)
        msg = lambda base: f"{base}: {d}" if d else base
        if 300 <= s < 400:
            raise JbenchError(ExitCode.AUTH, "redirect_refused", "Jira redirected the request; refusing to follow")
        if s == 401:
            if self._on_auth_failure:
                self._on_auth_failure(401)
            raise JbenchError(ExitCode.AUTH, "auth_failed", "authentication failed; run `jbench init`")
        if s == 403:
            raise JbenchError(ExitCode.PERMISSION, "permission_denied", msg("permission denied"))
        if s == 404:
            raise JbenchError(ExitCode.NOT_FOUND, "not_found", msg("not found"))
        if s == 409:
            raise JbenchError(ExitCode.CONFLICT, "conflict", msg("conflict"))
        if 400 <= s < 500:
            raise JbenchError(ExitCode.REJECTED, "rejected", msg("Jira rejected the request"))
        if idempotent:
            raise JbenchError(ExitCode.NETWORK, "server_error", f"Jira server error (HTTP {s})")
        raise JbenchError(ExitCode.UNKNOWN_OUTCOME, "unknown_outcome",
                          f"Jira returned HTTP {s}; the request may or may not have been applied")
