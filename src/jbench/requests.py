from typing import ClassVar, Literal

from pydantic import BaseModel, field_validator

from .errors import ExitCode, JbenchError
from .links import ISSUE_RE, PROJECT_RE


class CommandRequest(BaseModel):
    needs: ClassVar[Literal["none", "config", "adapter", "write"]] = "none"
    scope: ClassVar[Literal["any", "standalone", "workspace"]] = "any"


class ShowRequest(CommandRequest):
    needs = "adapter"
    key: str

    @field_validator("key")
    @classmethod
    def _key(cls, v: str) -> str:  # before any token lookup (Executor.run needs the adapter)
        key = v.strip().upper()
        if not ISSUE_RE.fullmatch(key):
            raise JbenchError(ExitCode.USAGE, "usage", f"invalid issue key: {v!r}")
        return key


class ListRequest(CommandRequest):
    needs = "adapter"
    created: bool = False
    projects: list[str] = []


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
        ref = v.strip().upper()
        if not (ISSUE_RE.fullmatch(ref) or PROJECT_RE.fullmatch(ref)):
            raise JbenchError(ExitCode.USAGE, "usage", f"not an issue or project key: {v!r}")
        return ref


class LogRequest(CommandRequest):
    needs = "config"
    limit: int = 50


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


class RefreshRequest(CommandRequest):
    scope = "workspace"


class ModeRequest(CommandRequest):
    scope = "workspace"
    mode: Literal["split", "board", "console"]


class QuitRequest(CommandRequest):
    scope = "workspace"
