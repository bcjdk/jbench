import csv
import io
import json
import re
from datetime import datetime, timezone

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
        updated=datetime(2026, 1, 1, tzinfo=timezone.utc), **kw)


def lst(issues, complete=True, truncated=False):
    return IssueList(issues=issues, complete=complete, truncated=truncated, title="t")


FIVE = [mk("DEMO-1"), mk("DEMO-2"), mk("OPS-1"), mk("OPS-2"), mk("WEB-1")]


def test_human_list_links_exact_urls():
    out = render(lst(FIVE), "human", SITE, True)
    urls = sorted(m.group(1) for m in OSC.finditer(out))
    exp = [f"https://{SITE}/browse/{i.key}" for i in FIVE] * 2
    exp += [f"https://{SITE}/browse/{k}" for k in ("DEMO", "OPS", "WEB")] * 2
    assert urls == sorted(exp)
    for m in OSC.finditer(out):
        assert m.group(1).rsplit("/", 1)[1] in m.group(2) or m.group(2) in ("DEMO Name", "OPS Name", "WEB Name") or m.group(2)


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
    assert rows[0] == "key,project,status,status_category,type,summary,url,parent,updated".split(",")
    assert rows[1][5] == "'=HYPERLINK(\"x\")"


def test_human_list_wide_chars():
    sums = ["日本語のタスク" * 5, "emoji 😀😀 task", "x" * 300]
    out = render(lst([mk(f"DEMO-{n}", s) for n, s in enumerate(sums)]), "human", SITE, True)
    assert out.count("\x1b]8;;http") == out.count("\x1b]8;;\x1b\\")
    plain = OSC.sub(lambda m: m.group(2), out)
    offs = [cell_len(ln.split("In Progress")[0]) for ln in plain.splitlines() if "In Progress" in ln]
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
