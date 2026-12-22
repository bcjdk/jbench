import csv
import io
import json
import re
from datetime import UTC, datetime

from rich.cells import cell_len

from jbench.cli.render import render
from jbench.models import Issue, IssueRef, Project
from jbench.results import IssueDetail, IssueList

SITE = "example.atlassian.net"
OSC = re.compile(r"\x1b\]8;;(.*?)\x1b\\(.*?)\x1b\]8;;\x1b\\")


def mk(key, summary="Do thing", proj=None, **kw):
    pk = key.split("-")[0]
    return Issue(
        id="1", key=key, summary=summary, status="In Progress", status_category="indeterminate",
        issue_type="Task", hierarchy_level=0, project=proj or Project(id="1", key=pk, name=f"{pk} Name"),
        updated=datetime(2026, 1, 1, tzinfo=UTC), **kw)


def lst(issues, complete=True, truncated=False):
    return IssueList(issues=issues, complete=complete, truncated=truncated, title="t")


FIVE = [mk("DEMO-1"), mk("DEMO-2"), mk("OPS-1"), mk("OPS-2"), mk("WEB-1")]


def test_human_list_links_exact_urls():
    out = render(lst(FIVE), "human", SITE, True)
    urls = sorted(m.group(1) for m in OSC.finditer(out))
    exp = [f"https://{SITE}/browse/{i.key}" for i in FIVE] * 2
    exp += [f"https://{SITE}/browse/{k}" for k in ("DEMO", "OPS", "WEB")] * 2
    assert urls == sorted(exp)
    names = {"DEMO": "DEMO Name", "OPS": "OPS Name", "WEB": "WEB Name"}
    for m in OSC.finditer(out):
        url, text = m.group(1), m.group(2)
        tail = url.rsplit("/", 1)[1]
        if "-" in tail:
            assert text == tail or text == "Do thing"
        else:
            assert text in (tail, names[tail])
    keyed = [m.group(2) for m in OSC.finditer(out) if m.group(1).rsplit("/", 1)[1] == m.group(2)]
    assert sorted(k for k in keyed if "-" in k) == sorted(i.key for i in FIVE)


def test_human_list_no_links_when_disabled():
    assert "\x1b" not in render(lst(FIVE), "human", SITE, False)
    assert "\x1b" not in render(lst(FIVE), "human", None, True)


def test_json_has_no_escape_and_urls():
    out = render(lst(FIVE), "json", SITE, True)
    assert "\x1b" not in out
    d = json.loads(out)
    assert d["issues"][0]["url"] == f"https://{SITE}/browse/DEMO-1"
    assert d["issues"][0]["project"]["url"] == f"https://{SITE}/browse/DEMO"
    assert d["issues"][0]["parent"] is None and d["complete"] is True


def test_json_detail_has_subtasks_links_parent():
    i = mk("DEMO-1", parent=IssueRef(key="DEMO-9"), subtasks=[IssueRef(key="DEMO-2", summary="s")],
           links=[IssueRef(key="OPS-1", summary="l", relation="blocks")])
    d = json.loads(render(IssueDetail(issue=i), "json", SITE, False))
    assert d["parent"]["url"].endswith("DEMO-9")
    assert d["subtasks"][0]["url"].endswith("DEMO-2")
    assert d["links"][0]["relation"] == "blocks"


def test_csv_header_no_escape_and_formula_guard():
    out = render(lst([mk("DEMO-1", '=HYPERLINK("x")')]), "csv", SITE, True)
    assert "\x1b" not in out
    rows = list(csv.reader(io.StringIO(out)))
    assert rows[0] == ["key", "project", "status", "status_category", "type", "summary", "url", "parent", "updated", "priority"]
    assert rows[1][5] == "'=HYPERLINK(\"x\")"


def test_human_list_wide_chars():
    cases = [("DEMO-1", "韓国語", "日本語のタスク" * 5), ("DEMO-22", "😀 Done", "emoji 😀😀 task"),
             ("DEMO-333", "Review", "x" * 300)]
    issues = []
    for key, status, summ in cases:
        i = mk(key, summ)
        issues.append(i.model_copy(update={"status": status}))
    out = render(lst(issues), "human", SITE, True)
    assert out.count("\x1b]8;;http") == out.count("\x1b]8;;\x1b\\")
    plain = OSC.sub(lambda m: m.group(2), out)
    offs = []
    for ln, (_, _, summ) in zip([ln for ln in plain.splitlines() if ln.startswith("  ")], cases):
        head = ln[: ln.index(summ[:3])]
        offs.append(cell_len(head))
    assert len(set(offs)) == 1 and len(offs) == 3


