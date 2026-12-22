import re
import unicodedata
from typing import ClassVar, Literal

from pydantic import BaseModel, field_validator, model_validator

from .actionlog import OP_RE
from .errors import ExitCode, JbenchError
from .links import ISSUE_RE, sanitize

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class CommandRequest(BaseModel):
    needs: ClassVar[Literal["none", "config", "adapter", "write"]] = "none"
    scope: ClassVar[Literal["any", "standalone", "workspace"]] = "any"


def _issue_key(v: str) -> str:  # before any token lookup (Executor.run needs the adapter)
    key = v.strip().upper()
    if not (v.strip().isascii() and ISSUE_RE.fullmatch(key)):  # "ı".upper() == "I"
        raise JbenchError(ExitCode.USAGE, "usage", f"invalid issue key: {v!r}")
    return key


class ShowRequest(CommandRequest):
    needs = "adapter"
    key: str

    _v_key = field_validator("key")(_issue_key)


def _target(v: str | None) -> str | None:
    if v is None:
        return None
    s = v.strip()
    if not 1 <= len(s) <= 255 or _CONTROL.search(s):
        raise JbenchError(ExitCode.USAGE, "invalid_target",
                          "the target status must be 1–255 characters on one line, "
                          "without control characters")
    return s


class StatusRequest(CommandRequest):
    needs = "write"
    key: str
    target: str | None = None
    done: bool = False

    _v_key = field_validator("key")(_issue_key)
    _v_target = field_validator("target")(_target)

    @model_validator(mode="after")
    def _exclusive(self) -> "StatusRequest":
        if self.done and self.target is not None:
            raise JbenchError(ExitCode.USAGE, "usage", "give a target status or --done, not both")
        return self


def _summary(v: str) -> str:
    s = v.strip()
    if not 1 <= len(s) <= 255 or _CONTROL.search(s):
        raise JbenchError(ExitCode.USAGE, "invalid_summary",
                          "the summary must be 1–255 characters on one line, without control characters")
    return s


def _op(v: str | None) -> str | None:
    if v is None:
        return None
    op = v.strip().upper()
    if not OP_RE.fullmatch(op):
        raise JbenchError(ExitCode.USAGE, "usage", f"invalid operation id: {sanitize(v)!r}")
    return op


def _has_control(s: str) -> bool:  # same notion as links.sanitize (category Cc), minus \n \r \t
    return any(unicodedata.category(c) == "Cc" and c not in "\n\r\t" for c in s)


def _field_args(v: list[str]) -> list[str]:
    for a in v:
        name, eq, value = a.partition("=")
        if not eq or not name.strip() or len(value) > 32768 or _has_control(a):
            raise JbenchError(ExitCode.USAGE, "invalid_field_arg",
                              f"--field takes NAME=VALUE (value up to 32768 characters, no control "
                              f"characters): {sanitize(a[:60])!r}")
    return v


class _CreateRequest(CommandRequest):
    needs = "write"
    summary: str
    type: str | None = None
    assignee: Literal["me", "default", "none"] = "me"
    new_despite_unknown: str | None = None
    fields: list[str] = []

    _v_fields = field_validator("fields")(_field_args)
    _v_summary = field_validator("summary")(_summary)
    _v_op = field_validator("new_despite_unknown")(_op)


class AddRequest(_CreateRequest):
    project: str | None = None
    project_is_key: bool = False  # set only by callers holding a Jira key (board lane, create again)

    @field_validator("project")
    @classmethod
    def _project(cls, v: str | None) -> str | None:
        from .services.destination import normalise_project
        return v if v is None else normalise_project(v)


def _parent_key(v: str | None) -> str | None:
    if v is None:
        return None
    key = v.strip().upper()
    if not (v.strip().isascii() and ISSUE_RE.fullmatch(key)):
        raise JbenchError(ExitCode.USAGE, "usage", f"invalid issue key: {sanitize(v)!r}")
    return key


class SubRequest(_CreateRequest):
    parent: str

    _v_parent = field_validator("parent")(_parent_key)


class FieldsRequest(CommandRequest):
    needs = "adapter"
    project: str | None = None
    parent: str | None = None
    type: str | None = None
    project_is_key: bool = False  # set only by callers holding a Jira key (board card)

    @field_validator("project")
    @classmethod
    def _project(cls, v: str | None) -> str | None:
        from .services.destination import normalise_project
        return v if v is None else normalise_project(v)

    _v_parent = field_validator("parent")(_parent_key)

    @model_validator(mode="after")
    def _exclusive(self) -> "FieldsRequest":
        if self.project is not None and self.parent is not None:
            raise JbenchError(ExitCode.USAGE, "usage", "give -p or --parent, not both")
        return self


