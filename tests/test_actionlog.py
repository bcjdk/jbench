import os
import stat
import sys
from datetime import UTC, datetime, timedelta

import pytest
import respx

from jbench.actionlog import OP_RE, ActionLog, new_op_id
from jbench.cli.main import main
from jbench.config import Config
from jbench.context import AppContext
from jbench.errors import ExitCode, JbenchError
from jbench.jira.fake import FakeJira
from tests.test_config import ACCT, CLOUD

NOW = datetime(2026, 12, 13, 17, 2, 11, tzinfo=UTC)
CFG = Config(site_host="example.atlassian.net",
             api_base=f"https://api.atlassian.com/ex/jira/{CLOUD}", token_type="scoped",
             email="user@example.com", cloud_id=CLOUD, account_id=ACCT, display_name="Example User")


def mk(tmp_path, now=NOW, **kw):
    return ActionLog(tmp_path / "actions.log", clock=lambda: now, **kw)


def test_append_format(tmp_path):
    log = mk(tmp_path)
    log.append("01JF7Q8M00", "create", "sent", project="DEMO", summary="Draft rollback steps")
    assert log.lines(10) == [('2026-12-13T17:02:11Z op=01JF7Q8M00 action=create state=sent '
                             'project=DEMO summary="Draft rollback steps"')]


def test_parse_roundtrip_quotes_and_backslashes(tmp_path):
    log = mk(tmp_path)
    log.append("A", "create", "sent", summary='say "hi" a=b \\ end', none=None)
    d = log.parse(log.lines(1)[0])
    assert d["summary"] == 'say "hi" a=b \\ end'
    assert d["none"] == "-" and d["op"] == "A" and d["ts"] == "2026-12-13T17:02:11Z"


def test_newlines_sanitized(tmp_path):
    log = mk(tmp_path)
    log.append("A", "create", "sent", summary="a\nb\x1b[31mc")
    assert len(log.lines(10)) == 1
    assert "\x1b" not in log.lines(1)[0]


@pytest.mark.parametrize("key", ["token", "API_Token", "password", "Authorization", "client_secret"])
def test_secret_keys_rejected(tmp_path, key):
    with pytest.raises(ValueError):
        mk(tmp_path).append("A", "x", "sent", **{key: "v"})


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_file_mode_0600(tmp_path):
    log = mk(tmp_path)
    log.append("A", "x", "sent")
    assert stat.S_IMODE(os.stat(log.path).st_mode) == 0o600
    log.prune()
    assert stat.S_IMODE(os.stat(log.path).st_mode) == 0o600


def test_prune_keeps_unresolved_and_recent(tmp_path):
    old = mk(tmp_path, now=NOW - timedelta(days=100))
    old.append("DONE", "create", "sent")
    old.append("DONE", "create", "confirmed")
    old.append("PEND", "create", "sent")
    log = mk(tmp_path)
    log.append("NEW", "create", "confirmed")
    assert log.unresolved_ops() == ["PEND"]
    assert log.prune() == 2
    ops = [log.parse(ln)["op"] for ln in log.lines(10)]
    assert ops == ["PEND", "NEW"]


def test_clear_refuses_with_unresolved(tmp_path):
    log = mk(tmp_path)
    log.append("PEND", "create", "unknown")
    with pytest.raises(JbenchError) as e:
        log.clear(force=False)
    assert (e.value.code, e.value.category) == (ExitCode.USAGE, "unresolved_ops")
    assert "1 unresolved operation" in e.value.message and "--force" in e.value.message
    assert "log pending" not in e.value.message  # not implemented yet
    assert log.lines(10)


def test_clear_force(tmp_path):
    log = mk(tmp_path)
    log.append("PEND", "create", "sent")
    log.clear(force=True)
    assert log.lines(10) == []


def test_op_ids_sortable_and_unique():
    ids = [new_op_id() for _ in range(500)]
    assert all(len(i) == 13 for i in ids) and len(set(ids)) == 500
    assert new_op_id()[:9] >= ids[0][:9]


