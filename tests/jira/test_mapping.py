import json
from datetime import datetime, timezone
from pathlib import Path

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
    assert i.updated == datetime(2026, 12, 13, 17, 2, 11, 123000, tzinfo=timezone.utc)
    assert [(s.key, s.summary) for s in i.subtasks] == [("DEMO-2", "Verify return path")]
    assert [(x.key, x.relation) for x in i.links] == [("DEMO-3", "blocks"), ("DEMO-4", "relates to")]


def test_issue_from_sparse_payload():
    i = issue_from_json(load("issue_sparse.json"))
    assert i.status_category == "unknown"
    assert i.hierarchy_level is None
    assert i.parent is None and i.assignee_account_id is None and i.creator_account_id is None
    assert i.subtasks == [] and i.links == []
    assert i.updated == datetime(2026, 12, 13, 17, 2, 11, tzinfo=timezone.utc)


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
