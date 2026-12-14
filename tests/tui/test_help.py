"""Slice 2 / Task 12: contextual help screen."""
from textual.widgets import Static

from jbench.tui.help import HelpScreen
from tests.tui.test_app_layout import settle
from tests.tui.test_scopes_echo import make


def text(app) -> str:
    return "\n".join(str(s.render()) for s in app.screen.query(Static))


async def test_help_screen_board_and_console_layers():
    app, _, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await app.run_action("focus_board")
        await pilot.press("question_mark")
        await settle(pilot)
        assert isinstance(app.screen, HelpScreen) and app.screen.help_layer == "board"
        t = text(app)
        assert "Open in Jira" in t and "Preview" in t and "Cancel command" in t
        assert "History search" not in t
        await pilot.press("escape")
        await settle(pilot)
        assert not isinstance(app.screen, HelpScreen)
        assert app.focused is app.query_one("#board")
        await app.run_action("focus_console")
        await pilot.press("f1")
        await settle(pilot)
        assert app.screen.help_layer == "console"
        t = text(app)
        assert "History search" in t and "Complete" in t and "Open in Jira" not in t
        await pilot.press("escape")
        await settle(pilot)
        assert app.focused is app.query_one("#console-input")


async def test_help_over_history_search_and_context_menu():
    from jbench.tui.help import HistorySearchScreen
    from jbench.tui.preview import ContextMenu
    app, _, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await app.run_action("focus_console")
        await pilot.press("ctrl+r")
        await settle(pilot)
        assert isinstance(app.screen, HistorySearchScreen)
        await pilot.press("f1")
        await settle(pilot)
        t = text(app)
        assert app.screen.help_layer == "overlay" and "escape        Cancel\n" in t and "Open issue" not in t
        await pilot.press("escape", "escape")
        await settle(pilot)
        app.push_screen(ContextMenu("1"))
        await settle(pilot)
        await pilot.press("f1")
        await settle(pilot)
        t = text(app)
        assert "escape        Close\n" in t and "escape        Cancel\n" not in t and "Open issue" not in t
