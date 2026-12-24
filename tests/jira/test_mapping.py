import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from jbench.errors import ExitCode, JbenchError
from jbench.jira.rest import issue_from_json, project_from_json

FIX = Path(__file__).parent.parent / "fixtures"


def load(n):
    return json.loads((FIX / n).read_text())


def test_issue_from_full_payload():
    i = issue_from_json(load("issue_full.json"))
    assert (i.id, i.key, i.summary, i.status) == ("10001", "DEMO-1", "Investigate routing issue", "In Progress")
    assert i.status_category == "indeterminate" and i.issue_type == "Task" and i.hierarchy_level == 0
    assert (i.project.key, i.project.name) == ("DEMO", "Demo Project")
    assert (i.parent.key, i.parent.summary) == ("DEMO-100", "Routing epic")
    assert i.assignee_account_id.endswith("aa") and i.creator_account_id.endswith("bb")
    assert i.updated == datetime(2026, 12, 13, 17, 2, 11, 123000, tzinfo=UTC)
    assert [(s.key, s.summary) for s in i.subtasks] == [("DEMO-2", "Verify return path")]
    assert [(x.key, x.relation) for x in i.links] == [("DEMO-3", "blocks"), ("DEMO-4", "relates to")]


def test_issue_from_sparse_payload():
    i = issue_from_json(load("issue_sparse.json"))
    assert i.status_category == "unknown"
    assert i.hierarchy_level is None
    assert i.parent is None and i.assignee_account_id is None and i.creator_account_id is None
    assert i.subtasks == [] and i.links == []
    assert i.updated == datetime(2026, 12, 13, 17, 2, 11, tzinfo=UTC)


def test_mapping_sanitizes_all_strings():
    d = load("issue_full.json")
    f = d["fields"]
    f["summary"] = "bad\x1b]8;;http://x\x07title"
    f["project"]["name"] = "Pro\x1b[31mj"
    f["status"]["name"] = "Do\x00ne"
    f["parent"]["fields"]["summary"] = "p\x1b[0m"
    d["id"] = "1\x1b[31m"
    d["fields"]["project"]["id"] = "2\x1b[31m"
    i = issue_from_json(d)
    assert i.id == "1[31m" and i.project.id == "2[31m"
    assert "\x1b" not in i.summary and "\x07" not in i.summary
    assert i.project.name == "Pro[31mj" and i.status == "Done" and "\x1b" not in i.parent.summary
    assert project_from_json({"id": "1", "key": "X", "name": "a\x1bb"}).name == "ab"


def _mutate(path, value):
    def apply(d):
        *parents, last = path
        for k in parents:
            d = d[k]
        if value is _DEL:
            del d[last]
        else:
            d[last] = value
    return apply


_DEL = object()


@pytest.mark.parametrize("mutation", [
    _mutate(["fields", "summary"], _DEL),                  # KeyError
    _mutate(["fields", "status"], "Done"),                 # AttributeError on str
    _mutate(["fields", "issuetype"], None),                # TypeError
    _mutate(["fields", "updated"], "yesterday"),           # ValueError
    _mutate(["fields", "issuetype", "hierarchyLevel"], "x"),  # pydantic ValidationError
    _mutate(["fields", "project", "key"], _DEL),
])
def test_malformed_issue_is_bad_response(mutation):
    d = load("issue_full.json")
    mutation(d)
    with pytest.raises(JbenchError) as e:
        issue_from_json(d)
    assert (e.value.code, e.value.category) == (ExitCode.NETWORK, "bad_response")


def test_malformed_project_is_bad_response():
    for d in ({"id": "1"}, {"key": "X"}, None):
        with pytest.raises(JbenchError) as e:
            project_from_json(d)
        assert (e.value.code, e.value.category) == (ExitCode.NETWORK, "bad_response")


def test_invalid_account_ids_map_to_none():
    d = load("issue_full.json")
    d["fields"]["assignee"] = {"accountId": "bad id!"}
    d["fields"]["creator"] = {"displayName": "no id"}
    i = issue_from_json(d)
    assert i.assignee_account_id is None and i.creator_account_id is None


def test_assignee_display_name_mapped_and_sanitized():
    d = load("issue_full.json")
    assert issue_from_json(d).assignee_name == "Example User"
    d["fields"]["assignee"]["displayName"] = "Al\x1b[31mex Example"
    assert issue_from_json(d).assignee_name == "Al[31mex Example"
    d["fields"]["assignee"] = {"accountId": "bad id!", "displayName": "Alex Example"}
    assert issue_from_json(d).assignee_name is None
    d["fields"]["assignee"] = None
    assert issue_from_json(d).assignee_name is None
    assert issue_from_json(load("issue_sparse.json")).assignee_name is None


