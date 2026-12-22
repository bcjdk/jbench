from datetime import UTC, datetime, timedelta

from jbench.models import IssueRef, Project
from jbench.tui.board_model import (
    COLUMNS,
    Selection,
    ViewState,
    build_lanes,
    column_counts,
    column_of,
    hidden_count,
    move,
    reselect,
    selected_issue,
)
from tests.helpers import DEMO, mk

OPS = Project(id="11", key="OPS", name="Operations")
WEB = Project(id="12", key="WEB", name="Website")
T0 = datetime(2026, 1, 1, tzinfo=UTC)


def iss(n, project=DEMO, cat="new", level=None, parent=None, age=0, summary="s", **kw):
    i = mk(n, summary=summary, project=project)
    upd = {"status_category": cat, "hierarchy_level": level, "updated": T0 - timedelta(days=age),
           "parent": IssueRef(key=parent) if parent else None}
    return i.model_copy(update={**upd, **kw})


def keys(lane, col):
    return [c.issue.key for c in lane.columns[col]]


def test_columns_by_category():
    assert len(COLUMNS) == 3
    assert [column_of(iss(1, cat=c)) for c in ("new", "indeterminate", "done", "unknown")] == [0, 1, 2, 0]
    (lane,) = build_lanes([iss(1), iss(2, cat="indeterminate"), iss(3, cat="done")], ViewState())
    assert lane.counts == (1, 1, 1)
    assert column_counts([lane]) == (1, 1, 1)


def test_unknown_category_flagged():
    (lane,) = build_lanes([iss(1, cat="unknown"), iss(2)], ViewState())
    assert [(c.issue.key, c.flagged) for c in lane.columns[0]] == [("DEMO-1", True), ("DEMO-2", False)]


def test_lanes_sorted_by_key_and_empty_hidden():
    lanes = build_lanes([iss(1, project=OPS), iss(2)], ViewState())
    assert [la.project.key for la in lanes] == ["DEMO", "OPS"]
    assert build_lanes([], ViewState()) == []
    assert build_lanes([iss(1)], ViewState(filter_text="zzz")) == []


def test_filter_matches_key_summary_project():
    issues = [iss(1, summary="Fix Router"), iss(2, project=OPS, summary="x")]
    f = lambda t: [c.issue.key for la in build_lanes(issues, ViewState(filter_text=t))
                   for col in la.columns for c in col]
    assert f("router") == ["DEMO-1"]
    assert f("ops-2") == ["OPS-2"]
    assert f("operations") == ["OPS-2"]
    assert f("demo") == ["DEMO-1"]


def test_ordering_updated_desc_then_key():
    (lane,) = build_lanes([iss(3, age=1), iss(2, age=0), iss(1, age=0)], ViewState())
    assert keys(lane, 0) == ["DEMO-1", "DEMO-2", "DEMO-3"]
    (lane,) = build_lanes([iss(1, age=5), iss(2, age=0)], ViewState())
    assert keys(lane, 0) == ["DEMO-2", "DEMO-1"]


def test_compact_groups_child_only_same_lane_column():
    issues = [
        iss(1, age=0), iss(2, age=3), iss(3, age=1, level=-1, parent="DEMO-1"),
        iss(4, age=9, level=-1, parent="DEMO-1"),
        iss(5, age=2, level=-1, parent="DEMO-1", cat="done"),  # other column
        iss(6, project=OPS, level=-1, parent="DEMO-1"),  # other lane
    ]
    (demo, ops) = build_lanes(issues, ViewState(compact=True))
    assert keys(demo, 0) == ["DEMO-1", "DEMO-3", "DEMO-4", "DEMO-2"]
    assert [c.child_of for c in demo.columns[0]] == [None, "DEMO-1", "DEMO-1", None]
    assert demo.columns[2][0].child_of is None
    assert ops.columns[0][0].child_of is None
    (plain,) = build_lanes(issues[:4], ViewState())
    assert keys(plain, 0) == ["DEMO-1", "DEMO-3", "DEMO-2", "DEMO-4"]
    assert all(c.child_of is None for c in plain.columns[0])


def test_parent_labels_subtask_and_epic_child():
    issues = [iss(1, level=-1, parent="DEMO-9"), iss(2, level=0, parent="DEMO-8"),
              iss(3, level=0), iss(4, level=1)]
    (lane,) = build_lanes(issues, ViewState())
    labels = {c.issue.key: c.parent_label for c in lane.columns[0]}
    assert labels == {"DEMO-1": "Sub-task of DEMO-9", "DEMO-2": "Under DEMO-8",
                      "DEMO-3": None, "DEMO-4": None}


def many(n):
    return [iss(i, age=i) for i in range(1, n + 1)]


def test_visible_rows_and_hidden_count():
    (lane,) = build_lanes(many(5), ViewState())
    assert hidden_count(lane, 0) == 2 and hidden_count(lane, 1) == 0
    (lane,) = build_lanes(many(5), ViewState(expanded=frozenset({"DEMO"})))
    assert lane.expanded and hidden_count(lane, 0) == 0
    assert lane.counts[0] == 5


