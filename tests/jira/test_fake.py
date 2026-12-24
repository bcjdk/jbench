import pytest

from jbench.errors import ExitCode, JbenchError
from jbench.jira.fake import FakeJira
from jbench.models import Project
from tests.helpers import DEFAULT_WORKFLOW, DEMO, ME, OTHER, mk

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


async def test_fake_move_and_transitions_follow_status():
    f = FakeJira([mk(1)], [DEMO], workflow=DEFAULT_WORKFLOW)
    assert [(t.id, t.name) for t in await f.transitions("DEMO-1")] == [("11", "Start")]
    f.move("DEMO-1", "In Progress", "indeterminate")
    got = await f.get_issue("DEMO-1")
    assert (got.status, got.status_category) == ("In Progress", "indeterminate")
    assert [(t.id, t.name, t.to_status) for t in await f.transitions("DEMO-1")] == [
        ("31", "Resolve", "Done"), ("41", "Close", "Done"), ("21", "Back to To Do", "To Do")]
    f.move("DEMO-1", "Closed", "done")
    assert await f.transitions("DEMO-1") == []


async def test_fake_transition_rejects_stale_id_and_missing_fields():
    f = FakeJira([mk(1)], [DEMO], workflow=DEFAULT_WORKFLOW)
    f.move("DEMO-1", "In Progress", "indeterminate")
    with pytest.raises(JbenchError) as e:
        await f.transition_issue("DEMO-1", "11", {})
    assert e.value.code == ExitCode.REJECTED
    assert e.value.message == "Jira rejected the request: Transition id '11' is not valid for this issue."
    assert e.value.extra == {"field_errors": {}}
    with pytest.raises(JbenchError) as e:
        await f.transition_issue("DEMO-1", "31", {})
    assert e.value.code == ExitCode.REJECTED
    assert e.value.extra["field_errors"] == {"resolution": "Resolution is required"}
    assert f.transitioned == [] and (await f.get_issue("DEMO-1")).status == "In Progress"


async def test_fake_transition_applies_fields_and_post_functions():
    f = FakeJira([mk(1)], [DEMO], workflow=DEFAULT_WORKFLOW)
    f.move("DEMO-1", "In Progress", "indeterminate")
    fields = {"resolution": {"id": "1"}}
    assert await f.transition_issue("DEMO-1", "31", fields) is None
    got = await f.get_issue("DEMO-1")
    assert (got.status, got.status_category, got.updated) == ("Done", "done", f.now)
    assert f.transitioned == [("DEMO-1", "31", fields)]

    g = FakeJira([mk(2)], [DEMO], workflow=DEFAULT_WORKFLOW)
    g.move("DEMO-2", "In Progress", "indeterminate")
    g.post_functions["31"] = {"assignee_account_id": ME}
    await g.transition_issue("DEMO-2", "31", fields)
    assert (await g.get_issue("DEMO-2")).assignee_account_id == ME

    h = FakeJira([mk(3)], [DEMO], workflow=DEFAULT_WORKFLOW)
    h.move("DEMO-3", "In Progress", "indeterminate")
    h.post_functions["41"] = {"status": "Closed", "status_category": "done"}
    await h.transition_issue("DEMO-3", "41", {})
    got = await h.get_issue("DEMO-3")
    assert (got.status, got.status_category) == ("Closed", "done")


async def test_fake_transition_outcomes():
    fields = {"resolution": {"id": "1"}}
    f = FakeJira([mk(1)], [DEMO], workflow=DEFAULT_WORKFLOW)
    f.move("DEMO-1", "In Progress", "indeterminate")
    f.transition_outcome = "lost_before"
    with pytest.raises(JbenchError) as e:
        await f.transition_issue("DEMO-1", "31", fields)
    assert e.value.code == ExitCode.UNKNOWN_OUTCOME
    assert (await f.get_issue("DEMO-1")).status == "In Progress"
    assert f.transitioned == [] and f.transition_outcome == "ok"

    f.transition_outcome = "lost_after"
    with pytest.raises(JbenchError) as e:
        await f.transition_issue("DEMO-1", "31", fields)
    assert e.value.code == ExitCode.UNKNOWN_OUTCOME
    assert (await f.get_issue("DEMO-1")).status == "Done"
    assert f.transitioned == [("DEMO-1", "31", fields)] and f.transition_outcome == "ok"


async def test_fake_transition_uses_enter_mechanics():
    f = FakeJira([mk(1)], [DEMO], workflow=DEFAULT_WORKFLOW)
    boom = JbenchError(ExitCode.NETWORK, "network", "boom")
    f.fail_next("transition_issue", boom)
    with pytest.raises(JbenchError) as e:
        await f.transition_issue("DEMO-1", "11", {})
    assert e.value is boom
    assert f.calls == [("transition_issue", "DEMO-1", "11", {})]


async def test_fake_keeps_status_ids_coherent():
    from jbench.models import TransitionMeta
    wf = {"To Do": [TransitionMeta(id="1", name="Start", to_status="In Progress",
                                   to_category="indeterminate")],
          "In Progress": []}
    f = FakeJira([mk(1)], [DEMO], workflow=wf)
    i = await f.get_issue("DEMO-1")
    (t,) = await f.transitions("DEMO-1")
    assert i.status_id and t.to_status_id and i.status_id != t.to_status_id
    await f.transition_issue("DEMO-1", "1", {})
    j = await f.get_issue("DEMO-1")
    assert j.status == "In Progress" and j.status_id == t.to_status_id
    f.move("DEMO-1", "To Do", "new")
    assert (await f.get_issue("DEMO-1")).status_id == i.status_id  # same name, same id
    f.move("DEMO-1", "Review", "indeterminate")
    assert (await f.get_issue("DEMO-1")).status_id not in (i.status_id, t.to_status_id)


async def test_fake_without_ids_leaves_them_none():
    from jbench.models import TransitionMeta
    wf = {"To Do": [TransitionMeta(id="1", name="Start", to_status="In Progress",
                                   to_category="indeterminate")]}
    f = FakeJira([mk(1)], [DEMO], workflow=wf, status_ids=False)
    assert (await f.get_issue("DEMO-1")).status_id is None
    assert (await f.transitions("DEMO-1"))[0].to_status_id is None
    await f.transition_issue("DEMO-1", "1", {})
    assert (await f.get_issue("DEMO-1")).status_id is None


async def test_fake_explicit_ids_win():
    from jbench.models import TransitionMeta
    i = mk(1).model_copy(update={"status": "In Progress", "status_id": "3"})
    wf = {"In Progress": [TransitionMeta(id="1", name="Go", to_status="Doing", to_status_id="3",
                                         to_category="indeterminate")]}
    f = FakeJira([i], [DEMO], workflow=wf)
    assert (await f.get_issue("DEMO-1")).status_id == "3"
    assert (await f.transitions("DEMO-1"))[0].to_status_id == "3"


async def test_fake_generated_ids_never_collide_with_explicit_ones():
    from jbench.models import TransitionMeta
    i = mk(1).model_copy(update={"status": "To Do", "status_id": "s2"})
    wf = {"To Do": [TransitionMeta(id="1", name="Go", to_status="In Progress",
                                   to_category="indeterminate")]}
    f = FakeJira([i], [DEMO], workflow=wf)
    (t,) = await f.transitions("DEMO-1")
    assert (await f.get_issue("DEMO-1")).status_id == "s2"
    assert t.to_status_id not in (None, "s2")
