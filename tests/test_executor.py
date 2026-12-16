import pytest

from jbench.context import AppContext
from jbench.errors import ExitCode, JbenchError
from jbench.executor import Executor, default_executor
from jbench.jira.fake import FakeJira
from jbench.requests import CommandRequest, LogRequest, ShowRequest
from jbench.results import IssueDetail, Message
from jbench.ui import TtyUi
from tests.helpers import DEMO, ME, mk

UI = TtyUi(interactive=False)


def ex():
    return default_executor(AppContext.for_tests(FakeJira([mk(1, assignee=ME)], [DEMO])))


async def test_executor_show_returns_detail():
    r = await ex().run(ShowRequest(key="DEMO-1"), UI)
    assert isinstance(r, IssueDetail) and r.issue.key == "DEMO-1"


async def test_executor_show_not_found():
    with pytest.raises(JbenchError) as e:
        await ex().run(ShowRequest(key="DEMO-9"), UI)
    assert e.value.code == ExitCode.NOT_FOUND


async def test_executor_needs_config_raises_not_configured():
    with pytest.raises(JbenchError) as e:
        await ex().run(LogRequest(), UI)
    assert e.value.code == ExitCode.USAGE and e.value.category == "not_configured"


async def test_executor_register_custom_handler():
    class Ping(CommandRequest):
        needs = "none"

    e = Executor(AppContext.for_tests(FakeJira([], [])))

    async def h(req, ctx, ui):
        return Message(text="pong")

    e.register(Ping, h)
    assert (await e.run(Ping(), UI)).text == "pong"
    with pytest.raises(JbenchError) as ei:
        await e.run(ShowRequest(key="DEMO-1"), UI)
    assert ei.value.code == ExitCode.INTERNAL


class _Write(CommandRequest):
    needs = "write"


def _write_ex(fake):
    from tests.cli.test_read_commands import CFG
    ctx = AppContext.for_tests(fake, config=CFG)
    called = []

    async def h(req, ctx, ui):
        called.append(req)
        return Message(text="ok")

    e = Executor(ctx)
    e.register(_Write, h)
    return e, ctx, called


async def test_write_request_verifies_identity_once():
    fake = FakeJira([], [])
    e, ctx, called = _write_ex(fake)
    await e.run(_Write(), UI)
    await e.run(_Write(), UI)
    assert [c for c in fake.calls if c[0] == "myself"] == [("myself",)]
    assert ctx.identity_verified and len(called) == 2


async def test_write_refused_on_identity_mismatch():
    from jbench.store import BoardStore
    from tests.helpers import OTHER
    fake = FakeJira([], [], account_id=OTHER)
    e, ctx, called = _write_ex(fake)
    ctx.store = store = BoardStore()
    with pytest.raises(JbenchError) as ei:
        await e.run(_Write(), UI)
    assert ei.value.code == ExitCode.AUTH and ctx.identity_blocked
    assert called == [] and not ctx.identity_verified
    assert store.state == "blocked"
    with pytest.raises(JbenchError):  # stays blocked: no second identity check
        await e.run(_Write(), UI)
    assert [c for c in fake.calls if c[0] == "myself"] == [("myself",)]


def test_show_and_open_keys_validated_and_uppercased():
    assert ShowRequest(key=" demo-1 ").key == "DEMO-1"
    for bad in ("DEMO-1x", "DEMO", "X-1", "DÉMO-1"):
        with pytest.raises(JbenchError) as ei:
            ShowRequest(key=bad)
        assert ei.value.code == ExitCode.USAGE and "invalid issue key" in ei.value.message
    from jbench.requests import OpenRequest
    assert OpenRequest(ref="demo").ref == "DEMO" and OpenRequest(ref="demo-2").ref == "DEMO-2"
    assert OpenRequest(ref="DEMO-1x").ref == "DEMO-1x"  # not an issue key: a project name
    with pytest.raises(JbenchError) as ei:
        OpenRequest(ref="DEMO\x1b")
    assert ei.value.message == "invalid project key or name: 'DEMO'"
