"""Slice 4a / Task 6: `status` and `done` CLI commands, rendering, exit codes, interrupts."""
import asyncio
import json
import signal
import threading
import time

import click
import pytest

from jbench.actionlog import ActionLog
from jbench.cli.main import main
from jbench.config import identity_dir
from jbench.context import AppContext
from jbench.errors import ExitCode, JbenchError
from jbench.jira.fake import FakeJira
from jbench.models import TransitionMeta
from jbench.results import TransitionResult
from jbench.store import BoardStore
from jbench.tui.app import JbenchApp
from jbench.tui.console import Console
from tests.cli.test_read_commands import CFG, mkctx
from tests.helpers import DEFAULT_WORKFLOW, DEMO, ME, mk
from tests.services.test_destination import OPS, STD

CLOSE = TransitionMeta(id="41", name="Close", to_status="Done", to_category="done")
START = TransitionMeta(id="11", name="Start", to_status="In Progress", to_category="indeterminate")
DONE_WORKFLOW = {"In Progress": [CLOSE], "To Do": [START], "Done": []}


def issue(status="In Progress", category="indeterminate", n=1):
    return mk(n, summary="Task", assignee=ME).model_copy(
        update={"status": status, "status_category": category})


def fake(workflow=None, status="In Progress", category="indeterminate"):
    return FakeJira([issue(status, category)], [DEMO, OPS],
                    workflow=workflow if workflow is not None else DONE_WORKFLOW,
                    issue_types={"DEMO": list(STD), "OPS": list(STD)})


def log() -> ActionLog:
    return ActionLog(identity_dir("data", CFG.identity) / "actions.log")


def _kill_when(events):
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


def test_status_json_is_exactly_eight_keys_and_no_escapes(capsys):
    f = fake()
    assert main(["status", "DEMO-1", "Done", "--json"], mkctx(f)) == 0
    out = capsys.readouterr().out
    assert "\x1b" not in out
    d = json.loads(out)
    assert set(d) == {"op", "state", "key", "url", "project", "from", "to", "status"}
    assert len(d) == 8
    assert (d["state"], d["key"], d["project"], d["from"], d["to"], d["status"]) == (
        "confirmed", "DEMO-1", "DEMO", "In Progress", "Done", "Done")
    assert d["url"] == "https://example.atlassian.net/browse/DEMO-1"


def test_status_unquoted_target_words_join_with_one_space(capsys):
    f = fake(DEFAULT_WORKFLOW, status="To Do", category="new")
    assert main(["status", "DEMO-1", "In", "Progress"], mkctx(f), False, False) == 0
    assert capsys.readouterr().out.strip() == "DEMO-1  To Do → In Progress"
    assert f.transitioned == [("DEMO-1", "11", {})]


def test_status_lowercase_key_and_target_normalise(capsys):
    f = fake()
    assert main(["status", "demo-1", "done"], mkctx(f), False, False) == 0
    assert capsys.readouterr().out.strip() == "DEMO-1  In Progress → Done"
    assert f.transitioned == [("DEMO-1", "41", {})]


def test_status_no_input_lists_transitions_exit_3(capsys):
    f = fake(DEFAULT_WORKFLOW)
    assert main(["status", "DEMO-1", "--no-input"], mkctx(f), True, True) == 3
    err = capsys.readouterr().err
    assert "Resolve → Done" in err and "Close → Done" in err and "Back to To Do → To Do" in err
    assert log().lines(10) == [] and f.transitioned == []


def test_done_ambiguous_done_transitions_no_input_exit_3(capsys):
    f = fake(DEFAULT_WORKFLOW)
    assert main(["done", "DEMO-1", "--no-input"], mkctx(f), True, True) == 3
    err = capsys.readouterr().err
    assert "Resolve → Done" in err and "Close → Done" in err
    assert "Back to To Do" not in err
    assert log().lines(10) == [] and f.transitioned == []


def test_done_single_done_transition_executes(capsys):
    f = fake()
    assert main(["done", "DEMO-1", "--json"], mkctx(f)) == 0
    d = json.loads(capsys.readouterr().out)
    assert (d["state"], d["to"], d["status"]) == ("confirmed", "Done", "Done")
    assert f.transitioned == [("DEMO-1", "41", {})]


