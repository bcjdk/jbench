"""Slice 2 / Task 13: semantic colour roles."""
from textual.color import Color
from textual.widgets import Static

from jbench.tui import theme
from jbench.tui.app import JbenchApp
from jbench.tui.board import Board
from tests.cli.test_read_commands import CFG
from tests.tui.test_app_layout import header, log_text, make, settle


def themed(overrides: dict[str, str]) -> JbenchApp:
    app = make()
    app.ctx.set_config(CFG.model_copy(update={"theme": overrides}))
    return app


async def test_default_roles_defined():
    app = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        got = app.get_css_variables()
        for role in theme.ROLES:
            assert got[f"jb-{role}"] == theme.DEFAULTS[role]
            Color.parse(got[f"jb-{role}"])


async def test_override_applied():
    app = themed({"failed": "#ff0000", "muted": "rgb(1,2,3)"})
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        got = app.get_css_variables()
        assert got["jb-failed"] == "#ff0000" and got["jb-muted"] == "rgb(1,2,3)"
        assert got["jb-link"] == theme.DEFAULTS["link"]
        assert theme.role_styles(got)["failed"].color.get_truecolor().hex == "#ff0000"


async def test_invalid_override_ignored_with_warning():
    app = themed({"failed": "nonsense", "bogus": "#fff", "link": "#00ff00"})
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        got = app.get_css_variables()
        assert got["jb-failed"] == theme.DEFAULTS["failed"] and "jb-bogus" not in got
        assert got["jb-link"] == "#00ff00"
        log = log_text(app)
        assert "ignoring 'failed'" in log and "ignoring 'bogus'" in log


async def test_no_color_respected(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    app = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        assert app.no_color
        await pilot.press("down")
        await settle(pilot)
        assert any("»" in l.text.plain for l in app.query_one(Board).query("Lane"))
        assert "loading" in header(app)  # state words, not colour, carry the meaning
        assert isinstance(app.query_one("#header-text", Static), Static)