async def test_auth_failure_logged(tmp_path):
    log = mk(tmp_path)
    ctx = AppContext(config_loader=lambda: CFG, token_getter=lambda c: "tok",
                     actionlog_factory=lambda: log)
    with respx.mock(assert_all_mocked=True) as r:
        r.get(url__regex=r".*").respond(401)
        a = await ctx.adapter()
        with pytest.raises(JbenchError):
            await a._request("GET", "/rest/api/3/myself", idempotent=True)
    assert "action=auth state=failed status=401" in log.lines(1)[0]


async def test_auth_hook_swallows_log_failure():
    def boom():
        raise OSError("disk")
    ctx = AppContext(config_loader=lambda: CFG, token_getter=lambda c: "tok",
                     actionlog_factory=boom)
    with respx.mock(assert_all_mocked=True) as r:
        r.get(url__regex=r".*").respond(401)
        a = await ctx.adapter()
        with pytest.raises(JbenchError) as e:
            await a._request("GET", "/rest/api/3/myself", idempotent=True)
    assert e.value.category == "auth_failed"


def test_log_command_shows_last_lines(tmp_path, capsys):
    log = mk(tmp_path)
    for i in range(3):
        log.append(f"OP{i}", "create", "confirmed")

    def f():
        return AppContext.for_tests(FakeJira([], []), config=CFG, actionlog=log)
    assert main(["log", "--limit", "2"], f, True, True) == 0
    out = capsys.readouterr().out
    assert "OP0" not in out and "OP1" in out and "OP2" in out
    log.append("P", "create", "sent")
    assert main(["log", "clear"], f, True, True) == ExitCode.USAGE
    assert main(["log", "clear", "--force"], f, True, True) == 0
    assert log.lines(10) == []


def test_torn_last_line_not_glued(tmp_path):
    log = mk(tmp_path)
    log.append("P1", "create", "sent", summary="x")
    with open(log.path, "ab") as f:
        f.write(b'2026-12-13T17:02:11Z op=P3 action=create state=sent summary="half')
    log.append("P2", "create", "confirmed")
    assert len(log.lines(10)) == 3
    assert "P1" in log.unresolved_ops()


def test_short_write_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(os, "write", lambda fd, data: len(data) - 1)
    with pytest.raises(OSError):
        mk(tmp_path).append("A", "x", "sent")


def _concurrent(tmp_path, op):
    import threading
    import time
    old = mk(tmp_path, now=NOW - timedelta(days=100))
    old.append("OLD", "create", "confirmed")
    log, other = mk(tmp_path), mk(tmp_path)
    real = log._all
    threads = []

    def racing():
        out = real()
        t = threading.Thread(target=lambda: other.append("RACE", "create", "confirmed"))
        t.start()
        threads.append(t)
        time.sleep(0.3)
        return out
    log._all = racing
    op(log)
    threads[0].join()
    assert any("op=RACE" in ln for ln in log.lines(10))


def test_prune_serialized_with_append(tmp_path):
    _concurrent(tmp_path, lambda log: log.prune())


def test_clear_serialized_with_append(tmp_path):
    _concurrent(tmp_path, lambda log: log.clear(force=True))


def test_op_id_sortable_across_old_wrap():
    def at(ms):
        return lambda: datetime.fromtimestamp(ms / 1000, UTC)
    assert new_op_id(at(2**30 - 1))[:9] < new_op_id(at(2**30))[:9]


@pytest.mark.parametrize("key", ["x\nop", "a b", "a=b", "ts", "A", "1a"])
def test_bad_keys_rejected(tmp_path, key):
    with pytest.raises(ValueError):
        mk(tmp_path).append("A", "x", "sent", **{key: "v"})


