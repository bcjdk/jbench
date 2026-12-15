"""Background sync for the workspace (design §4.6): cache-backed start, identity check, refresh.

Never raises out of its loop; never shows, fetches or caches data before the token's account
is verified against the configured one.
"""
import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from ..cache import Snapshot, load_snapshot, save_snapshot
from ..context import IDENTITY_CHANGED, AppContext
from ..errors import ExitCode, JbenchError
from ..executor import remember_capabilities
from ..links import sanitize
from ..services.workload import WorkloadService
from ..store import BoardStore

BACKOFF_START, BACKOFF_MAX = 60, 600
BLOCKED = "blocked: token belongs to a different account — run jbench init"
AUTH_FAILED = "auth failed — run jbench init"
IDENTITY_FAILED = "identity check failed"


def _ago(secs: float) -> str:
    s = max(0, int(secs))
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m"
    if s < 86400:
        return f"{s // 3600}h"
    return f"{s // 86400}d"


class Syncer:
    def __init__(self, ctx: AppContext, store: BoardStore, interval: int,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                 clock: Callable[[], float] = time.monotonic,
                 now: Callable[[], datetime] = lambda: datetime.now(UTC)):
        self.ctx, self.store, self.interval = ctx, store, interval
        ctx.store = store  # the context blocks and clears the board on an identity mismatch
        self.sleep, self.clock, self.now = sleep, clock, now
        self._paused = False  # auth failed: wait for a manual refresh
        self._stopped = False
        self._failures = 0
        self._identity_error: str | None = None
        self._last_ok: float | None = None  # clock() of the last complete refresh
        self._next_at: float | None = None
        self._inflight: asyncio.Future | None = None
        self._wake = asyncio.Event()
        self.on_warning: Callable[[str], None] | None = None  # set by the app: console log

    # -- public ---------------------------------------------------------------------------
    async def start(self) -> None:
        """Show the cached snapshot (stale), then verify identity and refresh once."""
        with contextlib.suppress(Exception):  # a cache problem is just a cold start
            cfg = self.ctx.require_config()
            if cfg.cache.enabled and (snap := await asyncio.to_thread(load_snapshot, cfg.identity)):
                self.store.load_snapshot(snap)
        await self._shared(manual=False)

    async def run_forever(self) -> None:
        await self.start()
        while not self._done():
            woken = await self._wait(None if self._paused else self._delay())
            if self._done():
                break
            if not woken:  # timer fired; a manual refresh already ran when woken
                await self._shared(manual=False)

    async def refresh_now(self) -> None:
        """Single-flight: joins a running refresh instead of starting another. After an auth
        failure it re-reads config and token (ctx.reset) and resumes the loop."""
        if self._done():
            return
        try:
            await self._shared(manual=True)
        finally:
            self._wake.set()  # the loop restarts its timer from now

    def stop(self) -> None:
        self._stopped = True
        if self._inflight is not None:
            self._inflight.cancel()
        self._wake.set()

    def status(self) -> str:
        st = self.store
        if st.state == "blocked":
            changed = self.ctx.identity_blocked == IDENTITY_CHANGED
            return f"blocked: {IDENTITY_CHANGED}" if changed else BLOCKED
        if self._identity_error is not None:
            return f"{IDENTITY_FAILED}: {self._identity_error} · retrying"
        if st.state == "auth_failed":
            return AUTH_FAILED
        if st.state == "failed":
            if self._next_at is None:
                left = ""
            elif self._next_at - self.clock() <= 0:
                left = "…"  # the retry is in flight
            else:
                left = f" in {_ago(self._next_at - self.clock())}"
            return f"refresh failed: {st.error} · retrying{left}"
        if st.synced_at is None:
            return "partial · not yet synced" if st.state == "partial" else "loading"
        ago = f"synced {_ago((self.now() - st.synced_at).total_seconds())} ago"
        if st.state == "partial":
            return f"partial · {ago}"
        overdue = self._last_ok is not None and self.clock() - self._last_ok > 2 * self.interval
        if st.state == "stale" or overdue:
            return f"stale · {ago}"
        return ago

    # -- internals ------------------------------------------------------------------------
    def _done(self) -> bool:
        return self._stopped or self.ctx.identity_blocked is not None

    def _delay(self) -> float:
        if not self._failures:
            return self.interval
        backoff = min(BACKOFF_MAX, BACKOFF_START * 2 ** (self._failures - 1))
        return max(self.interval, backoff)

    async def _wait(self, delay: float | None) -> bool:
        """Sleep `delay` (None: until woken). True when woken by refresh_now()/stop()."""
        self._wake.clear()
        self._next_at = None if delay is None else self.clock() + delay
        waker = asyncio.ensure_future(self._wake.wait())
        tasks = {waker} if delay is None else {waker, asyncio.ensure_future(self.sleep(delay))}
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
        return waker.done() and not waker.cancelled()

    async def _shared(self, manual: bool) -> None:
        if self._inflight is None or self._inflight.done():
            self._inflight = asyncio.ensure_future(self._attempt(manual))
        # shield: one cancelled caller (e.g. a cancelled console command) must not kill the
        # refresh other callers are waiting on; stop() cancels it explicitly.
        await asyncio.shield(self._inflight)

    async def _attempt(self, manual: bool) -> None:
        try:
            if self._paused:
                if not manual:
                    return
                await self._resume()
            if not self.ctx.identity_verified:
                await self._verify()
            await self._refresh()
            self._failures = 0
            return
        except JbenchError as e:
            if e.category == "identity_mismatch":
                return  # ctx.ensure_verified/reset already blocked (or deliberately skipped: a reset intervened)
            if e.code == ExitCode.AUTH:
                self._paused, self._identity_error = True, None
                self.store.fail("auth_failed", sanitize(e.message))
                return
            reason = sanitize(e.message)
        except Exception as e:  # noqa: BLE001 - the sync loop must never take down the app
            reason = f"unexpected error: {sanitize(str(e))}"
        self._failures += 1
        if self.ctx.identity_verified:
            self.store.fail("failed", reason)
        else:
            self._identity_error = reason

    async def _resume(self) -> None:
        self.ctx.config_or_none()  # loaded, so reset() can tell whether the account changed
        await self.ctx.reset()  # waits for an in-flight write (write_lock)
        self._paused = False
        if self.ctx.identity_blocked:  # the config now names another account (D7)
            raise JbenchError(ExitCode.AUTH, "identity_mismatch", self.ctx.identity_blocked)
        await asyncio.to_thread(self.ctx.require_config)

    async def _verify(self) -> None:
        await self.ctx.ensure_verified()  # shared with writes: one GET /myself per context
        self._identity_error = None

    async def _reread(self, adapter, account_id: str) -> None:
        """D10: an acked issue omitted by a complete collection may be search-index lag or may
        have moved on; read it once and keep it only if it is still mine."""
        for key in self.store.take_rereads():
            token = self.store.token()  # before the read, so apply_issue accepts it
            try:
                issue = await adapter.get_issue(key)
            except JbenchError as e:
                if e.code in (ExitCode.NOT_FOUND, ExitCode.PERMISSION):
                    self.store.remove(self._id_of(key))
                elif e.code == ExitCode.AUTH:
                    raise
                continue  # other failures: the card stays until ack retention decides
            if issue.assignee_account_id == account_id:
                self.store.apply_issue(token, issue)
            else:
                self.store.remove(issue.id)

    def _id_of(self, key: str) -> str:
        return next((i.id for i in self.store.issues() if i.key == key), "")

    async def _refresh(self) -> None:
        cfg = self.ctx.require_config()
        svc = WorkloadService(await self.ctx.adapter(), cfg.capabilities)
        started = self.store.begin_collection()
        result = await svc.list_issues(False, [])
        self.store.apply_collection(started, result)
        seen = len(result.warnings)
        await remember_capabilities(self.ctx, result)
        if self.on_warning:
            for w in result.warnings[seen:]:
                self.on_warning(w)
        if self.store.state != "complete":  # partial (or ignored) runs are never cached
            return
        await self._reread(await self.ctx.adapter(), cfg.account_id)
        self._last_ok = self.clock()
        if cfg.cache.enabled and self.store.synced_at:
            snap = Snapshot(self.store.issues(), self.store.synced_at)
            with contextlib.suppress(Exception):  # best-effort accelerator, never a failure
                await asyncio.to_thread(save_snapshot, cfg.identity, snap)
