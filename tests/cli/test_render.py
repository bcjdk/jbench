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