def test_move_into_hidden_rows_requests_expand():
    lanes = build_lanes(many(5), ViewState())
    sel = move(lanes, Selection(0, 0, 2), "down")
    assert sel == Selection(0, 0, 3)
    assert sel.row >= 3 and not lanes[0].expanded
    expanded = build_lanes(many(5), ViewState(expanded=frozenset({"DEMO"})))
    assert move(expanded, Selection(0, 0, 4), "down") == Selection(0, 0, 4)  # clamps
    assert move(expanded, Selection(0, 0, 0), "up") == Selection(0, 0, 0)


def test_move_skips_collapsed_and_empty():
    issues = [iss(1), iss(2, cat="done"), iss(3, project=OPS), iss(4, project=OPS, cat="done")]
    lanes = build_lanes(issues, ViewState(collapsed=frozenset({"OPS"})))
    assert move(lanes, Selection(0, 0, 0), "right") == Selection(0, 2, 0)  # skips empty col 1
    assert move(lanes, Selection(0, 2, 0), "left") == Selection(0, 0, 0)
    assert move(lanes, Selection(0, 0, 0), "down") == Selection(1, 0, -1)  # collapsed lane = header
    assert move(lanes, Selection(0, 0, 0), "left") == Selection(0, 0, 0)


def test_move_crosses_lanes():
    issues = [iss(1), iss(2, project=OPS), iss(3, project=OPS, age=1), iss(4, project=OPS, cat="done")]
    lanes = build_lanes(issues, ViewState())
    assert move(lanes, Selection(0, 0, 0), "down") == Selection(1, 0, 0)
    assert move(lanes, Selection(1, 0, 1), "up") == Selection(1, 0, 0)
    assert move(lanes, Selection(1, 0, 0), "up") == Selection(0, 0, 0)
    # column 2 only has cards in OPS: down from DEMO col 0 stays; up lands on last visible row
    lanes = build_lanes([iss(1, project=OPS)] + many(5), ViewState())
    assert move(lanes, Selection(1, 0, 0), "up") == Selection(0, 0, 2)
    assert move([], Selection(0, 0, 0), "down") is None


def test_reselect_same_issue_and_nearest():
    lanes = build_lanes([iss(1), iss(2, cat="done"), iss(3, project=OPS)], ViewState())
    assert reselect(lanes, "3") == Selection(1, 0, 0)
    assert selected_issue(lanes, Selection(0, 2, 0)).key == "DEMO-2"
    assert reselect(lanes, "gone") is None
    assert reselect(lanes, "gone", Selection(5, 1, 4)) == Selection(1, 0, 0)
    assert reselect(lanes, "gone", Selection(0, 1, 0)) in (Selection(0, 0, 0), Selection(0, 2, 0))
    assert reselect([], "x", Selection(0, 0, 0)) is None
    assert selected_issue(lanes, Selection(9, 0, 0)) is None


def test_signature_changes_only_when_rendered_content_changes():
    base = [iss(1), iss(2, level=-1, parent="DEMO-1")]
    sig = lambda issues, **v: build_lanes(issues, ViewState(**v))[0].signature()
    s0 = sig(base)
    assert sig(list(base)) == s0
    assert sig([base[0].model_copy(update={"updated": T0 + timedelta(days=1)}), base[1]]) == s0
    for change in ({"summary": "new"}, {"status": "Blocked"}, {"priority": "High"}, {"issue_type": "Bug"},
                   {"status_category": "unknown"}):
        assert sig([base[0].model_copy(update=change), base[1]]) != s0, change
    assert sig([base[0], base[1].model_copy(update={"parent": IssueRef(key="DEMO-7")})]) != s0
    assert sig(base, collapsed=frozenset({"DEMO"})) != s0
    assert sig(base, expanded=frozenset({"DEMO"})) != s0
    assert sig(base, compact=True) != s0
    assert sig(base + [iss(3)]) != s0
    # a card hidden beyond the visible rows does not change the drawn signature unless counts do
    five = many(5)
    h = five[4].model_copy(update={"summary": "changed"})
    assert sig(five[:4] + [h]) == sig(five)
    assert sig(five + [iss(6, age=6)]) != sig(five)
    for same in ({"links": [IssueRef(key="X-1")]}, {"assignee_account_id": "a"},
                 {"subtasks": [IssueRef(key="DEMO-9")]}):
        assert sig([base[0].model_copy(update=same), base[1]]) == s0, same


def test_filter_casefolds():
    issues = [iss(1, summary="Straße")]
    for t in ("SS", "strasse", "STRASSE"):
        assert len(build_lanes(issues, ViewState(filter_text=t))) == 1, t
    assert build_lanes([iss(2, summary="SS")], ViewState(filter_text="ß")) != []


