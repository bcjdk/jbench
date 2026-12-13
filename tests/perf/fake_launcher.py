"""Run `jbench` against a synthetic FakeJira (200 issues, 30 projects); no network.

Usage: uv run python tests/perf/fake_launcher.py list [--links always]
"""
import sys
from datetime import UTC, datetime

from jbench.cli.main import main
from jbench.config import Config
from jbench.context import AppContext
from jbench.jira.fake import FakeJira
from jbench.models import Issue, Project

ACCOUNT = "557058:00000000-0000-0000-0000-0000000000aa"
CLOUD = "00000000-0000-0000-0000-000000000001"


def dataset(n_issues=200, n_projects=30) -> FakeJira:
    projects = [Project(id=str(i), key=f"P{i:02d}", name=f"Project {i}") for i in range(n_projects)]
    issues = [Issue(id=str(n), key=f"{projects[n % n_projects].key}-{n}", summary=f"Synthetic task {n}",
                    status="To Do", status_category="new", issue_type="Task",
                    hierarchy_level=None, project=projects[n % n_projects],
                    assignee_account_id=ACCOUNT, creator_account_id=ACCOUNT,
                    updated=datetime(2026, 1, 1, tzinfo=UTC)) for n in range(n_issues)]
    return FakeJira(issues, projects, account_id=ACCOUNT, page_size=100)


def ctx() -> AppContext:
    cfg = Config(site_host="example.atlassian.net", api_base="https://example.atlassian.net",
                 token_type="classic", email="user@example.com", cloud_id=CLOUD,
                 account_id=ACCOUNT, display_name="Example User")
    return AppContext.for_tests(dataset(), config=cfg)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], ctx))
