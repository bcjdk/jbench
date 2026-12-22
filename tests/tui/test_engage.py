"""A small hidden reply in the workspace console: no Jira call, not a command, not offered."""
from click.testing import CliRunner

from jbench.cli.commands import cli
from jbench.jira.fake import FakeJira
from jbench.tui.complete import complete
from jbench.tui.console import Console
from tests.tui.test_app_layout import log_text, settle
from tests.tui.test_board_render import wait_for
from tests.tui.test_scopes_echo import make, submit


async def test_engage_replies_without_running_a_command():
    app, ctx, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        fake = await ctx.adapter()
        assert isinstance(fake, FakeJira)
        calls_before = list(fake.calls)
        await submit(pilot, app, "  Engage ")
        await wait_for(pilot, lambda: "Make it so." in log_text(app))
        assert "No such command" not in log_text(app)
        assert app.query_one("#console-input").value == ""
        assert not app.query_one(Console).busy  # no worker was started
        assert fake.calls == calls_before


def test_engage_is_not_a_cli_command_and_not_offered():
    assert CliRunner().invoke(cli, ["engage"]).exit_code == 2
    assert "engage" not in CliRunner().invoke(cli, ["--help"]).output
    assert "engage" not in complete("eng", 3, [], [])
