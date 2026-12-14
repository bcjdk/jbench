"""Slice 2 / Task 9: bare `jbench` launch and workspace-only command scopes."""
import pytest

from jbench.cli.main import main
from jbench.context import AppContext
from jbench.jira.fake import FakeJira
from tests.cli.test_read_commands import CFG
from tests.helpers import DEMO


def configured():
    return AppContext.for_tests(FakeJira([], [DEMO]), config=CFG)


@pytest.mark.parametrize("cmd", ["refresh", "mode board", "quit"])
def test_workspace_only_commands_standalone_exit2(cmd, capsys):
    assert main(cmd.split(), configured) == 2
    err = capsys.readouterr().err
    assert f"`{cmd.split()[0]}` only works inside the jbench workspace" in err


def test_bare_jbench_launches_workspace(monkeypatch):
    from jbench.tui.app import JbenchApp
    ran = []
    monkeypatch.setattr(JbenchApp, "run", lambda self, *a, **k: ran.append(self))
    assert main([], configured, True, True) == 0
    assert len(ran) == 1


def test_bare_jbench_returns_the_app_return_code(monkeypatch):
    from jbench.tui.app import JbenchApp

    def crash(self, *a, **k):
        self._return_code = 1  # what Textual sets after a fatal error
    monkeypatch.setattr(JbenchApp, "run", crash)
    assert main([], configured, True, True) == 1


def test_bare_jbench_not_configured_exit2(capsys, monkeypatch):
    from jbench.tui.app import JbenchApp
    monkeypatch.setattr(JbenchApp, "run", lambda self, *a, **k: pytest.fail("launched"))
    assert main([], None, True, True) == 2
    assert "jbench init" in capsys.readouterr().err


def test_bare_jbench_non_tty_prints_help(capsys, monkeypatch):
    from jbench.tui.app import JbenchApp
    monkeypatch.setattr(JbenchApp, "run", lambda self, *a, **k: pytest.fail("launched"))
    assert main([], configured, False, False) == 0
    assert "Usage" in capsys.readouterr().out
