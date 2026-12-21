from datetime import UTC, datetime, timedelta

import pytest

from jbench.cache import Snapshot
from jbench.results import IssueList
from jbench.store import BoardStore, StatusMark
from tests.helpers import mk

T0 = datetime(2026, 1, 1, tzinfo=UTC)
NOW = datetime(2026, 6, 1, tzinfo=UTC)


class Clk:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


@pytest.fixture
def clk():
    return Clk()


@pytest.fixture
def store(clk):
    return BoardStore(clock=clk, now=lambda: NOW)


def run(*issues, complete=True):
    return IssueList(issues=list(issues), complete=complete, title="t")


def upd(issue, minutes):
    return issue.model_copy(update={"updated": T0 + timedelta(minutes=minutes)})


def keys(s):
    return [i.key for i in s.issues()]


def test_complete_replaces_set(store):
    store.apply_collection(1.0, run(mk(1), mk(2)))
    store.apply_collection(2.0, run(mk(2), mk(3)))
    assert keys(store) == ["DEMO-2", "DEMO-3"]
    assert store.state == "complete" and store.get("1") is None and store.get("2")


def test_partial_removes_nothing(store):
    store.apply_collection(1.0, run(mk(1), mk(2)))
    store.apply_collection(2.0, run(mk(3), complete=False))
    assert keys(store) == ["DEMO-1", "DEMO-2", "DEMO-3"]
    assert store.state == "partial"


def test_synced_at_only_on_complete(clk):
    times = iter([datetime(2026, 2, 1, tzinfo=UTC), datetime(2026, 3, 1, tzinfo=UTC)])
    s = BoardStore(clock=clk, now=lambda: next(times))
    assert s.synced_at is None
    s.apply_collection(1.0, run(mk(1), complete=False))
    assert s.synced_at is None and s.last_applied_collection_start == float("-inf")
    s.apply_collection(2.0, run(mk(1)))
    assert s.synced_at == datetime(2026, 2, 1, tzinfo=UTC)
    s.apply_collection(3.0, run(mk(1), complete=False))
    assert s.synced_at == datetime(2026, 2, 1, tzinfo=UTC)
    assert s.last_applied_collection_start == 2.0


def test_older_complete_run_after_newer_ignored(store):
    store.apply_collection(5.0, run(mk(1)))
    store.apply_collection(3.0, run(mk(2)))
    assert keys(store) == ["DEMO-1"]


def test_equal_start_token_collection_applies_without_removing(store):
    store.apply_collection(5.0, run(mk(1)))
    store.apply_collection(5.0, run(mk(2)))
    assert keys(store) == ["DEMO-1", "DEMO-2"]  # strict `<`: never remove on a tie


def test_complete_removes_only_records_older_than_run(store):
    store.apply_collection(1.0, run(mk(1)))
    store.apply_issue(10.0, mk(2))  # produced after the run below started
    store.apply_collection(5.0, run(mk(3)))
    assert keys(store) == ["DEMO-2", "DEMO-3"]


def test_reordered_refresh_never_regresses(store):
    new, old = upd(mk(1, "new"), 10), upd(mk(1, "old"), 1)
    store.apply_collection(2.0, run(new))
    store.apply_issue(1.0, old)  # slower, earlier-started response arrives late
    store.apply_collection(1.5, run(old))
    assert store.get("1").summary == "new"
    store.apply_issue(3.0, old)  # later start but older `updated`
    assert store.get("1").summary == "new"


def test_older_updated_ignored(store):
    store.apply_issue(1.0, upd(mk(1, "b"), 5))
    store.apply_issue(2.0, upd(mk(1, "a"), 4))
    assert store.get("1").summary == "b"
    store.apply_issue(3.0, upd(mk(1, "c"), 5))  # equal updated is accepted
    assert store.get("1").summary == "c"


