"""One contract suite, run against RestJira (respx-mocked) and FakeJira."""
import json
from pathlib import Path

import httpx
import pytest
import respx

from jbench.errors import ExitCode, JbenchError
from jbench.jira.fake import FakeJira
from jbench.jira.rest import RestJira, issue_from_json, project_from_json
from tests.helpers import DEFAULT_WORKFLOW

FIX = Path(__file__).parent.parent / "fixtures"
BASE = "https://api.atlassian.com/ex/jira/00000000-0000-0000-0000-000000000001"
ME = "557058:00000000-0000-0000-0000-0000000000aa"


def load(n):
    return json.loads((FIX / n).read_text())


@pytest.fixture(params=["rest", "fake"])
def adapter(request):
    issues = [issue_from_json(load("issue_full.json")), issue_from_json(load("issue_sparse.json"))]
    projects = [project_from_json(p) for p in load("projects_page1.json")["values"]]
    created_issue = load("issue_sparse.json")
    created_issue.update(id="10100", key="DEMO-146")
    created_issue["fields"]["creator"] = {"accountId": ME}
    if request.param == "fake":
        yield FakeJira(issues, projects, account_id=ME, display_name="Example User", page_size=1,
                       workflow=DEFAULT_WORKFLOW)
        return
    with respx.mock(assert_all_mocked=True, assert_all_called=False) as r:
        r.get(f"{BASE}/rest/api/3/myself").respond(200, json=load("myself.json"))
        r.get(f"{BASE}/rest/api/3/issue/DEMO-1").respond(200, json=load("issue_full.json"))
        r.get(f"{BASE}/rest/api/3/issue/NOPE-1").respond(404, json={"errorMessages": ["Issue does not exist"]})
        r.get(f"{BASE}/rest/api/3/project/DEMO").respond(200, json=load("project.json"))
        r.get(f"{BASE}/rest/api/3/project/NOPE").respond(404, json={"errorMessages": ["No project"]})
        r.get(f"{BASE}/rest/api/3/project/search").respond(200, json=load("projects_page1.json"))
        r.post(f"{BASE}/rest/api/3/issue").respond(201, json=load("create_response.json"))
        r.get(f"{BASE}/rest/api/3/issue/DEMO-146").respond(200, json=created_issue)
        r.get(f"{BASE}/rest/api/3/issue/DEMO-146/properties/jbench.op").respond(200, json={
            "key": "jbench.op", "value": {"op": "op-1"}})
        r.post(f"{BASE}/rest/api/3/search/jql").mock(side_effect=[
            httpx.Response(200, json=load("search_page1.json")),
            httpx.Response(200, json=load("search_page2.json"))])
        r.get(f"{BASE}/rest/api/3/issue/DEMO-1/transitions").mock(side_effect=[
            httpx.Response(200, json=load("transitions.json")),
            httpx.Response(200, json=load("transitions_todo.json"))])

        def transition_post(request):
            body = json.loads(request.content)
            tid = body["transition"]["id"]
            if tid == "31" and "resolution" not in body.get("fields", {}):
                return httpx.Response(400, json={"errors": {"resolution": "Resolution is required"}})
            if tid in ("21", "31", "41"):
                return httpx.Response(204)
            return httpx.Response(400, json={
                "errorMessages": [f"Transition id '{tid}' is not valid for this issue."], "errors": {}})

        r.post(f"{BASE}/rest/api/3/issue/DEMO-1/transitions").mock(side_effect=transition_post)
        yield RestJira(BASE, "user@example.com", "tok")


async def test_myself(adapter):
    assert await adapter.myself() == (ME, "Example User")


async def test_get_issue(adapter):
    i = await adapter.get_issue("DEMO-1")
    assert i.key == "DEMO-1" and i.project.key == "DEMO" and i.status_category == "indeterminate"


async def test_get_issue_not_found(adapter):
    with pytest.raises(JbenchError) as e:
        await adapter.get_issue("NOPE-1")
    assert e.value.code == ExitCode.NOT_FOUND


async def test_get_project(adapter):
    p = await adapter.get_project("DEMO")
    assert (p.id, p.key, p.name) == ("10000", "DEMO", "Demo Project")
    with pytest.raises(JbenchError) as e:
        await adapter.get_project("NOPE")
    assert e.value.code == ExitCode.NOT_FOUND


async def test_search_pages_until_last(adapter):
    keys, tok = [], None
    for _ in range(5):
        page = await adapter.search("project = DEMO", page_token=tok)
        keys += [i.key for i in page.issues]
        if page.is_last:
            assert page.next_page_token is None
            break
        assert page.next_page_token
        tok = page.next_page_token
    else:
        pytest.fail("never reached last page")
    assert keys == ["DEMO-1", "DEMO-10"]


