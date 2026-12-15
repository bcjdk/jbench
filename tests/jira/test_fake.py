import pytest

from jbench.errors import ExitCode, JbenchError
from jbench.jira.fake import FakeJira
from jbench.models import Project
from tests.helpers import DEMO, ME, OTHER, mk

ME_DEFAULT = "557058:00000000-0000-0000-0000-0000000000aa"


async def test_fake_filters_assignee_vs_creator():
    f = FakeJira([mk(1, assignee=ME, creator=OTHER), mk(2, assignee=OTHER, creator=ME)], [DEMO])
    a = await f.search("assignee = currentUser()")
    c = await f.search("creator = currentUser()")
    assert [i.key for i in a.issues] == ["DEMO-1"]
    assert [i.key for i in c.issues] == ["DEMO-2"]
    t = await f.search('assignee = currentUser() AND text ~ "zzz"')
    assert t.issues == []


async def test_fake_paginates():
    f = FakeJira([mk(i, assignee=ME) for i in range(1, 6)], [DEMO], page_size=2)
    seen, tok = [], None
    while True:
        p = await f.search("assignee = currentUser()", page_token=tok)
        seen += [i.key for i in p.issues]
        if p.is_last:
            assert p.next_page_token is None
            break
        tok = p.next_page_token
    assert seen == [f"DEMO-{i}" for i in range(1, 6)]


async def test_fake_search_filters_project_and_relative_created():
    from datetime import UTC, datetime, timedelta
    now = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    old = mk(1, creator=ME).model_copy(update={"created": now - timedelta(minutes=30)})
    new = mk(2, creator=ME).model_copy(update={"created": now - timedelta(minutes=3)})
    ops = mk(3, creator=ME, project=Project(id="11", key="OPS", name="Ops")).model_copy(
        update={"created": now - timedelta(minutes=1)})
    f = FakeJira([old, new, ops], [DEMO])
    f.now = now
    jql = "project = DEMO AND creator = currentUser() AND created >= -5m ORDER BY created DESC"
    assert [i.key for i in (await f.search(jql)).issues] == ["DEMO-2"]
    assert [i.key for i in (await f.search("project = OPS")).issues] == ["OPS-3"]


async def test_fake_create_semantics():
    f = FakeJira([], [DEMO], default_assignee={"DEMO": None})
    i, k = await f.create_issue({"project": {"key": "DEMO"}, "summary": "a", "issuetype": {"id": "10001"}},
                                [{"key": "jbench.op", "value": {"op": "o1"}}])
    got = await f.get_issue(k)
    assert (got.id, got.key, got.creator_account_id, got.assignee_account_id) == (i, "DEMO-1", ME_DEFAULT, None)
    assert got.created == f.now and f.created == [got] and f.properties[(k, "jbench.op")] == {"op": "o1"}
    assert await f.get_issue_property(k, "jbench.op") == {"op": "o1"}
    assert await f.get_issue_property(k, "nope") is None
    _, k2 = await f.create_issue({"project": {"key": "DEMO"}, "summary": "b",
                                  "assignee": {"accountId": f.account_id}}, None)
    assert k2 == "DEMO-2" and (await f.get_issue(k2)).assignee_account_id == f.account_id


async def test_fake_create_outcomes_are_one_shot():
    f = FakeJira([], [DEMO])
    fields = {"project": {"key": "DEMO"}, "summary": "a"}
    f.create_outcome = "lost_after_create"
    with pytest.raises(JbenchError) as e:
        await f.create_issue(fields, None)
    assert e.value.code == ExitCode.UNKNOWN_OUTCOME and len(f.created) == 1
    f.create_outcome = "lost_before_create"
    with pytest.raises(JbenchError):
        await f.create_issue(fields, None)
    assert len(f.created) == 1
    f.create_outcome = "ack_unreadable"
    with pytest.raises(JbenchError) as e:
        await f.create_issue(fields, None)
    assert e.value.code == ExitCode.ACKED_DETAILS_UNAVAILABLE and len(f.created) == 2
    assert f.create_outcome == "ok"
    await f.create_issue(fields, None)
    assert len(f.created) == 3


async def test_fake_create_rejections():
    f = FakeJira([], [DEMO], properties_supported=False, reject_assignee_me={"DEMO"},
                 required_server_fields={"DEMO": ["customfield_10050"]})
    with pytest.raises(JbenchError) as e:
        await f.create_issue({"project": {"key": "DEMO"}, "summary": "a"}, [{"key": "k", "value": {}}])
    assert "properties" in e.value.extra["field_errors"] and e.value.code == ExitCode.REJECTED
    with pytest.raises(JbenchError) as e:
        await f.create_issue({"project": {"key": "DEMO"}, "summary": "a",
                              "assignee": {"accountId": f.account_id}}, None)
    assert set(e.value.extra["field_errors"]) == {"assignee", "customfield_10050"}
    assert f.created == []


async def test_fake_search_lag_hides_new_issue():
    f = FakeJira([], [DEMO], search_lag=2)
    await f.create_issue({"project": {"key": "DEMO"}, "summary": "a"}, None)
    jql = "project = DEMO AND creator = currentUser() AND created >= -5m"
    assert (await f.search(jql)).issues == []
    assert (await f.search(jql)).issues == []
    assert len((await f.search(jql)).issues) == 1


async def test_fake_createmeta():
    from jbench.models import FieldMeta, IssueTypeMeta
    t = IssueTypeMeta(id="10001", name="Task", subtask=False, hierarchy_level=0)
    fm = FieldMeta(field_id="summary", name="Summary", required=True, has_default=False, schema_type="string")
    f = FakeJira([], [DEMO], issue_types={"DEMO": [t]}, fields={("DEMO", "10001"): [fm]})
    assert await f.issue_types("DEMO") == [t] and await f.create_fields("DEMO", "10001") == [fm]
    assert await f.issue_types("OPS") == []


async def test_fake_properties_keyed_by_prop_and_order_by_created_desc():
    from datetime import timedelta
    f = FakeJira([], [DEMO])
    _, k = await f.create_issue({"project": {"key": "DEMO"}, "summary": "a"},
                                [{"key": "other.prop", "value": {"x": 1}}, {"key": "jbench.op", "value": {"op": "o"}}])
    assert await f.get_issue_property(k, "other.prop") == {"x": 1}
    assert await f.get_issue_property(k, "jbench.op") == {"op": "o"}
    f.now += timedelta(minutes=1)
    await f.create_issue({"project": {"key": "DEMO"}, "summary": "b"}, None)
    jql = "project = DEMO AND created >= -5m ORDER BY created DESC"
    assert [i.key for i in (await f.search(jql)).issues] == ["DEMO-2", "DEMO-1"]
