"""Slice 2 / Task 8: Syncer — cache-backed start, identity check, resilient refresh."""
import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from textual.widgets import Static

from jbench.cache import Snapshot, load_snapshot, save_snapshot, snapshot_path
from jbench.config import CacheSettings, load_config, save_config
from jbench.context import AppContext
from jbench.errors import ExitCode, JbenchError
from jbench.history import History
from jbench.jira.fake import FakeJira
from jbench.store import BoardStore
from jbench.tui.app import JbenchApp
from jbench.tui.sync import Syncer
from tests.cli.test_read_commands import CFG
from tests.helpers import DEMO, ME, OTHER, mk

T0 = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
MISMATCH = "blocked: token belongs to a different account — run jbench init"


class Fake(FakeJira):
    """FakeJira with persistent failures and optional gates (no real sleeping)."""

    def __init__(self, issues, **kw):
        super().__init__(issues, [DEMO], **kw)
        self.search_error: BaseException | None = None
        self.myself_error: BaseException | None = None
        self.gate: asyncio.Event | None = None

    async def myself(self):
        if self.gate:
            await self.gate.wait()
        if self.myself_error:
            self.calls.append(("myself",))
            raise self.myself_error
        return await super().myself()

    async def search(self, jql, page_token=None, max_results=100):
        if self.gate:
            await self.gate.wait()
        if self.search_error:
            self.calls.append(("search", jql, page_token))
            raise self.search_error
        return await super().search(jql, page_token, max_results)


class Clock:
    """Injected monotonic clock + sleep. `park` makes sleep block until the syncer is woken."""

    def __init__(self, limit: int | None = None, park: bool = False):
        self.t = 1000.0
        self.wall = T0
        self.sleeps: list[float] = []
        self.statuses: list[str] = []
        self.limit, self.park = limit, park
        self.syncer: Syncer | None = None
        self.hook = None  # called (once) at the first sleep

    def __call__(self) -> float:
        return self.t

    def now(self) -> datetime:
        return self.wall

    def advance(self, secs: float) -> None:
        self.t += secs
        self.wall += timedelta(seconds=secs)

    async def sleep(self, d: float) -> None:
        self.sleeps.append(d)
        self.statuses.append(self.syncer.status())
        if self.hook:
            hook, self.hook = self.hook, None
            hook()
        if self.park:
            await asyncio.Event().wait()
        if self.limit is not None and len(self.sleeps) >= self.limit:
            self.syncer.stop()
        self.advance(d)
        await asyncio.sleep(0)


def setup(issues=None, cfg=CFG, interval=60, limit=None, park=False, **fake_kw):
    fake = Fake(issues if issues is not None else [mk(1, assignee=ME), mk(2, assignee=ME)],
                **fake_kw)
    ctx = AppContext.for_tests(fake, config=cfg)
    clock = Clock(limit, park)
    store = BoardStore(clock=clock, now=clock.now)
    syncer = Syncer(ctx, store, interval, sleep=clock.sleep, clock=clock, now=clock.now)
    clock.syncer = syncer
    return fake, ctx, store, syncer, clock


def keys(store) -> list[str]:
    return [i.key for i in store.issues()]


def searches(fake) -> int:
    return sum(1 for c in fake.calls if c[0] == "search")


async def test_start_snapshot_stale_then_complete():
    save_snapshot(CFG.identity, Snapshot([mk(1, assignee=ME), mk(2, assignee=ME)],
                                         T0 - timedelta(hours=2)))
    fake, _ctx, store, syncer, clock = setup([mk(1, assignee=ME), mk(3, assignee=ME)])
    fake.gate = asyncio.Event()
    task = asyncio.create_task(syncer.start())
    await until(lambda: store.state == "stale")
    assert store.state == "stale" and keys(store) == ["DEMO-1", "DEMO-2"]
    assert syncer.status() == "stale · synced 2h ago"
    assert searches(fake) == 0  # nothing fetched before the identity check
    fake.gate.set()
    await task
    assert store.state == "complete" and keys(store) == ["DEMO-1", "DEMO-3"]
    assert syncer.status() == "synced 0s ago"
    clock.advance(12)
    assert syncer.status() == "synced 12s ago"
    assert [i.key for i in load_snapshot(CFG.identity).issues] == ["DEMO-1", "DEMO-3"]


