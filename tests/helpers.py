from datetime import datetime, timezone

from jbench.models import Issue, Project

ME = "557058:00000000-0000-0000-0000-0000000000aa"
OTHER = "557058:00000000-0000-0000-0000-0000000000bb"
DEMO = Project(id="10", key="DEMO", name="Demo")


def mk(n, summary="s", assignee=None, creator=None, project=DEMO):
    return Issue(id=str(n), key=f"{project.key}-{n}", summary=summary, status="To Do",
                 status_category="new", issue_type="Task", hierarchy_level=None,
                 project=project, assignee_account_id=assignee, creator_account_id=creator,
                 updated=datetime(2026, 1, 1, tzinfo=timezone.utc))
