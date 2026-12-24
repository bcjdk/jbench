import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, field_validator

_STATUS_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


def valid_status_id(v: Any) -> str | None:
    """A status id is trusted only if it is a conservative token (Jira's are numeric strings): 1-64
    of letters, digits, `_`, `-`. A JSON integer is accepted as its decimal text. Anything else is
    unknown (None) — validated, never repaired, so a damaged id can't match another."""
    if isinstance(v, int) and not isinstance(v, bool):
        v = str(v)
    return v if isinstance(v, str) and _STATUS_ID.fullmatch(v) else None


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)


class Project(_Frozen):
    id: str
    key: str
    name: str


class IssueRef(_Frozen):
    key: str
    summary: str = ""
    relation: str = ""


class Issue(_Frozen):
    id: str
    key: str
    summary: str
    status: str
    status_category: Literal["new", "indeterminate", "done", "unknown"]
    status_id: str | None = None  # Jira's status id: what "the same status" means for transitions

    @field_validator("status_id", mode="before")
    @classmethod
    def _trusted_status_id(cls, v: Any) -> str | None:
        return valid_status_id(v)
    issue_type: str
    hierarchy_level: int | None
    project: Project
    parent: IssueRef | None = None
    assignee_account_id: str | None = None
    assignee_name: str | None = None
    creator_account_id: str | None = None
    updated: datetime
    subtasks: list[IssueRef] = []
    links: list[IssueRef] = []
    priority: str | None = None
    created: datetime | None = None


class Identity(_Frozen):
    site_host: str
    cloud_id: str
    account_id: str
    display_name: str


class SearchPage(_Frozen):
    issues: list[Issue]
    next_page_token: str | None
    is_last: bool


class AllowedValue(_Frozen):
    id: str
    name: str


class IssueTypeMeta(_Frozen):
    id: str
    name: str
    subtask: bool
    hierarchy_level: int | None


class FieldMeta(_Frozen):
    field_id: str
    name: str
    required: bool
    has_default: bool
    schema_type: str
    items: str | None = None
    system: str | None = None
    custom: str | None = None
    allowed_values: list[AllowedValue] = []


class TransitionMeta(_Frozen):
    id: str
    name: str
    to_status: str
    to_category: Literal["new", "indeterminate", "done", "unknown"]
    to_status_id: str | None = None

    @field_validator("to_status_id", mode="before")
    @classmethod
    def _trusted_to_status_id(cls, v: Any) -> str | None:
        return valid_status_id(v)
    fields: list[FieldMeta] = []
