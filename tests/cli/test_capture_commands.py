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


def _kill_when(events, f=None):
    """Deliver SIGINT to the main thread (like Ctrl-C) once each event fires."""
    main_thread = threading.main_thread().ident

    def run():
        for ev in events:
            if not ev.wait(10):
                return
            time.sleep(0.05)
            signal.pthread_kill(main_thread, signal.SIGINT)

    t = threading.Thread(target=run)
    t.start()
    return t


@pytest.mark.skipif(not hasattr(signal, "pthread_kill"), reason="POSIX signals")
def test_sigint_during_close_keeps_confirmed_result(capsys):
    f = fake()
    closing = threading.Event()

    async def slow_close():
        closing.set()
        await asyncio.sleep(30)

    f.aclose = slow_close
    t = _kill_when([closing])
    try:
        code = main(["add", "-p", "DEMO", "X", "--json"], mkctx(f))
    finally:
        t.join()
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert (out["state"], out["key"]) == ("confirmed", "DEMO-6")


@pytest.mark.skipif(not hasattr(signal, "pthread_kill"), reason="POSIX signals")
def test_double_sigint_during_unknown_append_exits_10(capsys, monkeypatch):
    f = fake()
    started, appending = threading.Event(), threading.Event()

    async def slow(fields, properties):
        started.set()
        await asyncio.sleep(30)

    f.create_issue = slow
    orig = ActionLog.append

    def slow_append(self, op, action, state, **kw):
        if state == "unknown":
            appending.set()
            time.sleep(0.3)
        orig(self, op, action, state, **kw)

    monkeypatch.setattr(ActionLog, "append", slow_append)
    t = _kill_when([started, appending])
    try:
        code = main(["add", "-p", "DEMO", "X", "--json"], mkctx(f))
    finally:
        t.join()
    assert code == 10
    err = json.loads(capsys.readouterr().err)["error"]
    op = ActionLog.parse(log().lines(10)[0])["op"]
    assert err["category"] == "unknown_outcome" and err["op"] == op and f"jbench reconcile {op}" in err["message"]
    assert [ActionLog.parse(ln)["state"] for ln in log().lines(10)] == ["sent", "unknown"]


@pytest.mark.skipif(not hasattr(signal, "pthread_kill"), reason="POSIX signals")
def test_sigint_during_retrieval_reports_acked_with_key(capsys, monkeypatch):
    f = fake()
    reading = threading.Event()

    async def slow_get(key):
        reading.set()
        await asyncio.sleep(30)

    f.get_issue = slow_get
    t = _kill_when([reading])
    try:
        code = main(["add", "-p", "DEMO", "X", "--json"], mkctx(f))
    finally:
        t.join()
    assert code == 12


def test_interrupted_write_maps_last_logged_state():
    from jbench.cli.main import _exit_code, _interrupted_write
    ctx = mkctx(fake())()
    assert _interrupted_write(ctx) is None
    op = "0123456789ABC"
    ctx.sent_ops.append(op)
    log().append(op, "create", "sent", project="DEMO", assignee="default", summary="X")
    assert _interrupted_write(ctx).code == 10
    for state, code in (("acked", 12), ("confirmed", 0)):
        log().append(op, "create", state, key="DEMO-6")
        r = _interrupted_write(ctx)
        assert (r.state, r.key, r.assignee, _exit_code(r)) == (state, "DEMO-6", "default", code)
        assert r.url == "https://example.atlassian.net/browse/DEMO-6"
    log().append("0123456789ABD", "create", "sent", project="DEMO")
    log().append("0123456789ABD", "create", "rejected", reason="not_sent")  # POST never started
    ctx.sent_ops.append("0123456789ABD")
    assert _interrupted_write(ctx) is None


def test_interrupted_after_rejected_send_exits_8():
    from jbench.cli.main import _interrupted_write
    ctx = mkctx(fake())()
    op = "0123456789ABE"
    ctx.sent_ops.append(op)
    log().append(op, "create", "sent", project="DEMO", summary="X")
    log().append(op, "create", "rejected", reason="fields")
    e = _interrupted_write(ctx)
    assert (e.code, e.category) == (8, "rejected")
    assert e.message == "Jira rejected the create (fields); nothing was created"


@pytest.mark.parametrize("reason,code", [("auth", 4), ("redirect", 4), ("rate_limited", 11),
                                         ("permission_denied", 5), ("not_found", 6), ("conflict", 7),
                                         ("properties_unsupported", 8)])
def test_interrupted_rejected_exit_follows_classify(reason, code):
    from jbench.cli.main import _interrupted_write
    ctx = mkctx(fake())()
    op = "0123456789ABE"
    ctx.sent_ops.append(op)
    log().append(op, "create", "sent", project="DEMO", summary="X")
    log().append(op, "create", "rejected", reason=reason)
    assert _interrupted_write(ctx).code == code