def test_partial_and_truncated_trailers():
    out = render(lst(FIVE, complete=False, truncated=True), "human", SITE, False)
    assert "(partial result)" in out and "(showing first 5 results)" in out
    assert "(partial" not in render(lst(FIVE), "human", SITE, False)


def test_injection_stripped():
    evil = "\x1b]8;;https://evil.example\x07x\x1b]8;;\x07"
    r = lst([mk("DEMO-1", evil)])
    assert "\x1b" not in render(r, "human", SITE, False)
    assert "evil.example" not in "".join(m.group(1) for m in OSC.finditer(render(r, "human", SITE, True)))
    assert "\x1b" not in render(r, "json", SITE, True)
    assert "\x1b" not in render(r, "csv", SITE, True)
    assert "\x1b" not in render(IssueDetail(issue=mk("DEMO-1", evil)), "human", SITE, False)


def test_project_list_alignment_with_and_without_links():
    from jbench.results import ProjectList
    pl = ProjectList(projects=[Project(id="1", key="DEMO", name="Alpha"),
                               Project(id="2", key="OPS", name="Beta")])
    plain = render(pl, "human", SITE, False).splitlines()
    linked = [OSC.sub(lambda m: m.group(2), ln) for ln in render(pl, "human", SITE, True).splitlines()]
    assert "\x1b" in render(pl, "human", SITE, True)
    assert linked == plain
    assert [ln.index(n) for ln, n in zip(plain, ("Alpha", "Beta"))] == [14, 14]


def test_render_error_sanitized():
    from jbench.cli.render import render_error
    from jbench.errors import ExitCode, JbenchError
    evil = "\x1b]8;;https://evil.example\x07x\x1b]8;;\x07"
    e = JbenchError(ExitCode.REJECTED, "rejected", evil, detail=evil, n=[evil], k=1)
    for as_json in (False, True):
        assert "\x1b" not in render_error(e, as_json)
    assert json.loads(render_error(e, True))["error"]["k"] == 1


def test_empty_project_list_human():
    from jbench.results import ProjectList
    assert render(ProjectList(projects=[]), "human", None, False) == "No projects."


def test_priority_in_human_json_and_csv():
    import json as _json

    from jbench.results import IssueDetail
    from tests.helpers import mk
    r = IssueDetail(issue=mk(1).model_copy(update={"priority": "High"}))
    assert "Priority: High" in render(r, "human", None, False)
    assert _json.loads(render(r, "json", None, False))["priority"] == "High"
    assert render(r, "csv", None, False).splitlines()[1].endswith(",High")


def _wr(**kw):
    from jbench.results import WriteResult
    base = {"op": "0123456789ABC", "state": "confirmed", "key": "DEMO-146",
            "url": f"https://{SITE}/browse/DEMO-146", "project": "DEMO", "assignee": "me"}
    return WriteResult(**(base | kw))


def test_write_result_json_shape_no_escapes():
    out = render(_wr(notes=["n"], warnings=["w"]), "json", SITE, False)
    assert json.loads(out) == {"op": "0123456789ABC", "state": "confirmed", "key": "DEMO-146",
                               "url": f"https://{SITE}/browse/DEMO-146", "project": "DEMO",
                               "assignee": "me"}
    assert "\x1b" not in out


def test_write_result_human_links_and_notes():
    out = render(_wr(notes=["Assigned to someone else"], project_name="Demo Platform"), "human", SITE, True)
    assert sorted(m.group(1) for m in OSC.finditer(out)) == [
        f"https://{SITE}/browse/DEMO", f"https://{SITE}/browse/DEMO", f"https://{SITE}/browse/DEMO-146"]
    plain = OSC.sub(lambda m: m.group(2), out)
    assert plain.splitlines() == ["Created DEMO-146 in DEMO Demo Platform", "Assigned to someone else"]
    assert "Demo Platform" not in render(_wr(project_name="Demo Platform"), "json", SITE, False)
    assert "\x1b" not in render(_wr(), "human", SITE, False)


def test_write_result_json_url_without_site_uses_result_url():
    assert json.loads(render(_wr(), "json", None, False))["url"] == f"https://{SITE}/browse/DEMO-146"


def test_write_result_warnings_rendered_sanitized():
    from jbench.cli.render import render_warnings
    assert render_warnings(_wr(warnings=["ok"])) == ["warning: ok"]
    assert all("\x1b" not in w for w in render_warnings(_wr(warnings=["a\x1b[2Jb"])))


def test_exit_code_acked_is_12():
    from jbench.cli.main import _exit_code
    assert _exit_code(_wr()) == 0
    assert _exit_code(_wr(state="acked")) == 12
    assert _exit_code(_wr(state="acked-inaccessible", key=None)) == 12