async def test_list_projects_is_last(adapter):
    projects, last = await adapter.list_projects()
    assert [p.key for p in projects][:1] == ["DEMO"] and isinstance(last, bool)
    if isinstance(adapter, RestJira):
        assert last is True and len(projects) == 2


async def test_first_search_request_omits_next_page_token():
    with respx.mock(assert_all_mocked=True) as r:
        route = r.post(f"{BASE}/rest/api/3/search/jql").mock(side_effect=[
            httpx.Response(200, json=load("search_page1.json")),
            httpx.Response(200, json=load("search_page2.json"))])
        c = RestJira(BASE, "u@example.com", "tok")
        await c.search("project = DEMO", max_results=25)
        await c.search("project = DEMO", page_token="tok-page-2", max_results=25)
        first, second = (json.loads(call.request.content) for call in route.calls)
    assert "nextPageToken" not in first and first["maxResults"] == 25 and first["jql"] == "project = DEMO"
    assert first["fields"] == ["summary", "status", "issuetype", "project", "parent", "assignee", "creator", "updated", "priority", "created"]
    assert second["nextPageToken"] == "tok-page-2"


async def _search_with(body):
    with respx.mock(assert_all_mocked=True) as r:
        r.post(f"{BASE}/rest/api/3/search/jql").respond(200, json=body)
        return await RestJira(BASE, "u@example.com", "tok").search("project = DEMO")


async def test_non_string_next_page_token_is_bad_response():
    with pytest.raises(JbenchError) as e:
        await _search_with({"issues": [], "isLast": False, "nextPageToken": 5})
    assert (e.value.code, e.value.category) == (ExitCode.NETWORK, "bad_response")


async def test_explicit_not_last_without_token_is_bad_response():
    with pytest.raises(JbenchError) as e:
        await _search_with({"issues": [], "isLast": False})
    assert (e.value.code, e.value.category) == (ExitCode.NETWORK, "bad_response")


async def test_missing_is_last_without_token_is_last():
    page = await _search_with({"issues": []})
    assert page.is_last and page.next_page_token is None


async def test_next_page_token_is_sanitized():
    page = await _search_with({"issues": [], "isLast": False, "nextPageToken": "a\x1b[0mb"})
    assert page.next_page_token == "a[0mb"


async def test_fake_search_omits_subtasks_and_links():
    from jbench.models import IssueRef
    from tests.helpers import DEMO, mk
    full = mk(1, assignee="x").model_copy(update={"subtasks": [IssueRef(key="DEMO-2")],
                                                  "links": [IssueRef(key="DEMO-3")]})
    fake = FakeJira([full], [DEMO])
    got = (await fake.search("anything")).issues[0]
    assert got.subtasks == [] and got.links == [] and got.key == "DEMO-1"
    assert (await fake.get_issue("DEMO-1")).subtasks == [IssueRef(key="DEMO-2")]


async def test_create_then_get_and_property(adapter):
    iid, key = await adapter.create_issue(
        {"project": {"key": "DEMO"}, "summary": "New", "issuetype": {"id": "10001"}},
        [{"key": "jbench.op", "value": {"op": "op-1"}}])
    got = await adapter.get_issue(key)
    assert got.id == iid and got.creator_account_id == ME
    assert await adapter.get_issue_property(key, "jbench.op") == {"op": "op-1"}


async def test_transitions_listing_reflects_current_status(adapter):
    listed = await adapter.transitions("DEMO-1")
    assert [(t.id, t.name, t.to_status, t.to_category) for t in listed] == [
        ("31", "Resolve", "Done", "done"),
        ("41", "Close", "Done", "done"),
        ("21", "Back to To Do", "To Do", "new"),
    ]
    assert await adapter.transition_issue("DEMO-1", "21", {}) is None
    assert [(t.id, t.name) for t in await adapter.transitions("DEMO-1")] == [("11", "Start")]


async def test_transition_id_from_another_status_is_rejected_and_unchanged(adapter):
    with pytest.raises(JbenchError) as e:
        await adapter.transition_issue("DEMO-1", "11", {})
    assert e.value.code == ExitCode.REJECTED
    assert "Transition id '11' is not valid for this issue." in e.value.message
    assert (await adapter.get_issue("DEMO-1")).status == "In Progress"


async def test_transition_missing_required_field_is_rejected(adapter):
    with pytest.raises(JbenchError) as e:
        await adapter.transition_issue("DEMO-1", "31", {})
    assert e.value.code == ExitCode.REJECTED
    assert e.value.extra["field_errors"] == {"resolution": "Resolution is required"}
    assert (await adapter.get_issue("DEMO-1")).status == "In Progress"
