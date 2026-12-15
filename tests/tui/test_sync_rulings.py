"""Slice 2 / Task 9 rulings 2 and 3 (Syncer)."""
from jbench.errors import ExitCode, JbenchError
from tests.tui.test_sync import setup


async def test_status_retrying_when_retry_in_flight():
    fake, *_, syncer, clock = setup()
    fake.search_error = JbenchError(ExitCode.NETWORK, "network", "boom")
    await syncer.start()
    syncer._next_at = clock()  # time left == 0: the retry is running now
    assert syncer.status().endswith("· retrying…")
    syncer._next_at = clock() + 30
    assert "retrying in 30s" in syncer.status()


async def test_capability_save_warning_logged(monkeypatch):
    fake, *_, syncer, _clock = setup()
    fake.fail_next("search", JbenchError(ExitCode.REJECTED, "rejected",
                                         "Field 'statusCategoryChangedDate' does not exist"))
    import jbench.config as cfgmod
    cfgmod.save_config(syncer.ctx.require_config())  # a save merges into the file on disk

    def bad(cfg):
        raise OSError("ro")
    monkeypatch.setattr(cfgmod, "save_config", bad)
    seen = []
    syncer.on_warning = seen.append
    await syncer.start()
    assert seen == ["could not save the detected site capability to the config file"]


async def test_syncer_verification_marks_context():
    fake, ctx, *_rest, syncer, _clock = setup()
    await syncer.refresh_now()
    assert ctx.identity_verified
    await syncer.refresh_now()
    assert [c for c in fake.calls if c[0] == "myself"] == [("myself",)]  # shared with writes


async def test_resume_into_other_account_blocks():
    """D7: an auth-failure resume whose reloaded config names another account blocks."""
    from jbench.context import AppContext
    from jbench.store import BoardStore
    from jbench.tui.sync import Syncer
    from tests.cli.test_read_commands import CFG
    from tests.helpers import ME, OTHER, mk
    from tests.tui.test_sync import Clock, Fake
    fake = Fake([mk(1, assignee=ME)])
    cfgs = iter([CFG, CFG.model_copy(update={"account_id": OTHER})])
    ctx = AppContext(config_loader=lambda: next(cfgs), token_getter=lambda c: "tok",
                     adapter_factory=lambda c, t: fake, actionlog_factory=lambda: None)
    clock = Clock(park=True)
    store = BoardStore(clock=clock, now=clock.now)
    syncer = Syncer(ctx, store, 60, sleep=clock.sleep, clock=clock, now=clock.now)
    clock.syncer = syncer
    fake.search_error = JbenchError(ExitCode.AUTH, "auth", "Jira rejected the token")
    await syncer.start()
    assert store.state == "auth_failed"
    fake.search_error = None
    await syncer.refresh_now()
    assert ctx.identity_blocked == "identity changed — restart jbench"
    assert store.state == "blocked" and store.issues() == []
    assert syncer.status() == "blocked: identity changed — restart jbench"
