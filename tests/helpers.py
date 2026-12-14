from datetime import UTC, datetime

from jbench.models import Issue, Project

ME = "557058:00000000-0000-0000-0000-0000000000aa"
OTHER = "557058:00000000-0000-0000-0000-0000000000bb"
DEMO = Project(id="10", key="DEMO", name="Demo")


def mk(n, summary="s", assignee=None, creator=None, project=DEMO):
    return Issue(id=str(n), key=f"{project.key}-{n}", summary=summary, status="To Do",
                 status_category="new", issue_type="Task", hierarchy_level=None,
                 project=project, assignee_account_id=assignee, creator_account_id=creator,
                 updated=datetime(2026, 1, 1, tzinfo=UTC))


def fake_browser(monkeypatch, launched: bool = True) -> list[str]:
    """Pretend a usable GUI browser controller exists and record the URLs it is asked to open."""
    import webbrowser
    urls: list[str] = []

    class Recorder(webbrowser.BaseBrowser):
        def open(self, url, new=0, autoraise=True):
            urls.append(url)
            return launched
    monkeypatch.setattr("jbench.opener.usable_browser", lambda *a, **k: Recorder("fake"))
    return urls