class ListRequest(CommandRequest):
    needs = "adapter"
    created: bool = False
    projects: list[str] = []

    @field_validator("projects")
    @classmethod
    def _projects(cls, v: list[str]) -> list[str]:
        from .services.destination import normalise_project
        return [normalise_project(p) for p in v]


class SearchRequest(CommandRequest):
    needs = "adapter"
    text: str


class ProjectsRequest(CommandRequest):
    needs = "adapter"
    all: bool = False


class OpenRequest(CommandRequest):
    needs = "adapter"
    ref: str

    @field_validator("ref")
    @classmethod
    def _ref(cls, v: str) -> str:
        from .services.destination import normalise_project
        ref = v.strip().upper()
        is_issue = v.strip().isascii() and ISSUE_RE.fullmatch(ref)  # "ı".upper() == "I"
        return ref if is_issue else normalise_project(v)  # issue key, else project


class LogRequest(CommandRequest):
    needs = "config"
    limit: int = 50


class LogPendingRequest(CommandRequest):
    needs = "config"


class ReconcileRequest(CommandRequest):
    needs = "write"
    op: str

    _v_op = field_validator("op")(_op)


class LogClearRequest(CommandRequest):
    needs = "config"
    force: bool = False


class CacheClearRequest(CommandRequest):
    needs = "config"


class HistoryClearRequest(CommandRequest):
    needs = "config"


class DoctorRequest(CommandRequest):
    needs = "none"


class InitRequest(CommandRequest):
    needs = "none"
    scope = "standalone"
    site: str | None = None
    email: str | None = None
    token_env: str | None = None
    scoped: bool | None = None
    yes: bool = False
    import_jira_cli: bool = False


class LogoutRequest(CommandRequest):
    needs = "none"
    scope = "standalone"
    purge: bool = False
    force: bool = False
    yes: bool = False


class VersionRequest(CommandRequest):
    needs = "none"


class ContextRequest(CommandRequest):
    needs = "config"  # the adapter is taken lazily, only to validate a key
    key: str | None = None
    clear: bool = False

    @field_validator("key")
    @classmethod
    def _key(cls, v: str | None) -> str | None:
        from .services.destination import normalise_project
        return v if v is None else normalise_project(v)

    @model_validator(mode="after")
    def _exclusive(self) -> "ContextRequest":
        if self.key and self.clear:
            raise JbenchError(ExitCode.USAGE, "usage", "give a project key or --clear, not both")
        return self


class PinRequest(CommandRequest):
    needs = "config"  # the adapter is taken lazily, only when pinning
    project: str | None = None  # None -> list

    @field_validator("project")
    @classmethod
    def _project(cls, v: str | None) -> str | None:
        from .services.destination import normalise_project
        return v if v is None else normalise_project(v)


class UnpinRequest(CommandRequest):
    needs = "config"  # local first: a stored pin is removed without any Jira call
    project: str

    @field_validator("project")
    @classmethod
    def _project(cls, v: str) -> str:
        from .services.destination import normalise_project
        return normalise_project(v)


class AliasRequest(CommandRequest):
    needs = "config"  # local first: removal/list need no Jira call
    name: str | None = None
    project: str | None = None
    remove: bool = False

    @field_validator("project")
    @classmethod
    def _project(cls, v: str | None) -> str | None:
        from .services.destination import normalise_project
        return v if v is None else normalise_project(v)

    @model_validator(mode="after")
    def _shape(self) -> "AliasRequest":
        if self.remove:
            if self.name is None or self.project is not None:
                raise JbenchError(ExitCode.USAGE, "usage",
                                  "give --remove with an alias name, and no project")
        elif (self.name is None) != (self.project is None):
            raise JbenchError(ExitCode.USAGE, "usage",
                              "give an alias name and a project, or --remove NAME, or nothing to list")
        return self


class RefreshRequest(CommandRequest):
    scope = "workspace"


class ModeRequest(CommandRequest):
    scope = "workspace"
    mode: Literal["split", "board", "console"]


class QuitRequest(CommandRequest):
    scope = "workspace"
