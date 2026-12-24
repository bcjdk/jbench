"""Per-execution outcome reports (slice 4c, task 1): facts recorded by capture and reconcile."""
import asyncio
import json

import pytest

from jbench.cli.render import render_error
from jbench.errors import Cancelled, ExitCode, JbenchError
from jbench.outcome import REPORT, CreateReport, ExecReport, current
from jbench.requests import ReconcileRequest
from jbench.services import reconcile as rec
from tests.helpers import ScriptedUi
from tests.services.test_capture import OP_X, W, _fail_append_on, add, fm
from tests.services.test_destination import TASK
from tests.services.test_reconcile import R


@pytest.fixture
def w(tmp_path):
    return lambda **kw: W(tmp_path, **kw)


@pytest.fixture
def r(tmp_path, monkeypatch):
    monkeypatch.setattr(rec, "DELAYS", (0,))  # `run` has no delays parameter
    return lambda **kw: R(tmp_path, **kw)


@pytest.fixture
def rep():
    report = ExecReport()
    token = REPORT.set(report)
    yield report
    REPORT.reset(token)


class CancelUi(ScriptedUi):
    async def choose(self, title, options):
        raise Cancelled()

    async def ask_fields(self, title, specs, values):
        raise Cancelled()


# ---- create ----

async def test_create_ok_is_created(w, rep):
    w = w()
    res = await w.run(add())
    c = rep.create
    assert (c.kind, c.key, c.op, c.failure) == ("created", "DEMO-1", res.op, None)
    assert c.attempts == {res.op: "created"}


async def test_create_retrieval_failed_after_key_is_created(w, rep):
    w = w()
    w.fake.fail_next("get_issue", JbenchError(ExitCode.NETWORK, "network", "could not connect"))
    res = await w.run(add())
    assert res.state == "acked"
    assert (rep.create.kind, rep.create.key, rep.create.op) == ("created", "DEMO-1", res.op)


async def test_create_unreadable_post_response_is_uncertain(w, rep):
    w = w()
    w.fake.create_outcome = "ack_unreadable"
    e = await w.fail(add())
    assert e.code == ExitCode.UNKNOWN_OUTCOME
    c = rep.create
    assert (c.kind, c.key, c.op) == ("uncertain", None, e.extra["op"])


async def test_create_acked_log_failure_is_created(w, rep):
    w = w()
    _fail_append_on(w.log, "acked")
    e = await w.fail(add())
    assert e.code == ExitCode.UNKNOWN_OUTCOME  # public behaviour unchanged
    c = rep.create
    assert (c.kind, c.key) == ("created", "DEMO-1") and c.op == e.extra["op"]


async def test_create_lost_response_is_uncertain(w, rep):
    w = w()
    w.fake.create_outcome = "lost_after_create"
    await w.fail(add())
    assert (rep.create.kind, rep.create.op) == ("uncertain", w.lines()[0]["op"])


async def test_create_permission_rejected_is_not_created(w, rep):
    w = w()
    w.fake.fail_next("create_issue", JbenchError(ExitCode.PERMISSION, "permission_denied", "no"))
    await w.fail(add())
    c = rep.create
    assert (c.kind, c.op, c.failure) == ("not_created", None, "rejected")
    assert list(c.attempts.values()) == ["rejected"]


async def test_validation_error_has_no_attempt(w, rep):
    w = w(fields={("DEMO", TASK.id): [fm("customfield_1", "Team", schema_type="team")]})
    e = await w.fail(add(), ScriptedUi())
    assert e.category == "unsupported_fields"
    c = rep.create
    assert (c.kind, c.attempts, c.failure) == ("not_created", {}, "other")


async def test_duplicate_guard_declined_is_not_created(w, rep):
    w = w()
    w.log.append(OP_X, "create", "sent", project="DEMO", type="Task", parent="-", assignee="me",
                 summary="Draft rollback steps")
    e = await w.fail(add())
    assert e.code == ExitCode.UNKNOWN_OUTCOME and e.extra["op"] == OP_X
    assert (rep.create.kind, rep.create.attempts) == ("not_created", {})


