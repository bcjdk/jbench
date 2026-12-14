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