def test_unresolved_ops_warned_on_doctor_and_log(capsys):
    log().append("0123456789ABC", "create", "sent", project="OPS", type="Task", parent="-",
                 assignee="me", summary="Rotate certs")
    for argv in (["log"], ["doctor"]):
        main(argv, mkctx(fake()))
        assert "warning: operation 0123456789ABC" in capsys.readouterr().err


def test_unresolved_warning_describes_transition(capsys):
    log().append("0123456789ABC", "transition", "sent", key="DEMO-123",
                 **{"from": "In Progress"}, transition="31", to="Done")
    assert main(["add", "-p", "DEMO", "X"], mkctx(fake())) == 0
    err = capsys.readouterr().err
    assert ('warning: operation 0123456789ABC (transition DEMO-123 "In Progress" → Done) '
            "has an unknown outcome — run jbench reconcile 0123456789ABC") in err


def test_log_pending_human_shows_transition(capsys):
    log().append("0123456789ABC", "transition", "sent", key="DEMO-123",
                 **{"from": "In Progress"}, transition="31", to="Done")
    assert main(["log", "pending"], mkctx(fake())) == 0
    line = capsys.readouterr().out.strip()
    assert line == '0123456789ABC  unknown  transition DEMO-123 "In Progress" → Done'


def test_log_pending_lists_unresolved(capsys):
    log().append("0123456789ABC", "create", "sent", project="OPS", type="Task", parent="-",
                 assignee="me", summary="Rotate certs")
    log().append("0123456789ABD", "create", "sent", project="DEMO", summary="Done one")
    log().append("0123456789ABD", "create", "confirmed", key="DEMO-1")
    assert main(["log", "pending", "--json"], mkctx(fake())) == 0
    out = json.loads(capsys.readouterr().out)
    assert [(o["op"], o["state"]) for o in out["ops"]] == [("0123456789ABC", "unknown")]
    assert main(["log", "pending"], mkctx(fake())) == 0
    assert capsys.readouterr().out.strip() == '0123456789ABC  unknown  create  OPS  "Rotate certs"  -'


def test_reconcile_command_non_interactive_exit10_with_candidates(capsys, monkeypatch):
    from datetime import timedelta

    from jbench.services import reconcile
    monkeypatch.setattr(reconcile, "DELAYS", (0,))
    f = fake()
    f.issues.append(hier(7, 0).model_copy(update={"summary": "Rotate certs", "created": f.now - timedelta(seconds=30),
                                                  "creator_account_id": f.account_id}))
    log().append("0123456789ABC", "create", "sent", project="DEMO", type="Task", parent="-",
                 assignee="me", summary="Rotate certs")
    assert main(["reconcile", "0123456789abc", "--json"], mkctx(f), stdin_tty=False) == 10
    err = json.loads(capsys.readouterr().err)["error"]
    assert (err["op"], err["candidates"]) == ("0123456789ABC", ["DEMO-7"])
    assert main(["reconcile", "0123456789ABF"], mkctx(f)) == 6
    assert main(["reconcile", "bad"], mkctx(f)) == 2


def test_add_confirmed_log_failure_exits_12_with_key(capsys, monkeypatch):
    f = fake()
    orig = ActionLog.append

    def append(self, op, action, state, **kw):
        if state == "confirmed":
            raise OSError(28, "No space left on device")
        orig(self, op, action, state, **kw)

    monkeypatch.setattr(ActionLog, "append", append)
    assert main(["add", "-p", "DEMO", "X", "--json"], mkctx(f)) == 12
    out = capsys.readouterr()
    assert json.loads(out.out)["key"] == "DEMO-6"
    assert "created DEMO-6; the action log could not be updated" in out.err
    assert len([c for c in f.calls if c[0] == "create_issue"]) == 1


def test_cli_add_field_repeatable(capsys):
    from jbench.models import AllowedValue, FieldMeta
    from tests.services.test_destination import SUB, TASK
    meta = [FieldMeta(field_id="description", name="Description", required=False, has_default=False,
                      schema_type="string"),
            FieldMeta(field_id="priority", name="Priority", required=False, has_default=False,
                      schema_type="priority", allowed_values=[AllowedValue(id="1", name="High")])]
    f = fake(fields={("DEMO", TASK.id): meta})
    code = main(["add", "-p", "DEMO", "--field", "Description=x", "--field", "Priority=High", "X"], mkctx(f))
    assert code == 0
    c = next(c for c in f.calls if c[0] == "create_issue")
    assert c[1]["priority"] == {"id": "1"} and c[1]["description"]["type"] == "doc"
    f2 = fake(fields={("DEMO", SUB.id): meta})
    assert main(["sub", "demo-5", "--field", "Priority=id:1", "Y"], mkctx(f2)) == 0