async def test_cancel_before_send_is_not_created(w, rep):
    w = w(fields={("DEMO", TASK.id): [fm("customfield_1", "Team")]})
    with pytest.raises(Cancelled):
        await w.run(add(), CancelUi())
    c = rep.create
    assert (c.kind, c.attempts, c.failure) == ("not_created", {}, "cancelled")


async def test_rejected_then_cancelled_retry_is_not_created(w, rep):
    w = w(required_server_fields={"DEMO": ["customfield_2"]},
          fields={("DEMO", TASK.id): [fm("customfield_2", "Approver note", required=False)]})
    e = await w.fail(add(), CancelUi())
    assert e.code == ExitCode.REJECTED
    c = rep.create
    assert (c.kind, c.failure) == ("not_created", "cancelled")
    assert list(c.attempts.values()) == ["rejected"]


async def test_cancel_during_post_is_uncertain(w, rep):
    w = w()
    started = asyncio.Event()

    async def slow(fields, properties):
        started.set()
        await asyncio.sleep(30)

    w.fake.create_issue = slow
    task = asyncio.create_task(w.run(add()))
    await started.wait()
    task.cancel()
    with pytest.raises(JbenchError):
        await task
    assert (rep.create.kind, rep.create.op) == ("uncertain", w.lines()[0]["op"])


async def test_no_report_outside_execution(w):
    assert current() is None
    w = w()
    res = await w.run(add())
    assert res.state == "confirmed" and current() is None


def test_create_report_kind_and_op():
    c = CreateReport()
    assert (c.kind, c.op) == ("not_created", None)
    c.sent("A")
    assert (c.kind, c.op) == ("uncertain", "A")
    c.rejected("A")
    c.unknown("B")
    c.rejected("C")
    assert (c.kind, c.op) == ("uncertain", "B")
    c.created("D", "DEMO-1")
    assert (c.kind, c.op, c.key) == ("created", "D", "DEMO-1")


# ---- reconcile ----

async def test_reconcile_marker_found(r, rep):
    r = r()
    op = await r.lost()
    res = await rec.run(op, r.ctx, ScriptedUi(interactive=False))
    assert res.key == "DEMO-1"
    assert (rep.reconcile.op, rep.reconcile.kind, rep.reconcile.new_key) == (op, "found", "DEMO-1")


async def test_reconcile_user_pick_found(r, rep):
    r = r(properties_supported=False)
    r.issue(8, "Investigate timeout", ago=20)
    r.sent()
    await rec.run(OP_X, r.ctx, ScriptedUi(choices=[0]))
    assert (rep.reconcile.kind, rep.reconcile.new_key) == ("found", "DEMO-8")


async def test_reconcile_acked_retry_found(r, rep):
    r = r()
    r.fake.fail_next("get_issue", JbenchError(ExitCode.NETWORK, "network", "could not connect"))
    acked = await r.run(add())
    await rec.run(acked.op, r.ctx, ScriptedUi(interactive=False))
    assert (rep.reconcile.op, rep.reconcile.kind, rep.reconcile.new_key) == (acked.op, "found", "DEMO-1")


async def test_reconcile_decide_later_unresolved(r, rep):
    r = r()
    r.issue(7, "Investigate timeout", ago=30)
    r.sent()
    with pytest.raises(JbenchError):
        await rec.run(OP_X, r.ctx, ScriptedUi(choices=[2]))
    assert rep.reconcile.kind == "unresolved"


async def test_reconcile_truncated_unresolved(r, rep):
    r = r(page_size=1)
    for n in (1, 2, 3):
        r.issue(n, f"x{n}", ago=n)
    for n in (1, 2):
        r.log.append(f"0123456789AB{n}", "create", "acked", key=f"DEMO-{n}")
    r.sent()
    with pytest.raises(JbenchError):
        await rec.run(OP_X, r.ctx, ScriptedUi(interactive=False))
    assert rep.reconcile.kind == "unresolved"


async def test_reconcile_nothing_found_noninteractive_unresolved(r, rep):
    r = r()
    r.sent()
    with pytest.raises(JbenchError):
        await rec.run(OP_X, r.ctx, ScriptedUi(interactive=False))
    assert (rep.reconcile.op, rep.reconcile.kind) == (OP_X, "unresolved")


