import errno
import json
import os
import subprocess
import sys

import pytest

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
        raise RuntimeError("kaput\x1b[2J")

    assert main(["show", "DEMO-1"], boom) == 1
    assert capsys.readouterr().err == "error: kaput[2J\n"


def test_unexpected_exception_json_shape(capsys):
    def boom():
        raise RuntimeError("kaput\x1b[2J")

    assert main(["show", "DEMO-1", "--json"], boom) == 1
    out = capsys.readouterr()
    assert out.out == ""
    assert json.loads(out.err) == {"error": {"code": 1, "category": "internal",
                                             "message": "kaput[2J"}}


class _ClosedPipe:
    def isatty(self):
        return False

    def write(self, s):
        raise BrokenPipeError

    def flush(self):
        raise BrokenPipeError

    def fileno(self):
        raise OSError("no fd")


def test_broken_pipe_is_quiet(monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdout", _ClosedPipe())
    assert main(["show", "DEMO-1"], factory) == 141
    assert capsys.readouterr().err == ""


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX pipe semantics")
def test_broken_pipe_subprocess_no_traceback():
    r, w = os.pipe()
    os.close(r)  # reader gone before jbench even starts: deterministic EPIPE
    p = subprocess.Popen([sys.executable, "-m", "jbench", "--help"], stdout=w,
                         stderr=subprocess.PIPE)
    os.close(w)
    err = p.stderr.read()
    assert p.wait(timeout=30) == 141 and err == b"", err


class _EinvalPipe(_ClosedPipe):
    def write(self, s):
        raise OSError(errno.EINVAL, "Invalid argument")

    def flush(self):
        raise OSError(errno.EINVAL, "Invalid argument")


def test_broken_pipe_einval(monkeypatch, capsys):
    # Windows reports a closed pipe as EINVAL rather than EPIPE.
    monkeypatch.setattr(sys, "stdout", _EinvalPipe())
    assert main(["show", "DEMO-1"], factory) == 141
    assert capsys.readouterr().err == ""


def test_keyboard_interrupt_json_error(capsys):
    def boom():
        raise KeyboardInterrupt

    assert main(["show", "DEMO-1", "--json"], boom) == 130
    out = capsys.readouterr()
    assert out.out == ""
    err = json.loads(out.err)["error"]
    assert err["code"] == 130 and err["category"] == "cancelled"


def test_version(capsys):
    assert main(["--version"]) == 0
    assert capsys.readouterr().out.strip() == "jbench 0.2.0"


def test_help_to_stdout(capsys):
    assert main(["--help"]) == 0
    assert "Usage" in capsys.readouterr().out


def test_help_does_not_import_textual():
    r = subprocess.run([sys.executable, "-c",
                        ("import sys; from jbench.cli.main import main; main(['--help']); "
                         "print('textual' in sys.modules)")],
                       capture_output=True, text=True, check=False)
    assert r.stdout.strip().splitlines()[-1] == "False", r.stderr
