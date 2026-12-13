"""REST client: Basic auth, never follows redirects, never retries non-idempotent requests."""
import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from ..errors import ExitCode, JbenchError
from ..links import sanitize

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
    parts = [str(m) for m in body.get("errorMessages") or []]
    if isinstance(body.get("errors"), dict):
        parts += [f"{k}: {v}" for k, v in body["errors"].items()]
    return sanitize("; ".join(parts))[:500]


def _retry_after(r: httpx.Response) -> float:
    try:
        return min(max(float(r.headers.get("Retry-After", "1")), 0.0), _MAX_WAIT)
    except ValueError:
        return 1.0


def _check_request(path: str, kw: dict) -> None:
    """Programming-error guards: the path must not change host; kw must not override trust settings."""
    head = path.split("?", 1)[0].split("#", 1)[0]
    if (not path.startswith("/") or path.startswith("//") or "@" in head or "\\" in head
            or any(ord(c) < 0x20 or ord(c) == 0x7F for c in path)):
        raise ValueError(f"invalid request path: {path!r}")
    if {"follow_redirects", "auth"} & kw.keys() or any(
            k.lower() == "authorization" for k in kw.get("headers") or {}):
        raise ValueError("request may not override client trust settings")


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

    async def _request(self, method: str, path: str, *, idempotent: bool, **kw) -> Any:
        _check_request(path, kw)
        for attempt in range(1, _MAX_ATTEMPTS + 1):
            try:
                r = await self._client.request(method, self._base + path, **kw)
            except _NOT_SENT:
                raise JbenchError(ExitCode.NETWORK, "network", "could not connect to Jira") from None
            except httpx.TransportError:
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
            return r.json() if r.content else None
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