def test_ack_blocks_request_started_before_it(store, clk):
    store.apply_issue(1.0, mk(1, "old"))
    store.note_ack("1", 10.0)
    store.apply_issue(9.0, mk(1, "stale"))
    assert store.get("1").summary == "old"
    store.apply_issue(11.0, mk(1, "fresh"))
    assert store.get("1").summary == "fresh"


def test_recent_ack_kept_when_missing_from_complete(store, clk):
    store.apply_collection(1.0, run(mk(1)))
    store.note_ack("1")  # at clk = 100
    clk.t = 700.0  # exactly 600 s later
    store.apply_collection(650.0, run(mk(2)))
    assert keys(store) == ["DEMO-1", "DEMO-2"]


def test_ack_retention_expires_after_600s(store, clk):
    store.apply_collection(1.0, run(mk(1)))
    store.note_ack("1")
    clk.t = 700.5
    store.apply_collection(701.0, run(mk(2)))
    assert keys(store) == ["DEMO-2"]


def test_snapshot_records_removed_by_complete_run(store):
    store.load_snapshot(Snapshot(issues=[mk(1), mk(2)], synced_at=T0))
    assert store.state == "stale" and store.synced_at == T0 and keys(store) == ["DEMO-1", "DEMO-2"]
    store.apply_collection(0.0, run(mk(2)))  # even a start of 0 beats -inf
    assert keys(store) == ["DEMO-2"] and store.state == "complete"


def test_snapshot_loses_to_any_fetch(store):
    store.load_snapshot(Snapshot(issues=[upd(mk(1, "snap"), 5)], synced_at=T0))
    store.apply_issue(-1000.0, upd(mk(1, "net"), 6))
    assert store.get("1").summary == "net"


def test_begin_collection_returns_clock(store, clk):
    clk.t = 42.0
    assert store.begin_collection() == 42.0


def test_fail_keeps_cards(store):
    store.apply_collection(1.0, run(mk(1)))
    store.fail("auth_failed", "expired")
    assert keys(store) == ["DEMO-1"] and store.state == "auth_failed" and store.error == "expired"


def test_clear_removes_cards(store):
    store.apply_collection(1.0, run(mk(1)))
    store.clear("blocked", "other account")
    assert keys(store) == [] and store.state == "blocked" and store.error == "other account"
    store.clear("empty", None)
    assert store.state == "empty" and store.error is None


def test_complete_clears_error(store):
    store.fail("failed", "boom")
    store.apply_collection(1.0, run(mk(1)))
    assert store.error is None


def test_subscribers_called_once_per_mutation(store):
    n = []
    store.subscribe(lambda: n.append(1))
    calls = [
        lambda: store.load_snapshot(Snapshot(issues=[mk(1)], synced_at=T0)),
        lambda: store.apply_collection(1.0, run(mk(1), mk(2))),
        lambda: store.apply_collection(2.0, run(mk(3), complete=False)),
        lambda: store.apply_issue(3.0, mk(4)),
        lambda: store.note_ack("4"),
        lambda: store.fail("failed", "x"),
        lambda: store.clear("empty", None),
    ]
    for c in calls:
        n.clear()
        c()
        assert len(n) == 1


def test_clear_ignores_requests_started_before_it(store, clk):
    old = store.begin_collection()
    store.clear("blocked", "other account")
    store.apply_issue(old, mk(5))
    store.apply_collection(old, run(mk(6)))
    assert keys(store) == [] and store.state == "blocked" and store.error == "other account"
    store.clear("empty", None)
    store.apply_issue(old, mk(7))
    assert keys(store) == []  # still a pre-clear request


def test_blocked_sticky_against_fail_and_results(store):
    store.clear("blocked", "other account")
    n = []
    store.subscribe(lambda: n.append(1))
    store.fail("failed", "boom")
    store.apply_issue(store.begin_collection(), mk(1))
    store.apply_collection(store.begin_collection(), run(mk(2)))
    assert keys(store) == [] and store.state == "blocked" and store.error == "other account"
    assert n == []