async def test_reconcile_again_created(r, rep):
    r = r()
    r.sent()
    res = await rec.run(OP_X, r.ctx, ScriptedUi(choices=[0]))
    rr = rep.reconcile
    assert (rr.kind, rr.new_op, rr.new_key) == ("again_created", res.op, "DEMO-1")
    assert rep.create is None  # the child report keeps the inner create apart


async def test_reconcile_again_uncertain(r, rep):
    r = r()
    r.sent()
    r.fake.create_outcome = "lost_after_create"
    with pytest.raises(JbenchError):
        await rec.run(OP_X, r.ctx, ScriptedUi(choices=[0]))
    new_op = next(o for o in r.log.operations() if o != OP_X)
    assert (rep.reconcile.kind, rep.reconcile.new_op) == ("again_uncertain", new_op)


async def test_reconcile_again_rejected(r, rep):
    r = r()
    r.sent()
    r.fake.fail_next("create_issue", JbenchError(ExitCode.PERMISSION, "permission_denied", "no"))
    with pytest.raises(JbenchError):
        await rec.run(OP_X, r.ctx, ScriptedUi(choices=[0]))
    new_op = next(o for o in r.log.operations() if o != OP_X)  # the replacement's operation
    assert (rep.reconcile.kind, rep.reconcile.new_op) == ("again_rejected", new_op)


async def test_reconcile_again_cancelled_before_send(r, rep):
    r = r(fields={("DEMO", "10001"): [fm("customfield_1", "Team")]})
    r.sent()

    class Ui(CancelUi):
        async def choose(self, title, options):
            return 0

    with pytest.raises(Cancelled):
        await rec.run(OP_X, r.ctx, Ui())
    assert rep.reconcile.kind == "again_not_sent"
    assert [(o.op, o.state) for o in r.log.unresolved()] == [(OP_X, "unknown")]  # A is still unknown


async def test_reconcile_again_rejected_then_metadata_error_has_no_kind(r, rep):
    r = r(required_server_fields={"DEMO": ["customfield_9"]})
    r.sent()
    orig, calls = r.fake.create_fields, []

    async def flaky(*a):
        calls.append(a)
        if len(calls) > 1:  # the refetch after Jira named a field
            raise JbenchError(ExitCode.NETWORK, "network", "down")
        return await orig(*a)

    r.fake.create_fields = flaky
    with pytest.raises(JbenchError):
        await rec.run(OP_X, r.ctx, ScriptedUi(choices=[0]))
    assert len(r.creates()) == 1 and rep.reconcile.kind is None


async def test_reconcile_again_rejected_then_unsupported_fields_has_no_kind(r, rep):
    r = r(required_server_fields={"DEMO": ["reporter"]},
          fields={("DEMO", "10001"): [fm("reporter", "Reporter", required=False, schema_type="user")]})
    r.sent()
    with pytest.raises(JbenchError) as e:
        await rec.run(OP_X, r.ctx, ScriptedUi(choices=[0]))
    assert e.value.category == "unsupported_fields"
    assert len(r.creates()) == 1 and rep.reconcile.kind is None


@pytest.mark.parametrize("state,extra,kind", [
    ("confirmed", {"key": "DEMO-4"}, "already_created"),
    ("acked-inaccessible", {"key": "DEMO-4"}, "already_created"),
    ("abandoned", {"reason": "create_again"}, "already_failed"),
    ("rejected", {"reason": "permission_denied"}, "already_failed"),
])
async def test_reconcile_already_terminal(r, rep, state, extra, kind):
    r = r()
    r.sent()
    r.log.append(OP_X, "create", state, **extra)
    await rec.run(OP_X, r.ctx, ScriptedUi(interactive=False))
    assert (rep.reconcile.op, rep.reconcile.kind) == (OP_X, kind)


async def test_reconcile_read_error_has_no_kind(r, rep):
    r = r()
    r.sent()
    r.fake.fail_next("search", JbenchError(ExitCode.NETWORK, "network", "down"))
    with pytest.raises(JbenchError):
        await r.run(ReconcileRequest(op=OP_X))
    assert (rep.reconcile.op, rep.reconcile.kind) == (OP_X, None)


# ---- contract ----