def test_status_invalid_key_and_target_exit_2_before_token(capsys):
    def ctx():  # configured but no token: any token lookup would be exit 4
        return AppContext(config_loader=lambda: CFG, env={})

    assert main(["status", "DEMO-1;x", "Done"], ctx) == 2
    assert "invalid issue key" in capsys.readouterr().err
    assert main(["status", "DEMO-1", "Do\x01ne"], ctx) == 2
    err = capsys.readouterr().err
    assert "target" in err and "\x01" not in err
    assert main(["done", "DEMO-1;x"], ctx) == 2
    capsys.readouterr()
    assert log().lines(10) == []


@pytest.mark.skipif(not hasattr(signal, "pthread_kill"), reason="POSIX signals")
def test_sigint_during_post_is_unknown_exit_10(capsys):
    f = fake()
    started = threading.Event()
    orig = f.transition_issue

    async def slow(key, tid, fields):
        started.set()
        f.delay = 30
        try:
            return await orig(key, tid, fields)
        finally:
            f.delay = 0

    f.transition_issue = slow
    t = _kill_when([started])
    try:
        code = main(["status", "DEMO-1", "Done", "--json"], mkctx(f))
    finally:
        t.join()
    assert code == 10
    err = json.loads(capsys.readouterr().err)["error"]
    assert err["category"] == "unknown_outcome" and "jbench reconcile" in err["message"]
    rows = [ActionLog.parse(ln) for ln in log().lines(10)]
    assert [r["state"] for r in rows] == ["sent", "unknown"]
    assert err["op"] == rows[0]["op"]
    assert f.transitioned == []


def _confirm_read_hook(f):
    reading = threading.Event()
    orig = f.get_issue

    async def get_issue(key):
        if f.transitioned:
            reading.set()
            await asyncio.sleep(30)
        return await orig(key)

    f.get_issue = get_issue
    return reading


@pytest.mark.skipif(not hasattr(signal, "pthread_kill"), reason="POSIX signals")
def test_sigint_during_confirm_read_exit_12(capsys):
    f = fake()
    reading = _confirm_read_hook(f)
    t = _kill_when([reading])
    try:
        code = main(["status", "DEMO-1", "Done"], mkctx(f), False, False)
    finally:
        t.join()
    assert code == 12
    out = capsys.readouterr()
    assert out.out == ""
    assert "Jira accepted the change of DEMO-1 to Done" in out.err
    assert "don't change it again" in out.err
    assert [ActionLog.parse(ln)["state"] for ln in log().lines(10)] == ["sent", "acked"]


@pytest.mark.skipif(not hasattr(signal, "pthread_kill"), reason="POSIX signals")
def test_sigint_during_confirm_read_json_error_has_op(capsys):
    f = fake()
    reading = _confirm_read_hook(f)
    t = _kill_when([reading])
    try:
        code = main(["status", "DEMO-1", "Done", "--json"], mkctx(f), False, False)
    finally:
        t.join()
    assert code == 12
    out = capsys.readouterr()
    assert out.out == ""
    assert "\x1b" not in out.err
    err = json.loads(out.err)["error"]
    op = ActionLog.parse(log().lines(10)[0])["op"]
    assert (err["code"], err["category"], err["op"]) == (12, "acked", op)
    assert "Jira accepted" in err["message"]


@pytest.mark.skipif(not hasattr(signal, "pthread_kill"), reason="POSIX signals")
def test_sigint_after_conflict_rejection_exit_7(capsys):
    f = fake()
    f.fail_next("transition_issue", JbenchError(ExitCode.CONFLICT, "conflict", "stale"))
    reading = threading.Event()
    orig = f.get_issue

    async def get_issue(key):
        if any(c[0] == "transition_issue" for c in f.calls):
            reading.set()
            await asyncio.sleep(30)
        return await orig(key)

    f.get_issue = get_issue
    t = _kill_when([reading])
    try:
        code = main(["status", "DEMO-1", "Close"], mkctx(f), False, False)
    finally:
        t.join()
    assert code == 7
    out = capsys.readouterr()
    assert "rejected the status change" in out.err and "nothing changed" in out.err
    rows = [ActionLog.parse(ln) for ln in log().lines(10)]
    assert [r["state"] for r in rows] == ["sent", "rejected"]
    assert rows[1]["reason"] == "conflict"
    assert f.transitioned == []


