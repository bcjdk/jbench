import asyncio
import json
import signal
import threading
import time

import pytest

from jbench.actionlog import ActionLog
from jbench.cli.main import main
from jbench.config import identity_dir
from jbench.context import AppContext
from jbench.jira.fake import FakeJira
from tests.cli.test_read_commands import CFG, mkctx
from tests.helpers import DEMO
from tests.services.test_destination import OPS, STD, hier


def fake(**kw):
    return FakeJira([hier(5, 0)], [DEMO, OPS], issue_types={"DEMO": list(STD), "OPS": list(STD)}, **kw)


def log() -> ActionLog:
    return ActionLog(identity_dir("data", CFG.identity) / "actions.log")


def test_add_json_is_exactly_six_keys(capsys):
    f = fake()
    assert main(["add", "-p", "demo", "Draft rollback steps", "--json"], mkctx(f)) == 0
    out = json.loads(capsys.readouterr().out)
    assert set(out) == {"op", "state", "key", "url", "project", "assignee"}
    assert (out["state"], out["key"], out["project"], out["assignee"]) == ("confirmed", "DEMO-6", "DEMO", "me")
    assert out["url"] == "https://example.atlassian.net/browse/DEMO-6"


def test_add_human_names_project(capsys):
    assert main(["add", "-p", "DEMO", "X", "--links", "never"], mkctx(fake())) == 0
    assert capsys.readouterr().out.strip() == "Created DEMO-6 in DEMO Demo"


def test_sub_command(capsys):
    f = fake()
    assert main(["sub", "demo-5", "Verify return path", "--assignee", "none", "--json"], mkctx(f)) == 0
    assert json.loads(capsys.readouterr().out)["assignee"] == "none"
    c = next(c for c in f.calls if c[0] == "create_issue")
    assert c[1]["parent"] == {"key": "DEMO-5"} and c[1]["assignee"] is None


def test_add_without_destination_non_interactive_exit3(capsys):
    f = fake()
    assert main(["add", "X"], mkctx(f), stdin_tty=False, stdout_tty=True) == 3
    assert log().lines(10) == [] and not [c for c in f.calls if c[0] == "create_issue"]


def test_add_empty_summary_exit2_before_token(capsys):
    def ctx():  # configured, but no token anywhere: any token lookup would be exit 4
        return AppContext(config_loader=lambda: CFG, env={})
    assert main(["add", "-p", "DEMO", ""], ctx) == 2
    assert "summary" in capsys.readouterr().err
    assert log().lines(10) == []
    assert main(["sub", "DEMO", "x"], ctx) == 2


def test_unresolved_ops_warned_before_write(capsys):
    log().append("0123456789ABC", "create", "sent", project="OPS", type="Task", parent="-",
                 assignee="me", summary="Rotate certs")
    assert main(["add", "-p", "DEMO", "X"], mkctx(fake())) == 0
    err = capsys.readouterr().err
    assert ('warning: operation 0123456789ABC (create "Rotate certs" in OPS) has an unknown '
            "outcome — run jbench reconcile 0123456789ABC") in err
    assert main(["list"], mkctx(fake())) == 0
    assert "warning" not in capsys.readouterr().err


@pytest.mark.skipif(not hasattr(signal, "pthread_kill"), reason="POSIX signals")
def test_sigint_during_create_exits_10(capsys):
    f = fake()
    started = threading.Event()

    async def slow(fields, properties):
        f.calls.append(("create_issue", fields, properties))
        started.set()
        await asyncio.sleep(30)

    f.create_issue = slow

    def interrupt():
        if started.wait(10):
            time.sleep(0.05)
            signal.pthread_kill(main_thread, signal.SIGINT)  # like Ctrl-C: wakes the loop's select()

    main_thread = threading.main_thread().ident
    t = threading.Thread(target=interrupt)
    t.start()
    t0 = time.monotonic()
    try:
        code = main(["add", "-p", "DEMO", "X", "--json"], mkctx(f))
    finally:
        t.join()
    assert code == 10 and time.monotonic() - t0 < 10
    err = json.loads(capsys.readouterr().err)["error"]
    assert err["category"] == "unknown_outcome" and "jbench reconcile" in err["message"]
    states = [ActionLog.parse(ln)["state"] for ln in log().lines(10)]
    assert states == ["sent", "unknown"]
    assert err["op"] == ActionLog.parse(log().lines(10)[0])["op"]
