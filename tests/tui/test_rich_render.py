"""Console output as rich Text: same layout as the plain renderer, validated `@click` spans."""
import re

from rich.style import Style

from jbench.cli.render import render
from jbench.models import IssueRef, Project
from jbench.results import IssueDetail, IssueList, Message, Opened, ProjectList
from jbench.tui.rich_render import render_rich
from tests.helpers import DEMO, ME, fake_browser, mk
from tests.tui.test_app_layout import log_text, settle
from tests.tui.test_board_render import OPS, wait_for
from tests.tui.test_scopes_echo import make, submit

SITE = "example.atlassian.net"
LINK_RE = re.compile(r"open_ref\('[A-Z][A-Z0-9_]+(-[0-9]+)?'\)")


def clicks(text):
    return [(text.plain[s.start:s.end], s.style.meta["@click"]) for s in text.spans
            if isinstance(s.style, Style) and "@click" in s.style.meta]


def detailed():
    return mk(1, summary="first").model_copy(update={
        "parent": IssueRef(key="DEMO-100", summary="epic"),
        "subtasks": [IssueRef(key="DEMO-2", summary="child"), IssueRef(key="bad key", summary="evil')")],
        "links": [IssueRef(key="OPS-3", summary="linked", relation="blocks"),
                  IssueRef(key="x');app.quit('", summary="inj")]})


def test_render_rich_spans_only_for_valid_keys():
    issue = detailed()
    results = [IssueDetail(issue=issue),
               IssueList(issues=[issue, mk(2, summary="ops one", project=OPS)], complete=False, title="t"),
               ProjectList(projects=[DEMO, Project(id="9", key="bad", name="Bad")])]
    for result in results:
        t = render_rich(result, SITE)
        assert t.plain == render(result, "human", SITE, links=False)
        assert "\x1b" not in t.plain
        cl = clicks(t)
        assert cl and all(LINK_RE.fullmatch(a) for _, a in cl)
    cl = clicks(render_rich(IssueDetail(issue=issue), SITE))
    assert {txt for txt, _ in cl} == {"DEMO-1", "first", "DEMO", "Demo", "DEMO-100", "epic",
                                      "DEMO-2", "child", "OPS-3", "linked"}
    assert ("first", "open_ref('DEMO-1')") in cl and ("Demo", "open_ref('DEMO')") in cl
    assert ("linked", "open_ref('OPS-3')") in cl
    assert {txt for txt, _ in clicks(render_rich(results[2], SITE))} == {"DEMO", "Demo"}
    assert clicks(render_rich(IssueDetail(issue=issue), None)) == []  # no site: plain text
    assert clicks(render_rich(IssueDetail(issue=issue), "evil.example")) == []
    for other in (Message(text="hi"), Opened(url=f"https://{SITE}/browse/DEMO-1", launched=False)):
        t = render_rich(other, SITE)
        assert t.plain == render(other, "human", SITE, links=False) and clicks(t) == []


def test_render_rich_transition_status_stays_literal_text():
    from jbench.results import TransitionResult
    r = TransitionResult(op="0123456789ABC", state="confirmed", key="DEMO-1",
                         url=f"https://{SITE}/browse/DEMO-1", project="DEMO",
                         from_status="[b]x[/b]", to_status="[red]Done[/red]",
                         status="Done", notes=["[i]note[/i]"])
    t = render_rich(r, SITE)
    assert t.plain == render(r, "human", SITE, links=False)
    assert "[b]x[/b] → [red]Done[/red]" in t.plain and "[i]note[/i]" in t.plain
    assert clicks(t) == [("DEMO-1", "open_ref('DEMO-1')")]


async def test_console_list_output_links_clickable(monkeypatch):
    urls = fake_browser(monkeypatch)
    app, *_ = make(issues=[mk(1, summary="hello", assignee=ME)])
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await app.run_action("set_mode('console')")
        await submit(pilot, app, "list")
        await wait_for(pilot, lambda: "hello" in log_text(app))
        await settle(pilot)
        log = app.query_one("#console-output")
        y = next(i for i, s in enumerate(log.lines) if "hello" in s.text)
        x = log.lines[y].text.index("DEMO-1")
        await pilot.click(log, offset=(x, y - round(log.scroll_y)))
        await wait_for(pilot, lambda: urls)
        assert urls == [f"https://{SITE}/browse/DEMO-1"]
        await wait_for(pilot, lambda: f"Opened https://{SITE}/browse/DEMO-1" in log_text(app))
        assert "› open DEMO-1" in log_text(app)
        app.query_one("#console-input").focus()  # the click focused the output log
        await submit(pilot, app, "list --json")  # structured output stays plain text
        await wait_for(pilot, lambda: '"issues"' in log_text(app))
        last = log.lines[-1]
        assert not any(seg.style and seg.style.meta.get("@click") for seg in last)
