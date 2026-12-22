import os
import re
import tempfile
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Literal

import platformdirs
import tomli_w
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from .errors import ExitCode, JbenchError
from .filelock import exclusive
from .links import ISSUE_RE, PROJECT_RE, SITE_RE
from .models import Identity

# ASCII-only validation (fullmatch); ids become path components, so keep them strict.
CLOUD_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.ASCII)
ACCOUNT_RE = re.compile(r"[A-Za-z0-9:_-]{1,128}", re.ASCII)
TOKEN_ENV_RE = re.compile(r"[A-Z_][A-Z0-9_]*", re.ASCII)



def _check(rx: re.Pattern[str], v: str, what: str) -> str:
    if not rx.fullmatch(v):
        raise ValueError(f"invalid {what}")
    return v


class CacheSettings(BaseModel):
    enabled: bool = True


class HistorySettings(BaseModel):
    enabled: bool = True
    max_entries: int = Field(default=1000, ge=0, le=100000)


class UiSettings(BaseModel):
    mode: Literal["split", "board", "console"] = "split"
    console_height: int = 9
    compact: bool = False


class CaptureSettings(BaseModel):
    inbox: str | None = None  # project key that receives captures when nothing else names one
    issue_types: dict[str, str] = {}  # "DEMO" / "DEMO:subtask" -> remembered issuetype id

    @field_validator("inbox")
    @classmethod
    def _inbox(cls, v: str | None) -> str | None:
        return v if v is None else _check(PROJECT_RE, v, "inbox project key")


ALIAS_RE = re.compile(r"[a-z0-9_-]{1,32}")


def alias_name_problem(name: str) -> str | None:
    """None if `name` is a usable alias name, else the reason (names are folded to lower case)."""
    low = name.lower()
    if not ALIAS_RE.fullmatch(low):
        return "an alias is 1-32 characters: letters, digits, '_' or '-'"
    if ISSUE_RE.fullmatch(low.upper()):
        return "that looks like an issue key"
    return None


class ProjectPrefs(BaseModel):
    pins: list[str] = []  # project keys, in the order they are shown
    aliases: dict[str, str] = {}  # lower-case alias name -> project key

    @field_validator("pins")
    @classmethod
    def _pins(cls, v: list[str]) -> list[str]:
        for k in v:
            _check(PROJECT_RE, k, "pinned project key")
        if len(set(v)) != len(v):
            raise ValueError("duplicate pinned project")
        return v

    @field_validator("aliases")
    @classmethod
    def _aliases(cls, v: dict[str, str]) -> dict[str, str]:
        for name, key in v.items():
            if name != name.lower() or (problem := alias_name_problem(name)):
                raise ValueError(f"invalid alias name {name!r}"
                                 + (f": {problem}" if name == name.lower() else ": must be lower case"))
            _check(PROJECT_RE, key, "alias target project key")
        return v


class Config(BaseModel):
    site_host: str
    api_base: str
    token_type: Literal["classic", "scoped"]
    email: str
    cloud_id: str
    account_id: str
    display_name: str
    token_env: str = "JBENCH_API_TOKEN"
    links: Literal["auto", "always", "never"] = "auto"
    capabilities: dict[str, bool] = {}
    cache: CacheSettings = CacheSettings()
    history: HistorySettings = HistorySettings()
    ui: UiSettings = UiSettings()
    capture: CaptureSettings = CaptureSettings()
    projects: ProjectPrefs = ProjectPrefs()
    theme: dict[str, str] = {}
    refresh_seconds: int = Field(default=60, ge=15, le=3600)
    echo_commands: bool = True

    @field_validator("site_host")
    @classmethod
    def _site(cls, v: str) -> str:
        return _check(SITE_RE, v, "site host")

    @field_validator("cloud_id")
    @classmethod
    def _cloud(cls, v: str) -> str:
        return _check(CLOUD_RE, v, "cloud id")

    @field_validator("account_id")
    @classmethod
    def _account(cls, v: str) -> str:
        return _check(ACCOUNT_RE, v, "account id")

    @field_validator("token_env")
    @classmethod
    def _token_env(cls, v: str) -> str:
        return _check(TOKEN_ENV_RE, v, "token_env")

    @model_validator(mode="after")
    def _api_base(self):
        from .trust import api_base  # deferred: trust imports this module's regexes

        if self.api_base != api_base(self.site_host, self.token_type, self.cloud_id):
            raise ValueError("api_base does not match site_host/token_type/cloud_id")
        return self

    @property
    def identity(self) -> Identity:
        return Identity(site_host=self.site_host, cloud_id=self.cloud_id,
                        account_id=self.account_id, display_name=self.display_name)


def config_path() -> Path:
    return Path(platformdirs.user_config_dir("jbench")) / "config.toml"


def load_config() -> Config | None:
    path = config_path()
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    try:
        return Config.model_validate(tomllib.loads(raw.decode()))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        reason = str(e)
    except ValidationError as e:
        reason = "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors())
    raise JbenchError(ExitCode.USAGE, "config_invalid",
                      f"{path} is invalid: {reason}; run `jbench init`")


def save_config(cfg: Config) -> None:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)  # the lock file lives here
    with exclusive(path):
        _write(cfg)


def _write(cfg: Config) -> None:
    """Atomic replace of the config file. Never takes the lock: callers hold it (not re-entrant)."""
    path = config_path()
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".config-", suffix=".tmp")  # 0600
    try:
        with os.fdopen(fd, "wb") as f:
            tomli_w.dump(cfg.model_dump(exclude_none=True), f)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def update_config(running: Config, change: Callable[[Config], Config]) -> Config | None:
    """Apply `change` to the config file as it is on disk now (it may have been edited since
    `running` was loaded) and save it. Skipped (None) when the file is missing, invalid or
    names another account than `running`. A `change` that returns its argument writes nothing. The whole load -> change -> write holds the
    exclusive config lock, so concurrent processes cannot overwrite each other's change."""
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with exclusive(path):
        try:
            current = load_config()
        except JbenchError:
            return None
        if current is None or (current.cloud_id, current.account_id) != (running.cloud_id, running.account_id):
            return None
        new = change(current)
        if new is not current:  # unchanged: nothing to write
            _write(new)
        return new


def identity_dir(kind: Literal["cache", "data"], identity: Identity) -> Path:
    try:
        _check(CLOUD_RE, identity.cloud_id, "cloud id")
        _check(ACCOUNT_RE, identity.account_id, "account id")
    except ValueError as e:
        raise JbenchError(ExitCode.USAGE, "config_invalid", f"{e}; run `jbench init`")
    base = getattr(platformdirs, f"user_{kind}_dir")("jbench")
    d = Path(base) / f"{identity.cloud_id}-{identity.account_id.replace(':', '_')}"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name == "posix":
        d.chmod(0o700)  # mkdir mode is masked by umask and skipped for existing dirs
    return d
