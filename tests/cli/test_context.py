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


@pytest.mark.parametrize("args", [["context", "DEMO-1"], ["context", "d\te"],
                                  ["context", "DEMO", "--clear"]])
def test_malformed_or_conflicting_exit_2(args, capsys):
    make, _ = ctxf()
    assert main(args, make) == 2
    assert capsys.readouterr().out == ""


def test_unknown_project_exit_6(capsys):
    make, _ = ctxf()
    assert main(["context", "NOPE"], make) == 6
    assert main(["context", "d e"], make) == 6  # a well-formed name that no project has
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


class Canonicalising(FakeJira):
    """Jira answers with a different (hostile or canonicalised) key than the one asked for."""

    def __init__(self, key, *a, **kw):
        super().__init__(*a, **kw)
        self.answer = key

    async def get_project(self, key):
        p = await super().get_project(key)
        return p.model_copy(update={"key": self.answer})


@pytest.mark.parametrize("answer", ["DEMO;rm -rf ~", "X$(id)", "OPS"])
def test_returned_key_must_match_typed_key(answer, capsys):
    f = Canonicalising(answer, [hier(1, 0)], [DEMO, OPS])
    assert main(["context", "DEMO"], lambda: AppContext.for_tests(f, config=CFG)) != 0
    assert capsys.readouterr().out == ""


def test_clear_and_show_need_no_token(capsys):
    def make():  # configured, but no token anywhere: any adapter lookup would be exit 4
        return AppContext(config_loader=lambda: CFG, env={})
    assert main(["context", "--clear"], make) == 0
    assert capsys.readouterr().out == "unset JBENCH_CONTEXT\n"

    def make2():
        ctx = AppContext(config_loader=lambda: CFG, env={})
        ctx.working_context, ctx.context_source = "DEMO", "env"
        return ctx
    assert main(["context"], make2) == 0
    assert capsys.readouterr().out.strip() == "Working context: DEMO"
