import asyncio
import os
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

from .errors import ExitCode, JbenchError
from .jira.adapter import JiraAdapter

if TYPE_CHECKING:
    from .actionlog import ActionLog
    from .config import Config


def _not_configured() -> JbenchError:
    return JbenchError(ExitCode.USAGE, "not_configured",
                       "jbench is not configured — run `jbench init`")


def _load_config() -> "Config | None":
    from .config import load_config
    return load_config()


def _get_token(config: "Config") -> str:
    from .secrets import get_token
    return get_token(config)


def _rest_adapter(config: "Config", token: str) -> JiraAdapter:
    from .jira.rest import RestJira
    # on_auth_failure: no-op until Task 12 wires the action log
    return RestJira(config.api_base, config.email, token, on_auth_failure=lambda status: None)


class AppContext:
    def __init__(self, config_loader: Callable[[], "Config | None"] = _load_config,
                 token_getter: Callable[["Config"], str] = _get_token,
                 adapter_factory: Callable[["Config", str], JiraAdapter] = _rest_adapter,
                 env: Mapping[str, str] = os.environ,
                 actionlog_factory: "Callable[[], ActionLog] | None" = None):
        self._config_loader = config_loader
        self._token_getter = token_getter
        self._adapter_factory = adapter_factory
        self._actionlog_factory = actionlog_factory
        self.env = env
        self._config: "Config | None" = None
        self._loaded = False
        self._adapter: JiraAdapter | None = None
        self._actionlog: "ActionLog | None" = None

    def config_or_none(self) -> "Config | None":
        if not self._loaded:
            self._config = self._config_loader()
            self._loaded = True
        return self._config

    def require_config(self) -> "Config":
        cfg = self.config_or_none()
        if cfg is None:
            raise _not_configured()
        return cfg

    async def adapter(self) -> JiraAdapter:
        if self._adapter is None:
            cfg = self.require_config()
            token = await asyncio.to_thread(self._token_getter, cfg)
            self._adapter = self._adapter_factory(cfg, token)
        return self._adapter

    def actionlog(self) -> "ActionLog":
        if self._actionlog is None:
            if self._actionlog_factory is None:
                raise _not_configured()
            self._actionlog = self._actionlog_factory()
        return self._actionlog

    @classmethod
    def for_tests(cls, adapter: JiraAdapter, config=None, actionlog=None) -> "AppContext":
        ctx = cls(config_loader=lambda: config)
        ctx._adapter = adapter
        ctx._actionlog = actionlog
        return ctx
