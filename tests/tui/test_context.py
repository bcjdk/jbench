"""Task 9: working context in the workspace — prompt, header, capture, and §4.3 independence."""
import pytest

from jbench.context import AppContext
from jbench.errors import ExitCode, JbenchError
from jbench.jira.fake import FakeJira
from jbench.store import BoardStore
from jbench.tui.app import JbenchApp
from jbench.tui.board import Board
from tests.cli.test_read_commands import CFG
from tests.helpers import DEMO, ME, mk
from tests.services.test_destination import OPS, STD, go, hier, world
from tests.tui.test_app_layout import header, settle
from tests.tui.test_board_render import wait_for
from tests.tui.test_poc import log_text


def make(env_context=None):
    store = BoardStore()
    issues = [mk(1, assignee=ME), mk(2, assignee=ME), mk(9, assignee=ME, project=OPS)]
    for i in issues:
        store.apply_issue(store.token(), i)
    fake = FakeJira(issues + [hier(5, 0)], [DEMO, OPS],
                    issue_types={"DEMO": list(STD), "OPS": list(STD)})
    ctx = AppContext.for_tests(fake, config=CFG)
    if env_context:
        ctx.working_context, ctx.context_source = env_context, "env"
    return JbenchApp(ctx, store, syncer_factory=lambda c, s: None), ctx, fake


def prompt(app) -> str:
    return str(app.query_one("#console-prompt").render())


async def run(pilot, app, line):
    inp = app.query_one("#console-input")
    inp.focus()
    inp.value = line
    await pilot.press("enter")


async def test_prompt_and_header_follow_context():
    app, ctx, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        assert prompt(app).strip() == "jbench ›" and "context" not in header(app)
        await run(pilot, app, "context demo")
        await wait_for(pilot, lambda: ctx.working_context == "DEMO")
        assert prompt(app).strip() == "jbench [DEMO] ›"
        assert header(app).endswith(" · context DEMO")
        assert (ctx.context_source, ctx.context_error) == ("command", None)
        await run(pilot, app, "context")
        await wait_for(pilot, lambda: "Working context: DEMO Demo" in log_text(app))
        await run(pilot, app, "context --clear")
        await wait_for(pilot, lambda: ctx.working_context is None)
        assert prompt(app).strip() == "jbench ›" and "context" not in header(app)


async def test_env_context_shown_at_start():
    app, _, _ = make("OPS")
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        assert prompt(app).strip() == "jbench [OPS] ›" and "context OPS" in header(app)


async def test_invalid_or_unknown_context_leaves_state():
    app, ctx, _ = make("DEMO")
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await run(pilot, app, "context NOPE")
        await wait_for(pilot, lambda: "error:" in log_text(app))
        await run(pilot, app, "context DEMO-1")
        await wait_for(pilot, lambda: "invalid project key" in log_text(app))
        assert ctx.working_context == "DEMO" and prompt(app).strip() == "jbench [DEMO] ›"


async def test_browsing_and_filtering_never_change_context():
    app, ctx, _ = make("DEMO")
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        board = app.query_one(Board)
        await pilot.press("escape", *["down"] * 3, "right", "z", "z")
        await settle(pilot)
        await pilot.press("slash", *"OPS")
        await wait_for(pilot, lambda: board.view.filter_text == "OPS")
        assert board.selected_issue() is not None
        assert ctx.working_context == "DEMO" and "context DEMO" in header(app)
        assert prompt(app).strip() == "jbench [DEMO] ›"


async def test_console_add_goes_to_context_project():
    app, ctx, fake = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await run(pilot, app, "context OPS")
        await wait_for(pilot, lambda: ctx.working_context == "OPS")
        await run(pilot, app, 'add "Check the thing"')
        await wait_for(pilot, lambda: any(c[0] == "create_issue" for c in fake.calls))
        c = next(c for c in fake.calls if c[0] == "create_issue")
        assert c[1]["project"] == {"key": "OPS"}


@pytest.mark.parametrize("source,label", [("command", "context OPS:"), ("env", "JBENCH_CONTEXT OPS:")])
async def test_destination_label_names_source(source, label):
    fake, conf, ctx = world(projects=(DEMO,))  # OPS is not accessible
    ctx.working_context, ctx.context_source = "OPS", source
    with pytest.raises(JbenchError) as e:
        await go(fake, conf, ctx)
    assert e.value.code == ExitCode.NOT_FOUND and label in e.value.message


async def test_set_clears_context_error_and_add_goes_to_demo():
    app, ctx, fake = make()
    ctx.context_error = "JBENCH_CONTEXT='DEMO-1' is not a project key"
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await run(pilot, app, 'add "X"')
        await wait_for(pilot, lambda: "not a project key" in log_text(app))
        await run(pilot, app, "context DEMO")
        await wait_for(pilot, lambda: ctx.working_context == "DEMO")
        assert ctx.context_error is None
        await run(pilot, app, 'add "X"')
        await wait_for(pilot, lambda: any(c[0] == "create_issue" for c in fake.calls))
        assert next(c for c in fake.calls if c[0] == "create_issue")[1]["project"] == {"key": "DEMO"}


async def test_clear_works_while_adapter_fails_auth(monkeypatch):
    app, ctx, _ = make("DEMO")

    async def boom():
        raise JbenchError(ExitCode.AUTH, "auth", "no token")
    monkeypatch.setattr(ctx, "adapter", boom)
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await run(pilot, app, "context --clear")
        await wait_for(pilot, lambda: ctx.working_context is None)
        assert prompt(app).strip() == "jbench ›"
