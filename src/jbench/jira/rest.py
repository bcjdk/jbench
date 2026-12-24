"""REST client: Basic auth, never follows redirects, never retries non-idempotent requests."""
import asyncio
import functools
import math
import re
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any
from urllib.parse import quote

import httpx

from ..config import ACCOUNT_RE
from ..errors import ExitCode, JbenchError
from ..links import ISSUE_RE, sanitize
from ..models import (
    AllowedValue,
    FieldMeta,
    Issue,
    IssueRef,
    IssueTypeMeta,
    Project,
    SearchPage,
    TransitionMeta,
)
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


def _status_id(d: Any) -> str | None:
    """A status id only if Jira sent a non-empty string; anything else is unknown, never guessed."""
    v = d.get("id") if isinstance(d, dict) else None
    return _s(v) or None if isinstance(v, str) else None


def _bad_response() -> JbenchError:
    return JbenchError(ExitCode.NETWORK, "bad_response", "Jira returned an unreadable response")


def _obj(d: Any) -> dict:
    if not isinstance(d, dict):
        raise _bad_response()
    return d


def _mapping[**P, T](fn: Callable[P, T]) -> Callable[P, T]:
    """Malformed Jira JSON is a bad response (exit 11), never an internal error."""
    @functools.wraps(fn)
    def wrapper(*a: P.args, **kw: P.kwargs) -> T:
        try:
            return fn(*a, **kw)
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):  # incl. ValidationError
            raise _bad_response() from None
    return wrapper


@_mapping
def project_from_json(d: dict) -> Project:
    return Project(id=_s(str(d["id"])), key=_s(d["key"]), name=_s(d.get("name")))


def _ref(d: dict, relation: str = "") -> IssueRef:
    return IssueRef(key=_s(d["key"]), summary=_s((d.get("fields") or {}).get("summary")), relation=relation)


def _time(s: str) -> datetime:
    try:
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S.%f%z")
    except ValueError:
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S%z")


def _optional_time(v: Any) -> datetime | None:
    """`created` is optional: an unparseable value is unknown, not a bad page."""
    try:
        return _time(v) if isinstance(v, str) else None
    except ValueError:
        return None


def _account(d: Any) -> str | None:
    """A missing or invalid user id is unknown (None), never an auth failure."""
    v = d.get("accountId") if isinstance(d, dict) else None
    return v if isinstance(v, str) and ACCOUNT_RE.fullmatch(v) else None


def _display_name(d: Any) -> str | None:
    """Only a valid account has a trustworthy display name; untrusted text is sanitized."""
    v = d.get("displayName") if _account(d) is not None else None
    return (_s(v) or None) if isinstance(v, str) else None


@_mapping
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
        status_id=_status_id(f["status"]),
        status_category=cat if cat in ("new", "indeterminate", "done") else "unknown",
        issue_type=_s(f["issuetype"]["name"]), hierarchy_level=f["issuetype"].get("hierarchyLevel"),
        project=project_from_json(f["project"]),
        parent=_ref(f["parent"], "parent") if f.get("parent") else None,
        assignee_account_id=_account(f.get("assignee")), assignee_name=_display_name(f.get("assignee")),
        creator_account_id=_account(f.get("creator")),
        updated=_time(f["updated"]),
        created=_optional_time(f.get("created")),
        priority=(_s(f["priority"].get("name")) or None) if isinstance(f.get("priority"), dict) else None,
        subtasks=[_ref(x, "subtask") for x in f.get("subtasks") or []], links=links)


_LIST_FIELDS = ["summary", "status", "issuetype", "project", "parent", "assignee", "creator", "updated", "priority", "created"]

_FIELD_ID_RE = re.compile(r"[A-Za-z0-9_.-]{1,64}")


def _field_errors(r: httpx.Response) -> dict[str, str]:
    """Untrusted: keep only plain-identifier keys, sanitize values."""
    try:
        errs = r.json().get("errors")
    except (ValueError, AttributeError):
        return {}
    if not isinstance(errs, dict):
        return {}
    return {k: _s(v) for k, v in errs.items() if isinstance(k, str) and _FIELD_ID_RE.fullmatch(k)}