def test_ctrl_c_in_conflict_picker_exit_7(capsys, monkeypatch):
    f = fake(DEFAULT_WORKFLOW)
    orig = f.transition_issue

    async def conflict_post(key, tid, fields):
        f.move(key, "In Review", "indeterminate")
        return await orig(key, tid, fields)

    f.transition_issue = conflict_post
    f.fail_next("transition_issue", JbenchError(ExitCode.CONFLICT, "conflict", "stale"))

    def abort(*a, **kw):
        raise KeyboardInterrupt

    monkeypatch.setattr(click.termui, "visible_prompt_func", abort)
    assert main(["status", "DEMO-1", "Close"], mkctx(f), True, True) == 7
    out = capsys.readouterr()
    assert "rejected the status change" in out.err
    assert "cancelled" not in out.err
    assert [ActionLog.parse(ln)["state"] for ln in log().lines(10)] == [
        "sent", "rejected", "rejected"]
    assert len([c for c in f.calls if c[0] == "transition_issue"]) == 1


def test_ctrl_c_in_picker_before_send_exit_130(capsys, monkeypatch):
    f = fake()

    def abort(*a, **kw):
        raise KeyboardInterrupt

    monkeypatch.setattr(click.termui, "visible_prompt_func", abort)
    assert main(["status", "DEMO-1"], mkctx(f), True, True) == 130
    out = capsys.readouterr()
    assert "cancelled" in out.err
    assert log().lines(10) == [] and f.transitioned == []


@pytest.mark.skipif(not hasattr(signal, "pthread_kill"), reason="POSIX signals")
def test_sigint_during_close_after_confirmed_prints_result(capsys):
    f = fake()
    closing = threading.Event()

    async def slow_close():
        closing.set()
        await asyncio.sleep(30)

    f.aclose = slow_close
    t = _kill_when([closing])
    try:
        code = main(["status", "DEMO-1", "Done", "--json"], mkctx(f))
    finally:
        t.join()
    assert code == 0
    out = capsys.readouterr()
    assert "\x1b" not in out.out
    d = json.loads(out.out)
    assert (d["state"], d["key"], d["from"], d["to"], d["status"]) == (
        "confirmed", "DEMO-1", "In Progress", "Done", "Done")


def _interrupt_at_close(monkeypatch):
    import jbench.cli.main as main_mod

    async def boom(ctx):
        raise KeyboardInterrupt

    monkeypatch.setattr(main_mod, "_close", boom)


def _acked_fake():
    f = fake()
    orig = f.get_issue

    async def get_issue(key):
        if f.transitioned:
            raise JbenchError(ExitCode.NETWORK, "network", "timed out")
        return await orig(key)

    f.get_issue = get_issue
    return f


def test_escaping_interrupt_after_confirmed_renders_human_and_json(capsys, monkeypatch):
    _interrupt_at_close(monkeypatch)
    assert main(["status", "DEMO-1", "Done"], mkctx(fake()), False, False) == 0
    out = capsys.readouterr()
    assert out.out.strip() == "DEMO-1  In Progress → Done" and out.err == ""
    assert [ActionLog.parse(ln)["state"] for ln in log().lines(10)] == [
        "sent", "acked", "confirmed"]
    assert main(["status", "DEMO-1", "Done", "--json"], mkctx(fake())) == 0
    out = capsys.readouterr()
    assert out.err == "" and "\x1b" not in out.out
    d = json.loads(out.out)
    assert set(d) == {"op", "state", "key", "url", "project", "from", "to", "status"}
    assert (d["state"], d["key"], d["from"], d["to"], d["status"]) == (
        "confirmed", "DEMO-1", "In Progress", "Done", "Done")


