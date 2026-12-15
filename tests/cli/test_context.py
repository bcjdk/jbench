"""Task 9: the standalone `context` command prints a shell line; nothing else on stdout."""
import json

import pytest

from jbench.cli.main import main
from jbench.context import AppContext
from jbench.jira.fake import FakeJira
from tests.cli.test_read_commands import CFG
from tests.helpers import DEMO
from tests.services.test_destination import OPS, hier


def ctxf(env_context=None):
    f = FakeJira([hier(1, 0)], [DEMO, OPS])

    def make():
        ctx = AppContext.for_tests(f, config=CFG)
        if env_context:
            ctx.working_context, ctx.context_source = env_context, "env"
        return ctx
    return make, f


def test_set_prints_only_export_line(capsys):
    make, _ = ctxf()
    assert main(["context", " demo "], make) == 0
    cap = capsys.readouterr()
    assert cap.out == "export JBENCH_CONTEXT=DEMO\n" and cap.err == ""


def test_clear_prints_unset(capsys):
    make, _ = ctxf("DEMO")
    assert main(["context", "--clear"], make) == 0
    assert capsys.readouterr().out == "unset JBENCH_CONTEXT\n"


def test_show_current_with_name(capsys):
    make, _ = ctxf("DEMO")
    assert main(["context", "--links", "never"], make) == 0
    assert capsys.readouterr().out.strip() == "Working context: DEMO Demo"


def test_show_none(capsys):
    make, _ = ctxf()
    assert main(["context"], make) == 0
    assert capsys.readouterr().out.strip() == "No working context"


@pytest.mark.parametrize("args", [["context", "DEMO-1"], ["context", "d e"],
                                  ["context", "DEMO", "--clear"]])
def test_malformed_or_conflicting_exit_2(args, capsys):
    make, _ = ctxf()
    assert main(args, make) == 2
    assert capsys.readouterr().out == ""


def test_unknown_project_exit_6(capsys):
    make, _ = ctxf()
    assert main(["context", "NOPE"], make) == 6
    assert capsys.readouterr().out == ""


def test_json_returns_context_info(capsys):
    make, _ = ctxf()
    assert main(["context", "DEMO", "--json"], make) == 0
    assert json.loads(capsys.readouterr().out) == {
        "key": "DEMO", "project_name": "Demo", "export_line": "export JBENCH_CONTEXT=DEMO"}


def test_help_mentions_shell_line(capsys):
    make, _ = ctxf()
    main(["help", "context"], make)
    assert 'eval "$(jbench context KEY)"' in capsys.readouterr().out