def _page_items(d: dict, *keys: str) -> list:
    for k in (*keys, "values"):
        if isinstance(d.get(k), list):
            return d[k]
    raise _bad_response()


@_mapping
def issue_type_from_json(d: dict) -> IssueTypeMeta:
    return IssueTypeMeta(id=_s(str(d["id"])), name=_s(d["name"]), subtask=bool(d.get("subtask", False)),
                         hierarchy_level=d.get("hierarchyLevel"))


@_mapping
def field_from_json(d: dict) -> FieldMeta:
    sc = d.get("schema") or {}
    return FieldMeta(
        field_id=_s(d["fieldId"]), name=_s(d.get("name")), required=bool(d.get("required", False)),
        has_default=bool(d.get("hasDefaultValue", False)), schema_type=_s(sc.get("type")),
        items=_s(sc.get("items")) or None, system=_s(sc.get("system")) or None,
        custom=_s(sc.get("custom")) or None,
        allowed_values=[AllowedValue(id=_s(str(a["id"])), name=_s(a.get("name") or a.get("value")))
                        for a in d.get("allowedValues") or [] if isinstance(a, dict) and "id" in a])


def _validate_transition_field(v: Any) -> None:
    if not isinstance(v, dict):
        raise _bad_response()
    if "name" in v and v["name"] is not None and not isinstance(v["name"], str):
        raise _bad_response()
    if "required" in v and not isinstance(v["required"], bool):
        raise _bad_response()
    if "hasDefaultValue" in v and not isinstance(v["hasDefaultValue"], bool):
        raise _bad_response()
    if "schema" in v:
        sc = v["schema"]
        if not isinstance(sc, dict):
            raise _bad_response()
        for k in ("type", "items", "system", "custom"):
            if k in sc and sc[k] is not None and not isinstance(sc[k], str):
                raise _bad_response()
    if "allowedValues" in v:
        vals = v["allowedValues"]
        if not isinstance(vals, list):
            raise _bad_response()
        for a in vals:
            if not isinstance(a, dict) or not isinstance(a.get("id"), str):
                raise _bad_response()
            for k in ("name", "value"):
                if k in a and a[k] is not None and not isinstance(a[k], str):
                    raise _bad_response()
            if not (isinstance(a.get("name"), str) or isinstance(a.get("value"), str)):
                raise _bad_response()