async def test_search_with_one_malformed_issue_exits_network():
    import respx

    from jbench.jira.rest import RestJira
    base = "https://example.atlassian.net"
    bad = load("issue_full.json")
    del bad["fields"]["summary"]
    with respx.mock(assert_all_mocked=True) as r:
        r.post(f"{base}/rest/api/3/search/jql").respond(
            200, json={"issues": [load("issue_full.json"), bad], "isLast": True})
        c = RestJira(base, "user@example.com", "tok")
        with pytest.raises(JbenchError) as e:
            await c.search("x")
        await c.aclose()
    assert (e.value.code, e.value.category) == (ExitCode.NETWORK, "bad_response")


async def test_myself_without_account_id_is_identity_error_not_crash():
    import respx

    from jbench.jira.rest import RestJira
    base = "https://example.atlassian.net"
    with respx.mock(assert_all_mocked=True) as r:
        r.get(f"{base}/rest/api/3/myself").respond(200, json={"displayName": "x"})
        c = RestJira(base, "user@example.com", "tok")
        with pytest.raises(JbenchError) as e:
            await c.myself()
        await c.aclose()
    assert e.value.category == "invalid_identity"


def test_priority_mapped_and_sanitized():
    d = load("issue_full.json")
    d["fields"]["priority"] = {"name": "Hi\x1b[31mgh"}
    assert issue_from_json(d).priority == "Hi[31mgh"
    d["fields"]["priority"] = None
    assert issue_from_json(d).priority is None
    del d["fields"]["priority"]
    assert issue_from_json(d).priority is None


def test_created_parsed_and_malformed_created_is_none():
    from datetime import UTC, datetime
    d = load("issue_full.json")
    assert issue_from_json(d).created == datetime(2026, 12, 10, 9, 30, tzinfo=UTC)
    d["fields"]["created"] = "not a date"
    i = issue_from_json(d)
    assert i.created is None and i.key == "DEMO-1"


def test_status_ids_are_parsed_from_issue_and_transitions():
    from jbench.jira.rest import transition_from_json
    assert issue_from_json(load("issue_full.json")).status_id == "3"
    t = transition_from_json(load("transitions.json")["transitions"][0])
    assert (t.to_status, t.to_status_id) == ("Done", "5")


def test_missing_or_odd_status_ids_are_none():
    from jbench.jira.rest import transition_from_json
    d = load("issue_full.json")
    del d["fields"]["status"]["id"]
    assert issue_from_json(d).status_id is None
    d["fields"]["status"]["id"] = {"n": 3}  # not a token (a JSON int is now accepted: see below)
    assert issue_from_json(d).status_id is None
    tr = load("transitions.json")["transitions"][0]
    del tr["to"]["id"]
    assert transition_from_json(tr).to_status_id is None


@pytest.mark.parametrize("bad", ["3\n", " 3", "3 ", "  ", "", "3\x1b", "3\x00", "a b", "x" * 65,
                                 {"a": 1}, ["3"], True, False, None, 3.5, 3, 0, 10001])  # ints: Jira documents string ids
def test_malformed_status_ids_are_unknown_not_repaired(bad):
    from jbench.jira.rest import transition_from_json
    d = load("issue_full.json")
    d["fields"]["status"]["id"] = bad
    assert issue_from_json(d).status_id is None
    tr = load("transitions.json")["transitions"][0]
    tr["to"]["id"] = bad
    assert transition_from_json(tr).to_status_id is None


def test_wellformed_status_ids_are_kept():
    d = load("issue_full.json")
    for ok, want in (("10001", "10001"), ("a_b-C9", "a_b-C9"), ("x" * 64, "x" * 64)):
        d["fields"]["status"]["id"] = ok
        assert issue_from_json(d).status_id == want


def test_models_never_trust_a_malformed_status_id():
    from jbench.models import Issue, TransitionMeta
    i = issue_from_json(load("issue_full.json"))
    assert Issue.model_validate({**i.model_dump(), "status_id": "3\n"}).status_id is None
    t = TransitionMeta.model_validate({"id": "1", "name": "n", "to_status": "s",
                                       "to_category": "new", "to_status_id": " 3"})
    assert t.to_status_id is None