def test_collapsed_lane_header_navigation():
    issues = [iss(1), iss(2, project=OPS), iss(3, project=OPS, cat="done"), iss(4, project=WEB)]
    lanes = build_lanes(issues, ViewState(collapsed=frozenset({"OPS"})))
    hdr = Selection(1, 0, -1)
    assert move(lanes, Selection(0, 0, 0), "down") == hdr
    assert move(lanes, hdr, "down") == Selection(2, 0, 0)
    assert move(lanes, hdr, "up") == Selection(0, 0, 0)
    assert move(lanes, hdr, "left") == hdr and move(lanes, hdr, "right") == hdr
    assert move(lanes, Selection(2, 0, 0), "up") == hdr
    assert selected_issue(lanes, hdr) is None
    only = build_lanes([iss(1)], ViewState(collapsed=frozenset({"DEMO"})))
    assert move(only, Selection(0, 0, -1), "down") == Selection(0, 0, -1)


def test_reselect_falls_back_to_collapsed_header():
    lanes = build_lanes([iss(1), iss(2, project=OPS)], ViewState(collapsed=frozenset({"DEMO"})))
    assert reselect(lanes, "1", Selection(0, 0, 0)) == Selection(0, 0, -1)  # hidden card -> header
    assert reselect(lanes, "gone", Selection(0, 0, 0)) == Selection(0, 0, -1)
    open_ = build_lanes([iss(1)], ViewState())
    assert reselect(open_, "gone", Selection(0, 0, -1)) == Selection(0, 0, 0)  # expanded -> first card


def _op(state="sent", op="A", project="OPS"):
    from jbench.store import PendingOp
    return PendingOp(op=op, project_key=project, summary="x", parent_key=None, state=state)


def test_pending_card_first_in_todo_and_new_lane():
    lanes = build_lanes([iss(1)], ViewState(), [_op()], {"OPS": "Operations"})
    assert [la.project.key for la in lanes] == ["DEMO", "OPS"]
    ops = lanes[1]
    assert ops.pending[0].op == "A" and ops.project.name == "Operations"
    assert ops.counts == (0, 0, 0) and ops.columns == ((), (), ())
    assert build_lanes([], ViewState(), [_op()])[0].project.name == "OPS"


def test_pending_ignores_filter_and_is_not_counted():
    lanes = build_lanes([iss(1)], ViewState(filter_text="zzz"), [_op(project="DEMO")])
    assert len(lanes) == 1 and lanes[0].pending and lanes[0].counts == (0, 0, 0)
    lanes = build_lanes([iss(1)], ViewState(), [_op(project="DEMO")])
    assert lanes[0].counts == (1, 0, 0) and column_counts(lanes) == (1, 0, 0)


def test_signature_changes_with_op_state():
    a = build_lanes([], ViewState(), [_op("sent")])[0].signature()
    b = build_lanes([], ViewState(), [_op("unknown")])[0].signature()
    assert a != b


def test_selected_issue_none_on_pending_row():
    lanes = build_lanes([iss(1, project=OPS)], ViewState(), [_op()])
    assert selected_issue(lanes, Selection(0, 0, 0)).key == "OPS-1"
    assert selected_issue(lanes, Selection(0, 0, 0, pending=0)) is None


def _mark(key="DEMO-1", state="unknown", op="A", to_status="Done", status=None):
    from jbench.store import StatusMark
    return StatusMark(op=op, key=key, state=state, to_status=to_status, status=status)


def test_build_lanes_attaches_marks_by_issue_key():
    marks = {"DEMO-1": _mark("DEMO-1", "unknown"), "DEMO-9": _mark("DEMO-9", "sent")}
    lanes = build_lanes([iss(1), iss(2, project=OPS)], ViewState(), marks=marks)
    cards = {c.issue.key: c for la in lanes for col in la.columns for c in col}
    assert cards["DEMO-1"].mark == marks["DEMO-1"]
    assert cards["OPS-2"].mark is None


def test_signature_changes_with_mark_fields_only_for_visible_cards():
    sig = lambda issues, marks: build_lanes(issues, ViewState(), marks=marks)[0].signature()
    base = [iss(1)]
    plain = sig(base, {})
    assert sig(base, {}) == plain
    sent = _mark("DEMO-1", "sent", op="A", to_status="Done")
    assert sig(base, {"DEMO-1": sent}) != plain
    unknown = _mark("DEMO-1", "unknown", op="A", to_status="Done", status="Observed")
    for change in ({"state": "acked"}, {"op": "B"}, {"status": "Done"}, {"to_status": "Closed"}):
        assert sig(base, {"DEMO-1": unknown.model_copy(update=change)}) != sig(
            base, {"DEMO-1": unknown}), change
    assert sig(base, {"DEMO-1": sent}) == sig(base, {"DEMO-1": sent})
    # a mark on a hidden card does not affect the drawn signature
    five = many(5)
    assert sig(five, {"DEMO-5": _mark("DEMO-5")}) == sig(five, {})