async def test_stale_when_overdue():
    _fake, _ctx, _store, syncer, clock = setup()
    await syncer.start()
    clock.advance(121)
    assert syncer.status() == "stale · synced 2m ago"


async def test_identity_check_network_failure_keeps_stale_no_cache_write():
    save_snapshot(CFG.identity, Snapshot([mk(1, assignee=ME)], T0 - timedelta(minutes=5)))
    before = snapshot_path(CFG.identity).read_bytes()
    fake, _ctx, store, syncer, clock = setup([mk(1, assignee=ME), mk(2, assignee=ME)], limit=2)
    fake.myself_error = JbenchError(ExitCode.NETWORK, "network", "cannot reach Jira")
    seen = {}

    def at_first_backoff():
        seen.update(state=store.state, keys=keys(store), searches=searches(fake),
                    cache=snapshot_path(CFG.identity).read_bytes())
        fake.myself_error = None

    clock.hook = at_first_backoff
    await syncer.run_forever()
    assert seen == {"state": "stale", "keys": ["DEMO-1"], "searches": 0, "cache": before}
    assert clock.statuses[0] == "identity check failed: cannot reach Jira · retrying"
    assert clock.sleeps == [60, 60]
    assert keys(store) == ["DEMO-1", "DEMO-2"] and store.state == "complete"
    assert [i.key for i in load_snapshot(CFG.identity).issues] == ["DEMO-1", "DEMO-2"]


async def test_identity_retry_uses_backoff_before_refresh():
    fake, _ctx, _store, syncer, clock = setup(limit=3)
    fake.myself_error = JbenchError(ExitCode.NETWORK, "network", "cannot reach Jira")
    await syncer.run_forever()
    assert clock.sleeps == [60, 120, 240]
    assert searches(fake) == 0 and not snapshot_path(CFG.identity).exists()


async def test_identity_mismatch_clears_blocks_and_stops():
    save_snapshot(CFG.identity, Snapshot([mk(1, assignee=ME)], T0))
    fake, ctx, store, syncer, clock = setup(account_id=OTHER, limit=5)
    await asyncio.wait_for(syncer.run_forever(), 5)  # returns: the loop stops by itself
    assert store.state == "blocked" and store.issues() == []
    assert ctx.identity_blocked == "token belongs to a different account — run `jbench init`"
    assert syncer.status() == MISMATCH and clock.sleeps == [] and searches(fake) == 0
    await syncer.refresh_now()
    assert searches(fake) == 0 and store.state == "blocked"


async def test_identity_mismatch_in_app_blocks_console():
    fake, ctx, store, syncer, _clock = setup(account_id=OTHER, park=True)
    history = History.for_identity(CFG.identity, CFG.history).path
    app = JbenchApp(ctx, store, syncer_factory=lambda c, s: syncer)
    async with app.run_test(size=(120, 40)) as pilot:
        await wait_for(pilot, lambda: store.state == "blocked")
        await wait_for(pilot, lambda: MISMATCH in header(app))
        app.query_one("#console-input").focus()
        app.query_one("#console-input").value = "list"
        await pilot.press("enter")
        await wait_for(pilot, lambda: "error: token belongs to a different account" in log_text(app))
        assert searches(fake) == 0 and store.issues() == []
        assert not history.exists()
        assert not any(w.group == "sync" and not w.is_finished for w in app.workers)


async def test_executor_blocks_adapter_requests_when_identity_blocked():
    from jbench.executor import default_executor
    from jbench.requests import ListRequest, VersionRequest
    fake, ctx, *_ = setup()
    ctx.identity_blocked = "token belongs to a different account — run `jbench init`"
    ex = default_executor(ctx)
    with pytest.raises(JbenchError) as e:
        await ex.run(ListRequest(), None)
    assert e.value.code == ExitCode.AUTH and e.value.category == "identity_mismatch"
    assert searches(fake) == 0
    assert (await ex.run(VersionRequest(), None)).text.startswith("jbench ")


