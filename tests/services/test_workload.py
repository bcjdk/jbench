import webbrowser

import pytest

from jbench.errors import ExitCode, JbenchError
from jbench.jira.fake import FakeJira
from jbench.services.workload import (
    DONE_WINDOW,
    DONE_WINDOW_FALLBACK,
    WorkloadService,
    board_jql,
)
from tests.helpers import DEMO, ME, OTHER, mk

DW = DONE_WINDOW


def test_board_jql_exact():
    base = "{} = currentUser() AND (statusCategory != Done OR statusCategoryChangedDate >= -7d)"
    assert board_jql(False, [], DW) == base.format("assignee") + " ORDER BY updated DESC"
    assert board_jql(True, [], DW) == base.format("creator") + " ORDER BY updated DESC"
    assert board_jql(False, ["DEMO", "OPS"], DW) == (
        base.format("assignee") + " AND project in (DEMO, OPS) ORDER BY updated DESC")


def test_board_jql_rejects_bad_project():
    with pytest.raises(JbenchError) as e:
        board_jql(False, ["demo)"], DW)
    assert e.value.code == ExitCode.USAGE


async def test_list_created_uses_creator():
    f = FakeJira([mk(1, assignee=ME, creator=OTHER), mk(2, assignee=OTHER, creator=ME)], [DEMO])
    r = await WorkloadService(f).list_issues(True, [])
    assert [i.key for i in r.issues] == ["DEMO-2"] and r.complete


async def test_list_dedup_and_pages():
    f = FakeJira([mk(n, assignee=ME) for n in range(1, 6)], [DEMO], page_size=2)
    r = await WorkloadService(f).list_issues(False, [])
    assert len(r.issues) == 5 and r.complete


async def test_list_later_page_network_failure_partial():
    f = FakeJira([mk(n, assignee=ME) for n in range(1, 6)], [DEMO], page_size=2)
    f.fail_on_page(1, JbenchError(ExitCode.NETWORK, "bad_response", "x"))
    r = await WorkloadService(f).list_issues(False, [])
    assert len(r.issues) == 2 and not r.complete


async def test_list_page1_failure_raises():
    f = FakeJira([mk(1, assignee=ME)], [DEMO])
    f.fail_on_page(0, JbenchError(ExitCode.NETWORK, "network", "x"))
    with pytest.raises(JbenchError):
        await WorkloadService(f).list_issues(False, [])


async def test_list_auth_failure_page2_raises():
    f = FakeJira([mk(n, assignee=ME) for n in range(1, 6)], [DEMO], page_size=2)
    f.fail_on_page(1, JbenchError(ExitCode.AUTH, "auth", "x"))
    with pytest.raises(JbenchError) as e:
        await WorkloadService(f).list_issues(False, [])
    assert e.value.code == ExitCode.AUTH


async def test_list_repeated_token_guard():
    from jbench.models import SearchPage

    class Loop(FakeJira):
        async def search(self, jql, page_token=None, max_results=100):
            return SearchPage(issues=[mk(1, assignee=ME)], next_page_token="same", is_last=False)

    r = await WorkloadService(Loop([], [DEMO])).list_issues(False, [])
    assert not r.complete and len(r.issues) == 1


async def test_done_window_fallback():
    f = FakeJira([mk(1, assignee=ME)], [DEMO])
    f.jql_results[board_jql(False, [], DONE_WINDOW_FALLBACK)] = [mk(1, assignee=ME)]
    orig = f.search

    async def search(jql, page_token=None, max_results=100):
        if DONE_WINDOW in jql:
            raise JbenchError(ExitCode.REJECTED, "rejected", "Field statusCategoryChangedDate")
        return await orig(jql, page_token, max_results)

    f.search = search
    r = await WorkloadService(f).list_issues(False, [])
    assert r.capabilities_changed == {"done_window_field": False} and len(r.issues) == 1
    f.calls.clear()
    r = await WorkloadService(f, {"done_window_field": False}).list_issues(False, [])
    assert DONE_WINDOW_FALLBACK in f.calls[0][1] and r.capabilities_changed == {}


async def test_search_escapes_quotes():
    f = FakeJira([], [DEMO])
    await WorkloadService(f).search('a"b\\c')
    assert 'text ~ "a\\"b\\\\c" ORDER BY updated DESC' in f.calls[0][1]


async def test_search_truncated_flag():
    f = FakeJira([mk(n, summary="x") for n in range(1, 4)], [DEMO], page_size=2)
    r = await WorkloadService(f).search("x")
    assert r.truncated and len(r.issues) == 2


async def test_search_key_direct_hit():
    f = FakeJira([mk(1, summary="zzz")], [DEMO])
    r = await WorkloadService(f).search("DEMO-1")
    assert [i.key for i in r.issues] == ["DEMO-1"]
    r = await WorkloadService(f).search("DEMO-9")  # NOT_FOUND ignored
    assert r.issues == []


async def test_projects_relevant_order():
    from jbench.models import Project
    ops = Project(id="11", key="OPS", name="Ops")
    f = FakeJira([mk(1, assignee=ME), mk(2, project=ops, assignee=ME),
                  mk(3, project=ops, creator=ME)], [DEMO, ops])
    r = await WorkloadService(f).projects(False)
    assert [p.key for p in r.projects] == ["OPS", "DEMO"]
    r = await WorkloadService(f).projects(True)
    assert [p.key for p in r.projects] == ["DEMO", "OPS"]


async def test_open_issue_and_project(monkeypatch):
    urls = []
    monkeypatch.setattr(webbrowser, "open", lambda u: urls.append(u) or True)
    f = FakeJira([mk(1)], [DEMO])
    s = WorkloadService(f)
    assert (await s.open("DEMO-1", "example.atlassian.net")).url == \
        "https://example.atlassian.net/browse/DEMO-1"
    await s.open("DEMO", "example.atlassian.net")
    assert urls == ["https://example.atlassian.net/browse/DEMO-1",
                    "https://example.atlassian.net/browse/DEMO"]


async def test_open_rejects_invalid_ref():
    with pytest.raises(JbenchError) as e:
        await WorkloadService(FakeJira([], [])).open("bad ref", "example.atlassian.net")
    assert e.value.code == ExitCode.USAGE


async def test_lowercase_refs_match(monkeypatch):
    urls = []
    monkeypatch.setattr(webbrowser, "open", lambda u: urls.append(u) or True)
    f = FakeJira([mk(1, summary="zzz")], [DEMO])
    s = WorkloadService(f)
    assert [i.key for i in (await s.search("demo-1")).issues] == ["DEMO-1"]
    await s.open("demo-1", "example.atlassian.net")
    await s.open("demo", "example.atlassian.net")
    assert urls == ["https://example.atlassian.net/browse/DEMO-1",
                    "https://example.atlassian.net/browse/DEMO"]