def test_append_without_pread(tmp_path, monkeypatch):
    monkeypatch.delattr(os, "pread", raising=False)
    log = mk(tmp_path)
    log.append("P1", "create", "sent")
    with open(log.path, "ab") as f:
        f.write(b"torn")
    log.append("P2", "create", "confirmed")
    assert len(log.lines(10)) == 3 and log.unresolved_ops() == ["P1"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_actionlog_file_and_dir_modes(tmp_path):
    log = ActionLog(tmp_path / "new" / "actions.log")
    log.append("0000000000000", "identity", "verified")
    assert stat.S_IMODE((tmp_path / "new").stat().st_mode) == 0o700
    assert stat.S_IMODE(log.path.stat().st_mode) == 0o600
    log.path.chmod(0o644)  # loosened outside jbench: tightened again on the next open
    log.append("0000000000001", "identity", "verified")
    assert stat.S_IMODE(log.path.stat().st_mode) == 0o600


def test_operations_merge_last_wins(tmp_path):
    log = mk(tmp_path)
    log.append("OPA", "create", "sent", project="DEMO", summary="x y")
    log.append("OPA", "create", "acked", key="DEMO-1")
    log.append("OPA", "create", "confirmed", key="DEMO-2")
    log.append("OPB", "create", "sent", project="OPS")
    ops = log.operations()
    a = ops["OPA"]
    assert (a.state, a.action, a.fields["key"], a.fields["project"], a.fields["summary"]) == (
        "confirmed", "create", "DEMO-2", "DEMO", "x y")
    assert a.first_ts == a.last_ts == "2026-12-13T17:02:11Z"
    assert log.keys_of_other_ops("OPA") == set()
    assert log.keys_of_other_ops("OPB") == {"DEMO-1", "DEMO-2"}  # every key ever logged, not last-wins


def test_unresolved_reports_sent_as_unknown_and_skips_abandoned(tmp_path):
    log = mk(tmp_path)
    log.append("S", "create", "sent", project="DEMO")
    log.append("U", "create", "sent")
    log.append("U", "create", "unknown")
    log.append("A", "create", "sent")
    log.append("A", "create", "abandoned")
    log.append("C", "create", "sent")
    log.append("C", "create", "confirmed", key="DEMO-3")
    assert {r.op: r.state for r in log.unresolved()} == {"S": "unknown", "U": "unknown"}
    assert sorted(log.unresolved_ops()) == ["S", "U"]


def test_op_re_matches_new_op_id():
    from jbench.actionlog import OP_RE
    assert OP_RE.fullmatch(new_op_id())
    assert not OP_RE.fullmatch("short") and not OP_RE.fullmatch("I" * 13)


def test_op_ids_unique_when_the_clock_does_not_move():
    # Windows' clock ticks every ~15 ms: many ids share one millisecond.
    t = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    ids = [new_op_id(lambda: t) for _ in range(5000)]
    assert len(set(ids)) == 5000 and ids == sorted(ids)
    assert all(OP_RE.fullmatch(i) for i in ids)


def test_keys_of_other_ops_ignores_transition_lines(tmp_path):
    log = mk(tmp_path)
    log.append("OPA", "create", "sent", project="DEMO")
    log.append("OPA", "create", "acked", key="DEMO-1")
    log.append("OPB", "transition", "sent", key="DEMO-1", **{"from": "In Progress"},
               transition="31", to="Done")
    assert log.keys_of_other_ops("OPA") == set()
    assert log.keys_of_other_ops("OPC") == {"DEMO-1"}
    only = mk(tmp_path / "b")
    only.append("OPB", "transition", "sent", key="DEMO-1", **{"from": "In Progress"},
                transition="31", to="Done")
    assert only.keys_of_other_ops("OPC") == set()


async def test_append_writes_given_action(tmp_path):
    from jbench.services.capture import _append
    log = mk(tmp_path)
    await _append(log, "OP1", "sent", action="transition", key="DEMO-123",
                  **{"from": "In Progress"}, transition="31", to="Done")
    d = log.parse(log.lines(1)[0])
    assert (d["op"], d["action"], d["state"], d["key"]) == (
        "OP1", "transition", "sent", "DEMO-123")


async def test_outcome_writes_given_action(tmp_path):
    from jbench.services.capture import _outcome
    log = mk(tmp_path)
    await _outcome(log, "OP1", "unknown", action="transition", reason="timeout")
    assert log.parse(log.lines(1)[0])["action"] == "transition"
