from datetime import UTC, datetime

from jbench.errors import NeedsInput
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


class ScriptedUi:
    """Answers prompts from a script; records every prompt shown."""

    def __init__(self, interactive=True, texts=(), choices=(), confirms=(), fields=()):
        self.interactive = interactive
        self.texts, self.choices, self.confirms = list(texts), list(choices), list(confirms)
        self.fields = list(fields)
        self.prompts: list[str] = []
        self.secret_prompts: list[str] = []

    def _check(self, prompt):
        self.prompts.append(prompt)
        if not self.interactive:
            raise NeedsInput(prompt)

    async def choose(self, title, options):
        self._check(title + " " + " ".join(options))
        return self.choices.pop(0)

    async def ask_text(self, prompt, secret=False):
        self._check(prompt)
        if secret:
            self.secret_prompts.append(prompt)
        return self.texts.pop(0)

    async def confirm(self, prompt):
        self._check(prompt)
        return self.confirms.pop(0)

    async def ask_fields(self, title, specs, values):
        self._check(title)
        return self.fields.pop(0)