async def test_refresh_partial_status():
    """AC6a (app): a partial refresh keeps every card and says so; R triggers refresh."""
    fake, ctx, store, syncer, clock = setup(
        [mk(n, assignee=ME) for n in (1, 2, 3)], park=True, page_size=1)
    app = JbenchApp(ctx, store, syncer_factory=lambda c, s: syncer)
    async with app.run_test(size=(120, 40)) as pilot:
        await wait_for(pilot, lambda: store.state == "complete")
        assert keys(store) == ["DEMO-1", "DEMO-2", "DEMO-3"]
        clock.advance(180)
        fake.issues = [mk(1, "renamed", assignee=ME), mk(4, assignee=ME)]
        fake.fail_on_page(1, JbenchError(ExitCode.NETWORK, "network", "timeout"))
        await pilot.press("escape")  # board focus
        await pilot.press("R")
        await wait_for(pilot, lambda: store.state == "partial")
        assert keys(store) == ["DEMO-1", "DEMO-2", "DEMO-3"]
        assert store.get("1").summary == "renamed"
        await wait_for(pilot, lambda: "partial · synced 3m ago" in header(app))


async def test_refresh_auth_failure_pauses_and_refresh_resumes():
    fake = Fake([mk(1, assignee=ME)])
    loads, builds = [], []
    ctx = AppContext(config_loader=lambda: loads.append(1) or CFG,
                     token_getter=lambda c: "tok",
                     adapter_factory=lambda c, t: builds.append(1) or fake,
                     actionlog_factory=lambda: None)
    clock = Clock(park=True)
    store = BoardStore(clock=clock, now=clock.now)
    syncer = Syncer(ctx, store, 60, sleep=clock.sleep, clock=clock, now=clock.now)
    clock.syncer = syncer
    fake.search_error = JbenchError(ExitCode.AUTH, "auth", "Jira rejected the token")
    task = asyncio.create_task(syncer.run_forever())
    await until(lambda: store.state == "auth_failed")
    for _ in range(20):
        await asyncio.sleep(0)
    assert store.state == "auth_failed"
    assert syncer.status() == "auth failed — run jbench init"
    assert clock.sleeps == [] and searches(fake) == 1  # paused: no timer, no retries
    fake.search_error = None
    await syncer.refresh_now()
    assert store.state == "complete" and len(loads) == 2 and len(builds) == 2  # ctx.reset()
    assert [c[0] for c in fake.calls[-2:]] == ["myself", "search"]  # identity re-verified
    await until(lambda: clock.sleeps == [60])  # loop resumed on the normal interval
    syncer.stop()
    await asyncio.wait_for(task, 5)


@pytest.mark.parametrize("interval,outcomes,expected", [
    (60, ["f"] * 6, [60, 120, 240, 480, 600, 600]),
    (300, ["f"] * 5, [300, 300, 300, 480, 600]),
    (60, ["f", "f", "ok", "f"], [60, 120, 60, 60]),
])
async def test_refresh_backoff_sequence(interval, outcomes, expected):
    fake, _ctx, _store, syncer, clock = setup(interval=interval, limit=len(outcomes))
    err = JbenchError(ExitCode.NETWORK, "network", "cannot reach Jira")
    plan = iter(outcomes)
    orig = Fake.search

    async def search(self, jql, page_token=None, max_results=100):
        self.search_error = err if next(plan) == "f" else None
        return await orig(self, jql, page_token, max_results)

    fake.search = search.__get__(fake)
    await syncer.run_forever()
    assert clock.sleeps == expected
    if outcomes[1] == "f" and interval == 60:
        assert clock.statuses[1] == "refresh failed: cannot reach Jira · retrying in 2m"


ERRORS = [
    (JbenchError(ExitCode.AUTH, "auth", "Jira rejected the token"), "auth failed — run jbench init"),
    (JbenchError(ExitCode.PERMISSION, "permission", "no permission"),
     "refresh failed: no permission · retrying in 1m"),
    (JbenchError(ExitCode.REJECTED, "rejected", "bad JQL"), "refresh failed: bad JQL · retrying in 1m"),
    (JbenchError(ExitCode.NOT_FOUND, "not_found", "gone"), "refresh failed: gone · retrying in 1m"),
    (JbenchError(ExitCode.NETWORK, "bad_response", "malformed response from Jira"),
     "refresh failed: malformed response from Jira · retrying in 1m"),
    (RuntimeError("boom\x1b[31m"), "refresh failed: unexpected error: boom[31m · retrying in 1m"),
    (KeyError("x"), "refresh failed: unexpected error: 'x' · retrying in 1m"),
]