def test_escaping_interrupt_after_acked_renders_human_and_json_exit_12(capsys, monkeypatch):
    _interrupt_at_close(monkeypatch)
    assert main(["status", "DEMO-1", "Done"], mkctx(_acked_fake()), False, False) == 12
    out = capsys.readouterr()
    assert out.out.strip() == "DEMO-1  In Progress → Done (acked)" and out.err == ""
    assert [ActionLog.parse(ln)["state"] for ln in log().lines(10)] == ["sent", "acked"]
    assert main(["status", "DEMO-1", "Done", "--json"], mkctx(_acked_fake())) == 12
    out = capsys.readouterr()
    assert out.err == "" and "\x1b" not in out.out
    d = json.loads(out.out)
    assert (d["state"], d["key"], d["status"]) == ("acked", "DEMO-1", None)


def test_status_acked_result_human_and_exit_12(capsys):
    f = fake()
    orig = f.get_issue

    async def get_issue(key):
        if f.transitioned:
            raise JbenchError(ExitCode.NETWORK, "network", "timed out")
        return await orig(key)

    f.get_issue = get_issue
    assert main(["status", "DEMO-1", "Done"], mkctx(f), False, False) == 12
    out = capsys.readouterr()
    assert out.out.strip() == "DEMO-1  In Progress → Done (acked)"
    assert "warning: DEMO-1 was changed, but its status could not be read" in out.err
    assert "do not change it again" in out.err


def test_status_acked_inaccessible_result_human_notes_exit_12(capsys):
    f = fake()
    orig = f.get_issue

    async def get_issue(key):
        if f.transitioned:
            raise JbenchError(ExitCode.PERMISSION, "permission_denied", "no")
        return await orig(key)

    f.get_issue = get_issue
    assert main(["status", "DEMO-1", "Done"], mkctx(f), False, False) == 12
    out = capsys.readouterr()
    assert out.out.splitlines() == [
        "DEMO-1  In Progress → Done (acked-inaccessible)",
        "DEMO-1 was changed, but you cannot view it in Jira",
    ]


def test_interrupted_write_maps_transition_log_states():
    from jbench.cli.main import _exit_code, _interrupted_write
    ctx = mkctx(fake())()
    op = "0123456789ABC"
    ctx.sent_ops.append(op)
    log().append(op, "transition", "sent", key="DEMO-1", **{"from": "In Progress"},
                  transition="41", to="Done")
    e = _interrupted_write(ctx)
    assert e.code == 10 and e.extra["op"] == op
    log().append(op, "transition", "acked")
    r = _interrupted_write(ctx)
    assert isinstance(r, TransitionResult)
    assert (r.state, r.key, r.from_status, r.to_status, r.status, _exit_code(r)) == (
        "acked", "DEMO-1", "In Progress", "Done", None, 12)
    assert r.url == "https://example.atlassian.net/browse/DEMO-1"
    log().append(op, "transition", "confirmed", status="Done")
    r = _interrupted_write(ctx)
    assert (r.state, r.status, _exit_code(r)) == ("confirmed", "Done", 0)
    log().append("0123456789ABD", "transition", "sent", key="DEMO-1", **{"from": "In Progress"},
                 transition="41", to="Done")
    log().append("0123456789ABD", "transition", "acked")
    log().append("0123456789ABD", "transition", "acked-inaccessible")
    ctx.sent_ops.append("0123456789ABD")
    r = _interrupted_write(ctx)
    assert (r.state, _exit_code(r)) == ("acked-inaccessible", 12)
    log().append("0123456789ABE", "transition", "sent", key="DEMO-1", **{"from": "In Progress"},
                 transition="41", to="Done")
    log().append("0123456789ABE", "transition", "rejected", reason="not_sent")
    ctx.sent_ops.append("0123456789ABE")
    assert _interrupted_write(ctx) is None
    log().append("0123456789ABF", "transition", "sent", key="DEMO-1", **{"from": "In Progress"},
                 transition="41", to="Done")
    log().append("0123456789ABF", "transition", "rejected", reason="conflict")
    ctx.sent_ops.append("0123456789ABF")
    e = _interrupted_write(ctx)
    assert (e.code, e.category) == (7, "rejected")
    assert e.message == "Jira rejected the status change (conflict); nothing changed"