async def test_error_json_has_no_report_keys(w, rep):
    w = w()
    w.fake.create_outcome = "lost_after_create"
    e = await w.fail(add())
    assert rep.create is not None
    body = json.loads(render_error(e, True))["error"]
    assert set(body) == {"code", "category", "message", "op"}
    assert set(e.extra) == {"op"}


# ---- fix round 1 ----

async def test_rejection_stays_rejected_when_its_journal_line_fails(w, rep):
    w = w()
    w.fake.fail_next("create_issue", JbenchError(ExitCode.PERMISSION, "permission_denied", "no"))
    _fail_append_on(w.log, "rejected")
    e = await w.fail(add())
    assert e.code == ExitCode.UNKNOWN_OUTCOME  # public behaviour unchanged
    c = rep.create
    assert (c.kind, c.op, c.failure) == ("not_created", None, "other")
    assert list(c.attempts.values()) == ["rejected"]


def _gate_sent_append(log):
    """Hold the *next* `sent` line until released, so a cancel lands while it is journaled."""
    import threading
    gate, entered = threading.Event(), asyncio.Event()
    loop = asyncio.get_running_loop()
    orig = log.append

    def slow_append(op, action, state, **kw):
        if state == "sent":
            loop.call_soon_threadsafe(entered.set)
            gate.wait(5)
        orig(op, action, state, **kw)

    log.append = slow_append
    return gate, entered


async def _cancel_while_journaling_sent(log, coro, *, fail_rejected_line=False):
    """Cancel `coro` while its `sent` line is being written; barriers only, waits bounded."""
    from tests.services.test_capture import _fail_append_on
    gate, entered = _gate_sent_append(log)
    if fail_rejected_line:
        _fail_append_on(log, "rejected")
    task = asyncio.create_task(coro)
    try:
        await asyncio.wait_for(entered.wait(), 5)
        task.cancel()  # delivered to the awaiting task now, before the gate opens
    finally:
        gate.set()
    done, _ = await asyncio.wait([task], timeout=5)
    assert done, "the cancelled execution did not finish"
    return task


@pytest.mark.parametrize("fail_rejected_line", [False, True])
async def test_cancel_while_journaling_sent_is_not_created(w, rep, fail_rejected_line):
    w = w()
    task = await _cancel_while_journaling_sent(w.log, w.run(add()),
                                               fail_rejected_line=fail_rejected_line)
    with pytest.raises((asyncio.CancelledError, OSError)):
        task.result()
    assert w.creates() == []
    assert w.states() == (["sent"] if fail_rejected_line else ["sent", "rejected"])
    c = rep.create
    assert (c.kind, c.attempts) == ("not_created", {})


@pytest.mark.parametrize("fail_rejected_line", [False, True])
async def test_reconcile_again_cancelled_while_journaling_sent_is_not_sent(r, rep, fail_rejected_line):
    r = r()
    r.sent()
    task = await _cancel_while_journaling_sent(
        r.log, rec.run(OP_X, r.ctx, ScriptedUi(choices=[0])), fail_rejected_line=fail_rejected_line)
    with pytest.raises((asyncio.CancelledError, OSError)):
        task.result()
    assert r.creates() == []
    assert rep.reconcile.kind == "again_not_sent"
    assert [(o.op, o.state) for o in r.log.unresolved() if o.op == OP_X] == [(OP_X, "unknown")]


@pytest.mark.parametrize("how", ["created", "rejected", "uncertain"])
async def test_reconcile_again_abandon_log_failure_has_no_kind(r, rep, how):
    from tests.services.test_capture import _fail_append_on
    r = r()
    r.sent()
    if how == "rejected":
        r.fake.fail_next("create_issue", JbenchError(ExitCode.PERMISSION, "permission_denied", "no"))
    elif how == "uncertain":
        r.fake.create_outcome = "lost_after_create"
    _fail_append_on(r.log, "abandoned")
    try:
        await rec.run(OP_X, r.ctx, ScriptedUi(choices=[0]))
    except JbenchError:
        pass
    assert len(r.creates()) == 1
    assert [o.op for o in r.log.unresolved() if o.op == OP_X] == [OP_X]
    assert (rep.reconcile.kind, rep.reconcile.new_op, rep.reconcile.new_key) == (None, None, None)
