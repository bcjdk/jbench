"""Slice 2 / Task 11: persistent console history and ctrl+r search."""
from jbench.history import History
from jbench.tui.help import HistorySearchScreen
from tests.cli.test_read_commands import CFG
from tests.tui.test_app_layout import log_text, settle
from tests.tui.test_board_render import wait_for
from tests.tui.test_scopes_echo import make, submit


def disk(cfg=CFG) -> list[str]:
    return History.for_identity(cfg.identity, cfg.history).load()


def seed(lines, cfg=CFG):
    h = History.for_identity(cfg.identity, cfg.history)
    for line in lines:
        h.append(line)


async def ready(pilot, app):
    await settle(pilot)
    await app.run_action("focus_console")
    app.query_one("#console-input").focus()
    await settle(pilot)


async def test_history_up_down_keeps_draft():
    seed(["list", "projects"])
    app, _, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await ready(pilot, app)
        inp = app.query_one("#console-input")
        inp.value = "draft"
        await pilot.press("up")
        assert inp.value == "projects"
        await pilot.press("up")
        assert inp.value == "list"
        await pilot.press("up")
        assert inp.value == "list"
        await pilot.press("down", "down")
        assert inp.value == "draft"


async def test_history_persisted_and_reloaded():
    app, _, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await ready(pilot, app)
        await submit(pilot, app, "projects")
        await wait_for(pilot, lambda: disk() == ["projects"])
    app2, _, _ = make()
    async with app2.run_test(size=(120, 40)) as pilot:
        await ready(pilot, app2)
        await pilot.press("up")
        assert app2.query_one("#console-input").value == "projects"


async def test_history_disabled_by_config():
    cfg = CFG.model_copy(update={"history": CFG.history.model_copy(update={"enabled": False})})
    app, _, _ = make(cfg)
    async with app.run_test(size=(120, 40)) as pilot:
        await ready(pilot, app)
        await submit(pilot, app, "projects")
        await wait_for(pilot, lambda: "> projects" in log_text(app))
        await settle(pilot)
        await pilot.press("up")
        assert app.query_one("#console-input").value == ""
        assert disk(cfg) == []


async def test_history_stops_when_identity_blocked():
    app, ctx, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await ready(pilot, app)
        ctx.identity_blocked = "identity changed"
        await submit(pilot, app, "projects")
        await wait_for(pilot, lambda: "> projects" in log_text(app))
        await settle(pilot)
        assert disk() == []


async def test_ctrl_r_search_and_escape():
    seed(["list", "projects", "show DEMO-1"])
    app, _, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await ready(pilot, app)
        inp = app.query_one("#console-input")
        inp.value = "draft"
        await pilot.press("ctrl+r")
        await settle(pilot)
        assert isinstance(app.screen, HistorySearchScreen)
        await pilot.press("escape")
        await settle(pilot)
        assert not isinstance(app.screen, HistorySearchScreen) and inp.value == "draft"
        await pilot.press("ctrl+r")
        await settle(pilot)
        await pilot.press("p", "r", "o", "j")
        await pilot.press("enter")
        await settle(pilot)
        assert inp.value == "projects"


async def test_search_renders_markup_like_entries_literally():
    odd = ["[/x] y", "[bold]a", "[@click=app.quit]z"]
    seed(odd)
    app, _, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await ready(pilot, app)
        await pilot.press("ctrl+r")
        await settle(pilot)
        ol = app.screen.query_one("OptionList")
        assert [o.prompt.plain for o in ol.options] == odd[::-1]
        await pilot.press("enter")  # first match: newest entry
        await settle(pilot)
        assert app.query_one("#console-input").value == odd[-1]
        assert app.is_running


async def test_rapid_submissions_all_persisted():
    app, _, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await ready(pilot, app)
        con = app.query_one("Console")
        for line in ("list", "projects", "show DEMO-1", "context"):
            con._record(line)
        await wait_for(pilot, lambda: disk() == ["list", "projects", "show DEMO-1", "context"])


async def test_history_clear_in_workspace_clears_file_and_memory():
    seed(["list", "projects"])
    app, _, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await ready(pilot, app)
        inp = app.query_one("#console-input")
        for n in range(5):  # repeated: the pending append must never write old entries back
            await submit(pilot, app, "projects")
            await wait_for(pilot, lambda: not app.query_one("Console").busy)
            await submit(pilot, app, "history clear")
            await wait_for(pilot, lambda n=n: log_text(app).count("History cleared") == n + 1)
            await wait_for(pilot, lambda: not app.query_one("Console").busy)
            await settle(pilot)
            assert disk() == []
            inp.value = ""
            await pilot.press("up")
            assert inp.value == ""