async def test_console_status_matches_cli(capsys, monkeypatch):
    from tests.tui.test_app_layout import settle
    from tests.tui.test_board_render import wait_for

    cli_fake = fake()
    assert await asyncio.to_thread(main, ["status", "DEMO-1", "Done", "--json"],
                                   mkctx(cli_fake)) == 0
    cli_out = json.loads(capsys.readouterr().out)

    tui_fake = fake()
    ctx = AppContext.for_tests(tui_fake, config=CFG)
    app = JbenchApp(ctx, BoardStore(), syncer_factory=lambda c, s: None)
    results = []
    orig = app.executor.run

    async def run(req, ui):
        r = await orig(req, ui)
        results.append(r)
        return r

    monkeypatch.setattr(app.executor, "run", run)
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await app.run_action("focus_console")
        inp = app.query_one("#console-input")
        inp.value = "status DEMO-1 Done --json"
        await pilot.press("enter")
        await wait_for(pilot, lambda: not app.query_one(Console).busy)
    assert len(results) == 1 and isinstance(results[0], TransitionResult)
    r = results[0]
    assert (r.state, r.key, r.url, r.project, r.from_status, r.to_status, r.status) == (
        cli_out["state"], cli_out["key"], cli_out["url"], cli_out["project"],
        cli_out["from"], cli_out["to"], cli_out["status"])


def test_help_and_completion_offer_status_and_done():
    from jbench.cli.commands import parse_line
    from jbench.tui.complete import complete
    text = parse_line(["help"]).help.text
    assert "\n  done " in text and "\n  status " in text
    assert "Usage: jbench status" in parse_line(["help", "status"]).help.text
    assert "Usage: jbench done" in parse_line(["help", "done"]).help.text
    assert complete("status ", 7, ["DEMO-1"], []) == ["DEMO-1"]
    assert complete("done ", 5, ["DEMO-1"], []) == ["DEMO-1"]


SELF_WORKFLOW = {
    "Done": [TransitionMeta(id="43", name="Done", to_status="Done", to_category="done"),
             TransitionMeta(id="44", name="Closed", to_status="Closed", to_category="done")],
    "In Progress": [TransitionMeta(id="41", name="Done", to_status="Done", to_category="done"),
                    TransitionMeta(id="42", name="In Progress", to_status="In Progress",
                                   to_category="indeterminate")]}


def test_done_on_done_issue_json_exit_6_empty_stdout_no_operation(capsys):
    f = fake(SELF_WORKFLOW, status="Done", category="done")
    assert main(["done", "DEMO-1", "--json"], mkctx(f)) == 6
    out = capsys.readouterr()
    assert out.out == ""
    err = json.loads(out.err)["error"]
    assert err["category"] == "no_such_transition" and "already Done" in err["message"]
    assert log().lines(10) == [] and f.transitioned == []


def test_status_to_current_status_human_exit_6(capsys):
    f = fake(SELF_WORKFLOW)
    assert main(["status", "DEMO-1", "in progress"], mkctx(f), False, False) == 6
    out = capsys.readouterr()
    assert out.out == "" and "already in In Progress" in out.err
    assert log().lines(10) == [] and f.transitioned == []


def test_status_to_other_status_no_input_still_exit_0(capsys):
    f = fake(SELF_WORKFLOW)
    assert main(["status", "DEMO-1", "Done", "--no-input"], mkctx(f), True, True) == 0
    assert f.transitioned == [("DEMO-1", "41", {})]


def test_show_and_list_json_keys_unchanged_by_status_ids(capsys):
    f = fake(SELF_WORKFLOW)
    assert main(["list", "--json"], mkctx(f), True, True) == 0
    row = json.loads(capsys.readouterr().out)["issues"][0]
    assert "status_id" not in row and "status_id" not in json.dumps(row)
    assert main(["show", "DEMO-1", "--json"], mkctx(f), True, True) == 0
    assert "status_id" not in capsys.readouterr().out