@pytest.mark.parametrize("error,status", ERRORS, ids=[type(e).__name__ + str(getattr(e, "code", ""))
                                                      for e, _ in ERRORS])
async def test_syncer_never_crashes_on_any_error(error, status):
    fake, ctx, store, syncer, _clock = setup(park=True)
    store.apply_issue(store.token(), mk(7, assignee=ME))
    fake.search_error = error
    app = JbenchApp(ctx, store, syncer_factory=lambda c, s: syncer)
    async with app.run_test(size=(120, 40)) as pilot:
        await wait_for(pilot, lambda: store.state in ("failed", "auth_failed"))
        # The store fails inside the attempt; the retry countdown exists only once the
        # syncer has scheduled the retry, a few loop turns later on a slow runner.
        await wait_for(pilot, lambda: status in syncer.status())
        app._refresh_header()
        assert status in header(app)
        assert keys(store) == ["DEMO-7"]  # cards stay
        await pilot.press("escape", "R")  # a manual refresh after the error is safe too
        await pilot.pause()
        assert app.is_running


async def test_single_flight_refresh():
    fake, _ctx, _store, syncer, _clock = setup()
    await syncer.start()
    fake.calls.clear()
    fake.gate = asyncio.Event()
    a = asyncio.create_task(syncer.refresh_now())
    b = asyncio.create_task(syncer.refresh_now())
    await asyncio.sleep(0.01)
    fake.gate.set()
    await asyncio.gather(a, b)
    assert searches(fake) == 1


async def test_cache_written_only_after_complete_and_verified():
    fake, _ctx, store, syncer, _clock = setup([mk(n, assignee=ME) for n in (1, 2)], page_size=1)
    fake.fail_on_page(1, JbenchError(ExitCode.NETWORK, "network", "timeout"))
    await syncer.start()
    assert store.state == "partial" and not snapshot_path(CFG.identity).exists()
    await syncer.refresh_now()
    assert store.state == "complete"
    assert [i.key for i in load_snapshot(CFG.identity).issues] == ["DEMO-1", "DEMO-2"]
    before = snapshot_path(CFG.identity).read_bytes()
    fake.issues = [mk(1, "renamed", assignee=ME), mk(3, assignee=ME)]
    fake.fail_on_page(1, JbenchError(ExitCode.NETWORK, "network", "timeout"))
    await syncer.refresh_now()
    assert store.state == "partial" and store.get("1").summary == "renamed"
    assert snapshot_path(CFG.identity).read_bytes() == before  # a partial run is never cached


async def test_cache_disabled_not_written():
    cfg = CFG.model_copy(update={"cache": CacheSettings(enabled=False)})
    save_snapshot(cfg.identity, Snapshot([mk(9, assignee=ME)], T0))
    before = snapshot_path(cfg.identity).read_bytes()
    fake, _ctx, store, syncer, _clock = setup(cfg=cfg)
    fake.gate = asyncio.Event()
    task = asyncio.create_task(syncer.start())
    await asyncio.sleep(0.01)
    assert store.state == "empty"  # snapshot not loaded either
    fake.gate.set()
    await task
    assert store.state == "complete"
    assert snapshot_path(cfg.identity).read_bytes() == before


async def test_capability_fallback_persisted_from_tui():
    save_config(CFG)
    fake, ctx, store, syncer, _clock = setup()
    fake.fail_next("search", JbenchError(ExitCode.REJECTED, "rejected",
                                         "Field 'statusCategoryChangedDate' does not exist"))
    await syncer.start()
    assert store.state == "complete"
    assert ctx.config_or_none().capabilities == {"done_window_field": False}
    assert load_config().capabilities == {"done_window_field": False}
    await syncer.refresh_now()
    assert "resolutiondate" in [c for c in fake.calls if c[0] == "search"][-1][1]


# -- helpers ------------------------------------------------------------------------------
async def until(cond, timeout: float = 5.0) -> None:
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not cond():
        assert loop.time() < end, "condition not met within timeout"
        await asyncio.sleep(0.01)


def header(app) -> str:
    return str(app.query_one("#header-text", Static).render())


