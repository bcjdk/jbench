import json
from pathlib import Path

import httpx
import pytest
import respx

from jbench.errors import ExitCode, JbenchError
from jbench.jira.rest import RestJira

FIX = Path(__file__).parent.parent / "fixtures"
BASE = "https://api.atlassian.com/ex/jira/00000000-0000-0000-0000-000000000001"
MARKER = [{"key": "jbench.op", "value": {"op": "op-1"}}]


def load(n):
    return json.loads((FIX / n).read_text())


def client():
    async def sleep(s):
        pass
    return RestJira(BASE, "user@example.com", "tok", sleep=sleep)


async def test_create_returns_id_and_key_with_marker():
    with respx.mock(assert_all_mocked=True) as r:
        route = r.post(f"{BASE}/rest/api/3/issue").respond(201, json=load("create_response.json"))
        assert await client().create_issue({"summary": "x"}, MARKER) == ("10100", "DEMO-146")
        body = json.loads(route.calls[0].request.content)
    assert body == {"fields": {"summary": "x"}, "properties": MARKER}


async def test_create_omits_properties_when_none():
    with respx.mock(assert_all_mocked=True) as r:
        route = r.post(f"{BASE}/rest/api/3/issue").respond(201, json=load("create_response.json"))
        await client().create_issue({"summary": "x"}, None)
        assert "properties" not in json.loads(route.calls[0].request.content)


async def test_create_timeout_is_unknown_and_attempted_once():
    with respx.mock(assert_all_mocked=True) as r:
        route = r.post(f"{BASE}/rest/api/3/issue").mock(side_effect=httpx.ReadTimeout("t"))
        with pytest.raises(JbenchError) as e:
            await client().create_issue({"summary": "x"}, None)
        assert route.call_count == 1
    assert e.value.code == ExitCode.UNKNOWN_OUTCOME


@pytest.mark.parametrize("resp", [
    httpx.Response(201, json={}), httpx.Response(201, content=b"<html>"),
    httpx.Response(201, json={"id": 5, "key": "DEMO-1"}), httpx.Response(201, json=[1]),
    httpx.Response(201, content=b""),
    httpx.Response(201, json={"id": "5", "key": "../x"})])
async def test_create_unreadable_ack_is_code_12(resp):
    with respx.mock(assert_all_mocked=True) as r:
        r.post(f"{BASE}/rest/api/3/issue").mock(return_value=resp)
        with pytest.raises(JbenchError) as e:
            await client().create_issue({"summary": "x"}, None)
    assert (e.value.code, e.value.category) == (ExitCode.ACKED_DETAILS_UNAVAILABLE, "ack_unreadable")
    assert e.value.code != ExitCode.NETWORK


async def test_400_sets_sanitized_field_errors():
    with respx.mock(assert_all_mocked=True) as r:
        r.post(f"{BASE}/rest/api/3/issue").respond(400, json=load("create_error_fields.json"))
        with pytest.raises(JbenchError) as e:
            await client().create_issue({"summary": "x"}, None)
    assert e.value.code == ExitCode.REJECTED
    assert e.value.extra["field_errors"] == {"customfield_10050": "Team is required.",
                                             "assignee": "User cannot be assigned[31m"}
    assert "Request was invalid" in e.value.message


async def test_issue_types_concatenates_pages():
    page = load("createmeta_issuetypes.json")
    p1 = {**page, "issueTypes": page["issueTypes"][:2], "total": 3}
    p2 = {**page, "issueTypes": page["issueTypes"][2:], "startAt": 2, "total": 3}
    with respx.mock(assert_all_mocked=True) as r:
        route = r.get(f"{BASE}/rest/api/3/issue/createmeta/DEMO/issuetypes").mock(side_effect=[
            httpx.Response(200, json=p1), httpx.Response(200, json=p2)])
        got = await client().issue_types("DEMO")
        assert [c.request.url.params["startAt"] for c in route.calls] == ["0", "2"]
    assert [(t.id, t.name, t.subtask, t.hierarchy_level) for t in got] == [
        ("10001", "Task", False, 0), ("10002", "Bug", False, 0), ("10003", "Sub-task", True, -1)]


async def test_issue_types_accepts_values_key():
    page = load("createmeta_issuetypes.json")
    page["values"] = page.pop("issueTypes")
    with respx.mock(assert_all_mocked=True) as r:
        r.get(f"{BASE}/rest/api/3/issue/createmeta/DEMO/issuetypes").respond(200, json=page)
        assert len(await client().issue_types("DEMO")) == 3


