import json
import subprocess
import sys

from jbench.cli.main import main
from jbench.context import AppContext
from jbench.jira.fake import FakeJira
from tests.helpers import DEMO, ME, mk


def factory():
    return AppContext.for_tests(FakeJira([mk(1, summary="Hello", assignee=ME)], [DEMO]))


def test_show_human(capsys):
    assert main(["show", "DEMO-1"], factory) == 0
    assert "DEMO-1" in capsys.readouterr().out


def test_main_show_json_error_on_stderr(capsys):
    assert main(["show", "DEMO-9", "--json"], factory) == 6
    out = capsys.readouterr()
    assert out.out == "" and json.loads(out.err)["error"]["code"] == 6


def test_main_usage_error_json(capsys):
    assert main(["show", "--json"], factory) == 2
    out = capsys.readouterr()
    assert out.out == "" and json.loads(out.err)["error"]["code"] == 2


def test_main_not_configured_exit2(capsys):
    assert main(["show", "DEMO-1"]) == 2
    assert "jbench init" in capsys.readouterr().err


def test_keyboard_interrupt_exit_130(capsys):
    def boom():
        raise KeyboardInterrupt

    assert main(["show", "DEMO-1"], boom) == 130
    assert "interrupted" in capsys.readouterr().err


def test_unexpected_exception_exit_1(capsys):
    def boom():
        raise RuntimeError("kaput")

    assert main(["show", "DEMO-1"], boom) == 1
    assert "kaput" in capsys.readouterr().err


def test_version(capsys):
    assert main(["--version"]) == 0
    assert capsys.readouterr().out.strip() == "jbench 0.1.0"


def test_help_to_stdout(capsys):
    assert main(["--help"]) == 0
    assert "Usage" in capsys.readouterr().out


def test_help_does_not_import_textual():
    r = subprocess.run([sys.executable, "-c",
                        ("import sys; from jbench.cli.main import main; main(['--help']); "
                         "print('textual' in sys.modules)")],
                       capture_output=True, text=True, check=False)
    assert r.stdout.strip().splitlines()[-1] == "False", r.stderr