def log_text(app) -> str:
    return "\n".join(s.text for s in app.query_one("#console-output").lines)


async def wait_for(pilot, cond, timeout: float = 10.0) -> None:
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not cond():
        assert loop.time() < end, "condition not met within timeout"
        await pilot.pause(0.05)


async def _refresh_output(syncer_setup, before=None) -> str:
    fake, ctx, store, syncer, _clock = syncer_setup
    app = JbenchApp(ctx, store, syncer_factory=lambda c, s: syncer)
    async with app.run_test(size=(120, 40)) as pilot:
        await wait_for(pilot, lambda: store.state in ("complete", "blocked"))
        if before:
            before(fake)
        app.query_one("#console-input").focus()
        app.query_one("#console-input").value = "refresh"
        await pilot.press("enter")
        await wait_for(pilot, lambda: "> refresh" in log_text(app)
                       and not app.query_one("Console").busy)
        return log_text(app).split("> refresh", 1)[1]


async def test_refresh_command_reports_success():
    out = await _refresh_output(setup(park=True))
    assert "synced 0s ago" in out and "error" not in out


async def test_refresh_command_reports_failure():
    def fail(fake):
        fake.search_error = JbenchError(ExitCode.NETWORK, "network", "cannot reach Jira")
    out = await _refresh_output(setup(park=True), fail)
    assert "error: refresh failed: cannot reach Jira" in out and "Refreshed" not in out


async def test_refresh_command_reports_blocked():
    out = await _refresh_output(setup(account_id=OTHER, park=True))
    assert "error: blocked: token belongs to a different account" in out
    assert "Refreshed" not in out


async def test_syncer_mismatch_after_reset_does_not_block(monkeypatch):
    _fake, ctx, store, syncer, _clock = setup()

    async def mismatch(adapter, cfg, log):
        ctx.generation += 1  # reset() intervened: ensure_verified deliberately skips blocking
        raise JbenchError(ExitCode.AUTH, "identity_mismatch", "other account")
    monkeypatch.setattr("jbench.services.verify_identity", mismatch)
    await syncer.start()
    assert ctx.identity_blocked is None and store.state != "blocked"


async def test_syncer_rereads_then_removes_if_assigned_elsewhere():
    fake, _ctx, store, syncer, clock = setup()
    await syncer.start()
    store.note_ack("1")
    fake.issues[0] = mk(1, assignee=OTHER)  # reassigned: the search now omits it
    clock.advance(1)
    await syncer.refresh_now()
    assert ("get_issue", "DEMO-1") in fake.calls and keys(store) == ["DEMO-2"]


async def test_syncer_reread_not_found_removes_and_other_errors_keep():
    fake, _ctx, store, syncer, clock = setup()
    await syncer.start()
    store.apply_issue(store.token(), mk(9, assignee=ME))
    store.note_ack("9")
    clock.advance(1)
    await syncer.refresh_now()  # get_issue(DEMO-9) -> NOT_FOUND
    assert keys(store) == ["DEMO-1", "DEMO-2"]
    store.apply_issue(store.token(), mk(8, assignee=ME))
    store.note_ack("8")
    fake.fail_next("get_issue", JbenchError(ExitCode.NETWORK, "network", "down"))
    clock.advance(1)
    await syncer.refresh_now()
    assert keys(store) == ["DEMO-1", "DEMO-2", "DEMO-8"]  # other errors keep the card


async def test_syncer_reread_still_mine_keeps_refreshed_card_and_reads_once():
    fake, _ctx, store, syncer, clock = setup()
    fake.issues.append(mk(9, summary="new", assignee=ME))
    real_search = fake.search

    async def search(jql, page_token=None, max_results=100):  # index lag: DEMO-9 not found yet
        page = await real_search(jql, page_token, max_results)
        return page.model_copy(update={"issues": [i for i in page.issues if i.id != "9"]})
    fake.search = search
    await syncer.start()
    store.apply_issue(store.token(), mk(9, summary="old", assignee=ME))
    store.note_ack("9")
    clock.advance(1)
    await syncer.refresh_now()
    assert store.get("9").summary == "new"
    clock.advance(1)
    await syncer.refresh_now()  # omitted again: no second read
    assert fake.calls.count(("get_issue", "DEMO-9")) == 1 and store.get("9") is not None
