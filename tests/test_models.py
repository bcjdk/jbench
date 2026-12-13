from datetime import datetime, timezone

from jbench.models import Issue, Project


def test_issue_minimal():
    i = Issue(id="1", key="DEMO-1", summary="s", status="To Do", status_category="new",
              issue_type="Task", hierarchy_level=None,
              project=Project(id="10", key="DEMO", name="Demo"),
              updated=datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert i.parent is None and i.assignee_account_id is None
    assert i.subtasks == [] and i.links == []