def _tr(**kw):
    from jbench.results import TransitionResult
    base = {"op": "0123456789ABC", "state": "confirmed", "key": "DEMO-123",
            "url": f"https://{SITE}/browse/DEMO-123", "project": "DEMO",
            "from_status": "In Progress", "to_status": "Done", "status": "Done"}
    return TransitionResult(**(base | kw))


def test_transition_result_json_shape_no_escapes():
    out = render(_tr(notes=["n"], warnings=["w"]), "json", SITE, False)
    d = json.loads(out)
    assert d == {"op": "0123456789ABC", "state": "confirmed", "key": "DEMO-123",
                 "url": f"https://{SITE}/browse/DEMO-123", "project": "DEMO",
                 "from": "In Progress", "to": "Done", "status": "Done"}
    assert set(d) == {"op", "state", "key", "url", "project", "from", "to", "status"}
    assert "\x1b" not in out
    evil = _tr(from_status="A\x1b[2J", to_status="B\x1b]8;;x\x07", status="C\x1b[0m")
    assert "\x1b" not in render(evil, "json", SITE, True)


def test_transition_result_human_states_links_and_notes():
    out = render(_tr(notes=["Jira moved it on to Closed"]), "human", SITE, True)
    assert sorted(m.group(1) for m in OSC.finditer(out)) == [
        f"https://{SITE}/browse/DEMO-123"]
    plain = OSC.sub(lambda m: m.group(2), out)
    assert plain.splitlines() == ["DEMO-123  In Progress → Done", "Jira moved it on to Closed"]
    assert "\x1b" not in render(_tr(), "human", SITE, False)
    for state in ("acked", "acked-inaccessible"):
        assert render(_tr(state=state), "human", SITE, False) == (
            f"DEMO-123  In Progress → Done ({state})")
    observed = render(_tr(state="observed", status="Done"), "human", SITE, False)
    assert observed == "DEMO-123 is Done (observed — jbench cannot prove its own change did it)"


def test_transition_result_warnings_rendered_sanitized():
    from jbench.cli.render import render_warnings
    assert render_warnings(_tr(warnings=["ok"])) == ["warning: ok"]
    assert all("\x1b" not in w for w in render_warnings(_tr(warnings=["a\x1b[2Jb"])))


def test_exit_code_transition_states():
    from jbench.cli.main import _exit_code
    assert _exit_code(_tr()) == 0
    assert _exit_code(_tr(state="observed", status="Done")) == 0
    assert _exit_code(_tr(state="acked", status=None)) == 12
    assert _exit_code(_tr(state="acked-inaccessible", status=None)) == 12


def test_unknown_outcome_json_error_has_op_and_candidates():
    from jbench.cli.render import render_error
    from jbench.errors import unknown_outcome
    e = unknown_outcome("0123456789ABC")
    e.extra.update(op="0123456789ABC", candidates=["DEMO-1", "DEMO-2"])
    err = json.loads(render_error(e, True))["error"]
    assert err["code"] == 10 and err["op"] == "0123456789ABC"
    assert err["candidates"] == ["DEMO-1", "DEMO-2"]
    assert "jbench reconcile 0123456789ABC" in render_error(e, False)


def test_describe_op_create_and_transition():
    from jbench.actionlog import OpRecord
    from jbench.cli.render import describe_op
    c = OpRecord(op="OP1", action="create", state="unknown", first_ts="t", last_ts="t",
                 fields={"project": "DEMO", "summary": "Draft rollback"})
    assert describe_op(c) == 'create "Draft rollback" in DEMO'
    t = OpRecord(op="OP2", action="transition", state="unknown", first_ts="t", last_ts="t",
                 fields={"key": "DEMO-123", "from": "In Progress", "transition": "31", "to": "Done"})
    assert describe_op(t) == 'transition DEMO-123 "In Progress" → Done'


def test_pending_and_candidates_render():
    from jbench.actionlog import OpRecord
    from jbench.results import Candidates, PendingList
    r = OpRecord(op="OP1", action="create", state="unknown", first_ts="t", last_ts="t",
                 fields={"project": "DEMO", "summary": "Do it", "key": "DEMO-9"})
    assert render(PendingList(ops=[r]), "human", SITE, False) == 'OP1  unknown  create  DEMO  "Do it"  DEMO-9'
    assert json.loads(render(PendingList(ops=[r]), "json", SITE, False))["ops"][0]["op"] == "OP1"
    c = Candidates(op="OP1", issues=[mk("DEMO-9", "Do it")])
    assert render(c, "human", SITE, False) == "DEMO-9  Do it"
    assert json.loads(render(c, "json", SITE, False))["op"] == "OP1"
