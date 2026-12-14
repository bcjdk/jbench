from pydantic import BaseModel

from .errors import ExitCode
from .models import Identity, Issue, Project


class IssueDetail(BaseModel):
    issue: Issue


class IssueList(BaseModel):
    issues: list[Issue]
    complete: bool
    truncated: bool = False
    title: str
    capabilities_changed: dict[str, bool] = {}
    warnings: list[str] = []


class ProjectList(BaseModel):
    projects: list[Project]
    capabilities_changed: dict[str, bool] = {}
    warnings: list[str] = []


class Opened(BaseModel):
    url: str
    launched: bool = True


class Check(BaseModel):
    name: str
    ok: bool
    detail: str
    code: ExitCode | None = None


class DoctorReport(BaseModel):
    checks: list[Check]

    @property
    def exit_code(self) -> ExitCode:
        for c in self.checks:
            if not c.ok:
                return c.code if c.code is not None else ExitCode.INTERNAL
        return ExitCode.OK


class LogLines(BaseModel):
    lines: list[str]


class InitDone(BaseModel):
    identity: Identity
    warnings: list[str] = []
    notes: list[str] = []


class HelpText(BaseModel):
    text: str


class Message(BaseModel):
    text: str


Result = (IssueDetail | IssueList | ProjectList | Opened | DoctorReport | LogLines
          | InitDone | HelpText | Message)