@_mapping
def transition_from_json(d: dict) -> TransitionMeta:
    if not isinstance(d, dict):
        raise _bad_response()
    to = d.get("to")
    if (not isinstance(d.get("id"), str) or not isinstance(d.get("name"), str)
            or not isinstance(to, dict) or not isinstance(to.get("name"), str)):
        raise _bad_response()
    fields = d.get("fields", {})
    if not isinstance(fields, dict):
        raise _bad_response()
    for v in fields.values():
        _validate_transition_field(v)
    sc = to.get("statusCategory")
    cat = sc.get("key") if isinstance(sc, dict) else None
    return TransitionMeta(
        id=_s(d["id"]), name=_s(d["name"]), to_status=_s(to["name"]),
        to_category=cat if cat in ("new", "indeterminate", "done") else "unknown",
        to_status_id=_status_id(to),
        fields=[field_from_json({**v, "fieldId": k}) for k, v in fields.items()],
    )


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
        d = _obj(await self._request("GET", "/rest/api/3/myself", idempotent=True))
        return validate_account_id(d.get("accountId")), _s(d.get("displayName"))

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
        d = _obj(await self._request("POST", "/rest/api/3/search/jql", idempotent=True, json=body))
        token = d.get("nextPageToken")
        if token is not None and not isinstance(token, str):
            raise _bad_response()
        token = _s(token) or None
        if d.get("isLast") is False and not token:
            raise JbenchError(ExitCode.NETWORK, "bad_response", "Jira returned an incomplete page without a continuation token")
        issues = d.get("issues", [])
        if not isinstance(issues, list):
            raise _bad_response()
        return SearchPage(issues=[issue_from_json(i) for i in issues],
                          next_page_token=token, is_last=bool(d.get("isLast", True)) or not token)

    async def list_projects(self, start_at: int = 0, query: str | None = None) -> tuple[list[Project], bool]:
        params: dict[str, Any] = {"startAt": start_at, "maxResults": 50}
        if query is not None:
            params["query"] = query  # untrusted user text: only ever an encoded query value
        d = _obj(await self._request("GET", "/rest/api/3/project/search", idempotent=True, params=params))
        values = d.get("values", [])
        if not isinstance(values, list):
            raise _bad_response()
        return [project_from_json(p) for p in values], bool(d.get("isLast", True))

    async def create_issue(self, fields: dict, properties: list[dict] | None) -> tuple[str, str]:
        body: dict[str, Any] = {"fields": fields}
        if properties is not None:
            body["properties"] = properties
        d = await self._request("POST", "/rest/api/3/issue", idempotent=False, json=body)
        if not (isinstance(d, dict) and isinstance(d.get("id"), str) and isinstance(d.get("key"), str)
                and ISSUE_RE.fullmatch(d["key"])):
            # 2xx: the issue may exist, so this is never a retry-safe bad_response.
            raise JbenchError(ExitCode.ACKED_DETAILS_UNAVAILABLE, "ack_unreadable",
                              "Jira accepted the request but the response was unreadable; check Jira")
        return _s(d["id"]), _s(d["key"])

    async def _paged(self, path: str, *keys: str) -> list:
        out: list = []
        while True:
            d = _obj(await self._request("GET", f"{path}?startAt={len(out)}&maxResults=50", idempotent=True))
            items = _page_items(d, *keys)
            out += items
            total = d.get("total")
            if not items or not isinstance(total, int) or len(out) >= total:
                return out

    async def issue_types(self, project_key: str) -> list[IssueTypeMeta]:
        path = f"/rest/api/3/issue/createmeta/{quote(project_key, safe='')}/issuetypes"
        return [issue_type_from_json(t) for t in await self._paged(path, "issueTypes")]

    async def create_fields(self, project_key: str, issuetype_id: str) -> list[FieldMeta]:
        path = f"/rest/api/3/issue/createmeta/{quote(project_key, safe='')}/issuetypes/{quote(issuetype_id, safe='')}"
        return [field_from_json(f) for f in await self._paged(path, "fields")]

    async def get_issue_property(self, key: str, prop: str) -> dict | None:
        try:
            d = await self._request(
                "GET", f"/rest/api/3/issue/{quote(key, safe='')}/properties/{quote(prop, safe='')}", idempotent=True)
        except JbenchError as e:
            if e.code == ExitCode.NOT_FOUND:
                return None
            raise
        v = _obj(d).get("value")
        if not isinstance(v, dict):
            raise _bad_response()
        return v

    async def transitions(self, key: str) -> list[TransitionMeta]:
        d = _obj(await self._request(
            "GET", f"/rest/api/3/issue/{quote(key, safe='')}/transitions?expand=transitions.fields",
            idempotent=True))
        items = d.get("transitions")
        if not isinstance(items, list):
            raise _bad_response()
        return [transition_from_json(t) for t in items]

    async def transition_issue(self, key: str, transition_id: str, fields: dict) -> None:
        body: dict[str, Any] = {"transition": {"id": transition_id}}
        if fields:
            body["fields"] = fields
        try:
            await self._request(
                "POST", f"/rest/api/3/issue/{quote(key, safe='')}/transitions", idempotent=False, json=body)
        except JbenchError as e:
            if e.code == ExitCode.ACKED_DETAILS_UNAVAILABLE:
                return
            raise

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
                raise JbenchError(ExitCode.ACKED_DETAILS_UNAVAILABLE, "ack_unreadable",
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
            extra = {"field_errors": _field_errors(r)} if s == 400 else {}
            raise JbenchError(ExitCode.REJECTED, "rejected", msg("Jira rejected the request"), **extra)
        if idempotent:
            raise JbenchError(ExitCode.NETWORK, "server_error", f"Jira server error (HTTP {s})")
        raise JbenchError(ExitCode.UNKNOWN_OUTCOME, "unknown_outcome",
                          f"Jira returned HTTP {s}; the request may or may not have been applied")
