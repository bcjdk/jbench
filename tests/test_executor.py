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
        await e.run(ShowRequest(key="X-1"), UI)
    assert ei.value.code == ExitCode.INTERNAL
