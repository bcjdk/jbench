import asyncio
import time

import pytest

from jbench.cli.main import main
from jbench.context import AppContext
from jbench.jira.fake import FakeJira
from jbench.jira.rest import RestJira
from tests.cli.test_read_commands import CFG
from tests.helpers import DEMO, ME, mk


async def test_adapter_built_once_under_concurrency():
    reads, built = [], []

    def getter(cfg):
        reads.append(cfg)
        time.sleep(0.05)  # runs in a thread: lets the second caller arrive meanwhile
        return "tok"

    ctx = AppContext(config_loader=lambda: CFG, token_getter=getter,
                     adapter_factory=lambda c, t: built.append(t) or FakeJira([], []))
    a, b = await asyncio.gather(ctx.adapter(), ctx.adapter())
    assert a is b and len(reads) == 1 and built == ["tok"]


async def test_default_token_getter_uses_ctx_env():
    seen = []
    ctx = AppContext(config_loader=lambda: CFG, env={"JBENCH_API_TOKEN": " from-env "},
                     adapter_factory=lambda c, t: seen.append(t) or FakeJira([], []))
    await ctx.adapter()
    assert seen == ["from-env"]


async def test_aclose_closes_rest_client():
    ctx = AppContext(config_loader=lambda: CFG, token_getter=lambda c: "tok")
    a = await ctx.adapter()
    assert isinstance(a, RestJira)
    await ctx.aclose()
    assert a._client.is_closed
    assert await ctx.adapter() is not a  # a fresh adapter after close


async def test_reset_closes_old_adapter():
    fake = FakeJira([], [])
    ctx = AppContext.for_tests(fake, config=CFG)
    await ctx.reset()
    assert fake.closed


def test_main_closes_adapter(capsys):
    fake = FakeJira([mk(1, assignee=ME)], [DEMO])
    assert main(["show", "DEMO-1"], lambda: AppContext.for_tests(fake, config=CFG)) == 0
    assert fake.closed


async def test_app_unmount_closes_adapter():
    from jbench.tui.app import JbenchApp
    fake = FakeJira([mk(1, assignee=ME)], [DEMO])
    app = JbenchApp(AppContext.for_tests(fake, config=CFG))
    async with app.run_test(size=(100, 24)):
        pass
    assert fake.closed


class _CloseFails(FakeJira):
    async def aclose(self):
        raise RuntimeError("close failed")


async def test_reset_clears_state_when_close_fails():
    loads = []
    ctx = AppContext(config_loader=lambda: loads.append(1) or CFG,
                     adapter_factory=lambda c, t: _CloseFails([], []),
                     token_getter=lambda c: "tok", actionlog_factory=lambda: None)
    ctx.require_config()
    old = await ctx.adapter()
    await ctx.reset()  # the close error is swallowed; state is forgotten regardless
    assert ctx._actionlog is None and not ctx._pruned
    ctx.require_config()
    assert len(loads) == 2
    assert await ctx.adapter() is not old


def test_close_error_does_not_replace_result(capsys):
    fake = _CloseFails([mk(1, assignee=ME)], [DEMO])
    assert main(["show", "DEMO-1"], lambda: AppContext.for_tests(fake, config=CFG)) == 0
    assert "DEMO-1" in capsys.readouterr().out


async def test_reset_waits_for_write_lock():
    fake = FakeJira([], [])
    ctx = AppContext.for_tests(fake, config=CFG)
    async with ctx.write_lock:
        t = asyncio.create_task(ctx.reset())
        await asyncio.sleep(0.01)
        assert not t.done() and not fake.closed
    await t
    assert fake.closed


async def test_reset_to_other_account_blocks_until_restart():
    from jbench.errors import JbenchError
    from jbench.executor import default_executor
    from jbench.requests import ListRequest
    from jbench.store import BoardStore
    from tests.helpers import OTHER
    cfgs = iter([CFG, CFG.model_copy(update={"account_id": OTHER})])
    fake = FakeJira([], [])
    ctx = AppContext(config_loader=lambda: next(cfgs), token_getter=lambda c: "tok",
                     adapter_factory=lambda c, t: fake, actionlog_factory=lambda: None)
    ctx.store = store = BoardStore()
    ctx.require_config()
    await ctx.ensure_verified()
    assert ctx.identity_verified and ctx.generation == 0
    await ctx.reset()
    assert ctx.generation == 1 and not ctx.identity_verified
    assert ctx.identity_blocked == "identity changed — restart jbench"
    assert store.state == "blocked"
    with pytest.raises(JbenchError) as ei:
        await default_executor(ctx).run(ListRequest(), None)
    assert ei.value.category == "identity_mismatch"


async def test_reset_same_account_not_blocked():
    fake = FakeJira([], [])
    ctx = AppContext.for_tests(fake, config=CFG)
    ctx.require_config()
    await ctx.reset()
    assert ctx.generation == 1 and ctx.identity_blocked is None


async def test_generation_change_during_verify_keeps_unverified_when_check_passes(monkeypatch):
    ctx = AppContext.for_tests(FakeJira([], []), config=CFG)

    async def ok(adapter, cfg, log):
        ctx.generation += 1  # a reset() lands while GET /myself is in flight
    monkeypatch.setattr("jbench.services.verify_identity", ok)
    await ctx.ensure_verified()
    assert not ctx.identity_verified and ctx.identity_blocked is None
