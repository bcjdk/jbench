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
from ..context import AppContext
from ..errors import ExitCode, JbenchError
from ..executor import remember_capabilities
from ..links import sanitize
from ..services import verify_identity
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
        self.sleep, self.clock, self.now = sleep, clock, now
        self._verified = False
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
            return BLOCKED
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
            if not self._verified:
                await self._verify()
            await self._refresh()
            self._failures = 0
            return
        except JbenchError as e:
            if e.category == "identity_mismatch":
                self._block(e.message)
                return
            if e.code == ExitCode.AUTH:
                self._paused, self._identity_error = True, None
                self.store.fail("auth_failed", sanitize(e.message))
                return
            reason = sanitize(e.message)
        except Exception as e:  # noqa: BLE001 - the sync loop must never take down the app
            reason = f"unexpected error: {sanitize(str(e))}"
        self._failures += 1
        if self._verified:
            self.store.fail("failed", reason)
        else:
            self._identity_error = reason

    async def _resume(self) -> None:
        old = self.ctx.config_or_none()
        await self.ctx.reset()
        self._paused, self._verified = False, False
        new = await asyncio.to_thread(self.ctx.require_config)
        if old is None or (old.cloud_id, old.account_id) != (new.cloud_id, new.account_id):
            self.store.clear("empty", None)  # config now names another account: drop its cards

    def _log_or_none(self):
        try:
            return self.ctx.actionlog()
        except Exception:  # noqa: BLE001 - verify_identity tolerates a missing log
            return None

    async def _verify(self) -> None:
        cfg = self.ctx.require_config()
        adapter = await self.ctx.adapter()
        log = await asyncio.to_thread(self._log_or_none)
        await verify_identity(adapter, cfg, log)
        self._verified, self._identity_error = True, None

    def _block(self, message: str) -> None:
        self.ctx.identity_blocked = message  # executor refuses Jira commands; history stops
        self.store.clear("blocked", message)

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
        self._last_ok = self.clock()
        if cfg.cache.enabled and self.store.synced_at:
            snap = Snapshot(self.store.issues(), self.store.synced_at)
            with contextlib.suppress(Exception):  # best-effort accelerator, never a failure
                await asyncio.to_thread(save_snapshot, cfg.identity, snap)
