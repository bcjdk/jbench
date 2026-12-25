from typing import Literal

from pydantic import BaseModel, Field

from .actionlog import OpRecord
from .errors import ExitCode
from .models import Identity, Issue, Project
from .services.fields import FieldSpec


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
    warnings: list[str] = Field(default=[], exclude=True)  # stderr / console, never --json stdout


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


class WriteResult(BaseModel):
    op: str
    state: str
    key: str | None
    url: str | None
    project: str
    project_name: str = Field("", exclude=True)  # human output only, never JSON
    assignee: Literal["me", "default", "none"]
    assigned_to_me: bool | None = None
    notes: list[str] = []
    warnings: list[str] = []


class TransitionResult(BaseModel):
    op: str
    state: Literal["confirmed", "acked", "acked-inaccessible", "observed"]
    key: str
    url: str | None
    project: str
    from_status: str
    to_status: str
    status: str | None
    notes: list[str] = []
    warnings: list[str] = []


class PendingList(BaseModel):
    ops: list[OpRecord]


class Candidates(BaseModel):
    op: str
    issues: list[Issue]


class ContextInfo(BaseModel):
    key: str | None
    project_name: str | None = None
    export_line: str | None = None
    warnings: list[str] = Field(default=[], exclude=True)  # stderr / console, never --json stdout


class ProjectPrefsResult(BaseModel):
    pins: list[str]
    aliases: dict[str, str]
    confirmation: str | None = Field(default=None, exclude=True)  # first stdout line, never --json
    notes: list[str] = Field(default=[], exclude=True)  # stderr / console, never --json stdout
    warnings: list[str] = Field(default=[], exclude=True)


class FieldList(BaseModel):
    project: str
    type: str
    type_id: str = Field(exclude=True)
    parent: str | None = None
    fields: list[FieldSpec]
    warnings: list[str] = Field(default=[], exclude=True)  # stderr / console, never --json stdout


Result = (IssueDetail | IssueList | ProjectList | Opened | DoctorReport | LogLines
          | InitDone | HelpText | Message | WriteResult | TransitionResult | PendingList | Candidates
          | ContextInfo | ProjectPrefsResult | FieldList)