def test_clear_empty_unblocks(store):
    store.clear("blocked", "x")
    store.clear("empty", None)
    store.apply_collection(store.begin_collection(), run(mk(1)))
    assert keys(store) == ["DEMO-1"] and store.state == "complete"


def test_ack_and_reread_in_same_tick_keeps_issue(store):
    store.apply_issue(store.begin_collection(), mk(1, "old"))
    store.note_ack("1")
    store.apply_issue(store.begin_collection(), mk(1, "reread"))  # constant clock
    assert store.get("1").summary == "reread"


def test_same_tick_collections_ordered(store):
    a, b = store.begin_collection(), store.begin_collection()
    assert a < b
    store.apply_collection(b, run(mk(2)))
    store.apply_collection(a, run(mk(1)))  # older, ignored
    assert keys(store) == ["DEMO-2"]


def test_load_snapshot_ignored_while_blocked(store):
    store.clear("blocked", "other account")
    n = []
    store.subscribe(lambda: n.append(1))
    store.load_snapshot(Snapshot(issues=[mk(1)], synced_at=T0))
    assert keys(store) == [] and store.state == "blocked" and store.synced_at is None and n == []


def test_apply_issue_with_token_after_clear_accepted(store):
    store.clear("empty", None)
    store.apply_issue(store.token(), mk(1))
    assert keys(store) == ["DEMO-1"]


def test_update_issue_never_inserts(store):
    store.update_issue(store.token(), mk(1, "new"))
    assert store.issues() == []
    store.apply_issue(store.token(), mk(1, "a"))
    store.update_issue(store.token(), mk(1, "b"))
    assert [i.summary for i in store.issues()] == ["b"]


def test_raising_subscriber_never_stops_others_or_the_caller(store, caplog):
    seen = []

    def boom():
        raise RuntimeError("subscriber bug")
    store.subscribe(boom)
    store.subscribe(lambda: seen.append(1))
    store.apply_issue(store.token(), mk(1))  # must not raise
    assert seen == [1] and [i.key for i in store.issues()] == ["DEMO-1"]
    assert "subscriber bug" in caplog.text


def _op(state="sent", op="A", project="DEMO"):
    from jbench.store import PendingOp
    return PendingOp(op=op, project_key=project, summary="x", parent_key=None, state=state)


def test_pending_overlay_roundtrip(store):
    calls = []
    store.subscribe(lambda: calls.append(1))
    store.set_pending(_op("sent"))
    store.set_pending(_op("sent", op="B"))
    store.set_pending(_op("unknown"))  # replaces by op id, keeps insertion order
    assert [(p.op, p.state) for p in store.pending()] == [("A", "unknown"), ("B", "sent")]
    store.drop_pending("A")
    store.drop_pending("missing")
    assert [p.op for p in store.pending()] == ["B"] and len(calls) == 4


def test_clear_drops_pending_and_rereads(store, clk):
    store.set_pending(_op())
    store.apply_collection(1.0, run(mk(1)))
    store.note_ack("1")
    store.apply_collection(clk.t, run(mk(2)))
    store.clear("blocked", "x")
    assert store.pending() == [] and store.take_rereads() == []


def test_take_rereads_once_for_ack_retained_omissions(store, clk):
    store.apply_collection(1.0, run(mk(1)))
    store.note_ack("1")
    assert store.take_rereads() == []
    store.apply_collection(clk.t + 1, run(mk(2)))
    assert store.take_rereads() == ["DEMO-1"] and store.take_rereads() == []
    store.apply_collection(clk.t + 2, run(mk(2)))  # omitted again: not re-read again
    assert store.take_rereads() == []
    store.apply_collection(clk.t + 3, run(mk(1), mk(2)))  # seen again, then omitted: once more
    store.apply_collection(clk.t + 4, run(mk(2)))
    assert store.take_rereads() == ["DEMO-1"]


def test_remove_drops_record(store):
    store.apply_collection(1.0, run(mk(1)))
    store.remove("1")
    assert keys(store) == []


def _mark(key="DEMO-1", state="sent", op="A", to_status="Done", status=None):
    return StatusMark(op=op, key=key, state=state, to_status=to_status, status=status)