async def test_create_fields_maps_schema_and_allowed_values():
    with respx.mock(assert_all_mocked=True) as r:
        r.get(f"{BASE}/rest/api/3/issue/createmeta/DEMO/issuetypes/10001").respond(
            200, json=load("createmeta_fields_task.json"))
        got = await client().create_fields("DEMO", "10001")
    by = {f.field_id: f for f in got}
    assert by["summary"].required and not by["summary"].has_default and by["summary"].schema_type == "string"
    assert by["priority"].has_default and by["priority"].system == "priority"
    team = by["customfield_10050"]
    assert (team.schema_type, team.items) == ("array", "option") and team.custom
    assert [(a.id, a.name) for a in team.allowed_values] == [("20001", "Alpha"), ("20002", "Beta")]


async def test_create_fields_accepts_values_key():
    page = load("createmeta_fields_task.json")
    page["values"] = page.pop("fields")
    with respx.mock(assert_all_mocked=True) as r:
        r.get(f"{BASE}/rest/api/3/issue/createmeta/DEMO/issuetypes/10001").respond(200, json=page)
        assert len(await client().create_fields("DEMO", "10001")) == 3


async def test_property_returns_value_and_404_is_none():
    with respx.mock(assert_all_mocked=True) as r:
        r.get(f"{BASE}/rest/api/3/issue/DEMO-1/properties/jbench.op").respond(200, json=load("issue_property.json"))
        r.get(f"{BASE}/rest/api/3/issue/DEMO-2/properties/jbench.op").respond(404, json={"errorMessages": ["x"]})
        c = client()
        assert await c.get_issue_property("DEMO-1", "jbench.op") == {"op": "op-20261215-0001"}
        assert await c.get_issue_property("DEMO-2", "jbench.op") is None


async def test_transition_issue_sends_only_transition_id_when_fields_empty():
    with respx.mock(assert_all_mocked=True) as r:
        route = r.post(f"{BASE}/rest/api/3/issue/DEMO-1/transitions").respond(204)
        assert await client().transition_issue("DEMO-1", "31", {}) is None
        body = json.loads(route.calls[0].request.content)
    assert body == {"transition": {"id": "31"}}


async def test_transition_issue_sends_fields_when_nonempty_and_quotes_key():
    with respx.mock(assert_all_mocked=True) as r:
        route = r.post(f"{BASE}/rest/api/3/issue/DEMO%2F1/transitions").respond(204)
        assert await client().transition_issue("DEMO/1", "31", {"resolution": {"id": "1"}}) is None
        req = route.calls[0].request
    assert json.loads(req.content) == {"transition": {"id": "31"}, "fields": {"resolution": {"id": "1"}}}
    assert req.url.raw_path.startswith(b"/ex/jira/00000000-0000-0000-0000-000000000001/rest/api/3/issue/DEMO%2F1/transitions")


async def test_transition_issue_400_sets_field_errors():
    with respx.mock(assert_all_mocked=True) as r:
        r.post(f"{BASE}/rest/api/3/issue/DEMO-1/transitions").respond(
            400, json={"errorMessages": ["Bad request"], "errors": {"resolution": "Resolution is required"}})
        with pytest.raises(JbenchError) as e:
            await client().transition_issue("DEMO-1", "31", {})
    assert e.value.code == ExitCode.REJECTED
    assert e.value.extra["field_errors"] == {"resolution": "Resolution is required"}


async def test_transition_issue_409_is_conflict():
    with respx.mock(assert_all_mocked=True) as r:
        r.post(f"{BASE}/rest/api/3/issue/DEMO-1/transitions").respond(409, json={"errorMessages": ["changed"]})
        with pytest.raises(JbenchError) as e:
            await client().transition_issue("DEMO-1", "31", {})
    assert e.value.code == ExitCode.CONFLICT


async def test_transition_issue_connection_drop_is_unknown_and_not_retried():
    with respx.mock(assert_all_mocked=True) as r:
        route = r.post(f"{BASE}/rest/api/3/issue/DEMO-1/transitions").mock(
            side_effect=httpx.RemoteProtocolError("peer closed connection"))
        with pytest.raises(JbenchError) as e:
            await client().transition_issue("DEMO-1", "31", {})
        assert route.call_count == 1 and len(r.calls) == 1
    assert e.value.code == ExitCode.UNKNOWN_OUTCOME


@pytest.mark.parametrize("resp", [
    httpx.Response(200, content=b"<html>"),
    httpx.Response(200, json=[1]),
    httpx.Response(202, content=b""),
])
async def test_transition_issue_2xx_body_is_ignored(resp):
    with respx.mock(assert_all_mocked=True) as r:
        r.post(f"{BASE}/rest/api/3/issue/DEMO-1/transitions").mock(return_value=resp)
        assert await client().transition_issue("DEMO-1", "31", {}) is None