def test_mark_set_drop_and_notify(store):
    calls = []
    store.subscribe(lambda: calls.append(1))
    m = _mark("DEMO-1", "sent", op="A")
    store.set_mark(m)
    assert store.marks() == {"DEMO-1": m}
    unknown = _mark("DEMO-1", "unknown", op="A")
    store.set_mark(unknown)  # replaces by issue key
    assert store.marks() == {"DEMO-1": unknown}
    other = _mark("DEMO-2", "observed", op="B", status="Done")
    store.set_mark(other)
    assert store.marks() == {"DEMO-1": unknown, "DEMO-2": other}
    store.drop_mark("DEMO-1")
    store.drop_mark("missing")  # no mark: no notification
    assert store.marks() == {"DEMO-2": other}
    assert len(calls) == 4
    view = store.marks()
    view.clear()
    assert store.marks() == {"DEMO-2": other}


def test_complete_collection_drops_observed_marks_only(store):
    store.set_mark(_mark("DEMO-1", "observed", op="A", status="Done"))
    store.set_mark(_mark("DEMO-2", "unknown", op="B"))
    store.set_mark(_mark("DEMO-3", "sent", op="C"))
    store.set_mark(_mark("DEMO-4", "acked", op="D"))
    store.apply_collection(1.0, run(mk(1), complete=False))
    assert set(store.marks()) == {"DEMO-1", "DEMO-2", "DEMO-3", "DEMO-4"}
    store.apply_collection(2.0, run(mk(1)))
    assert set(store.marks()) == {"DEMO-2", "DEMO-3", "DEMO-4"}


def test_observed_drop_by_collection_is_not_a_mark_change(store):
    store.set_mark(_mark("DEMO-1", "observed", op="A", status="Done"))
    token = store.token()
    store.apply_collection(store.token(), run(mk(1)))
    assert store.marks() == {}
    assert store.recover_mark(token, _mark("DEMO-1", "unknown", op="B")) is True
    assert store.marks()["DEMO-1"].op == "B"


def test_recover_mark_installs_when_key_unchanged(store):
    token = store.token()
    m = _mark("DEMO-1", "unknown", op="A")
    calls = []
    store.subscribe(lambda: calls.append(1))
    assert store.recover_mark(token, m) is True
    assert store.marks() == {"DEMO-1": m} and calls == [1]
    assert store.recover_mark(token, _mark("DEMO-1", "unknown", op="B")) is False
    assert store.marks()["DEMO-1"].op == "A"


def test_recover_mark_skips_newer_set(store):
    token = store.token()
    newer = _mark("DEMO-1", "acked", op="B")
    store.set_mark(newer)
    calls = []
    store.subscribe(lambda: calls.append(1))
    assert store.recover_mark(token, _mark("DEMO-1", "unknown", op="A")) is False
    assert store.marks() == {"DEMO-1": newer} and calls == []


def test_recover_mark_skips_newer_drop(store):
    token = store.token()
    store.drop_mark("DEMO-1")  # dismissing no mark still counts as a newer decision
    assert store.recover_mark(token, _mark("DEMO-1", "unknown", op="A")) is False
    assert store.marks() == {}
    store.set_mark(_mark("DEMO-2", "sent", op="B"))
    token = store.token()
    store.drop_mark("DEMO-2")
    assert store.recover_mark(token, _mark("DEMO-2", "unknown", op="C")) is False
    assert store.marks() == {}


def test_clear_drops_marks_and_pre_clear_recovery(store):
    store.set_mark(_mark("DEMO-1", "unknown", op="A"))
    token = store.token()
    store.clear("blocked", "x")
    assert store.marks() == {}
    assert store.recover_mark(token, _mark("DEMO-1", "unknown", op="B")) is False
    assert store.marks() == {}
    store.clear("empty", None)
    assert store.recover_mark(store.token(), _mark("DEMO-1", "unknown", op="C")) is True
