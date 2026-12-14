import asyncio
import contextlib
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


class AppContext:
    def __init__(self, config_loader: Callable[[], "Config | None"] = _load_config,
                 token_getter: Callable[["Config"], str] | None = None,
                 adapter_factory: "Callable[[Config, str], JiraAdapter] | None" = None,
                 env: Mapping[str, str] = os.environ,
                 actionlog_factory: "Callable[[], ActionLog] | None" = None):
        self._config_loader = config_loader
        self._token_getter = token_getter or self._env_token
        self._adapter_factory = adapter_factory or self._default_adapter
        self._pruned = False
        self._actionlog_factory = actionlog_factory
        self.env = env
        self._config: Config | None = None
        self._loaded = False
        self._adapter: JiraAdapter | None = None
        self._actionlog: ActionLog | None = None
        self._adapter_lock = asyncio.Lock()
        self.identity_blocked: str | None = None  # set by the TUI Syncer on identity mismatch

    async def reset(self) -> None:
        """Close the adapter and forget config and action log (after `init` changed them)."""
        self._loaded = self._pruned = False
        self._config = self._actionlog = None
        with contextlib.suppress(Exception):  # a failed close must not keep stale state
            await self.aclose()

    async def aclose(self) -> None:
        """Close the adapter's connections; a later adapter() call builds a fresh one."""
        adapter, self._adapter = self._adapter, None
        if adapter is not None:
            await adapter.aclose()

    def set_config(self, cfg: "Config") -> None:
        """Replace the cached config (after a capability change was learned)."""
        self._config, self._loaded = cfg, True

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
            async with self._adapter_lock:  # concurrent callers: one keychain read, one client
                if self._adapter is None:
                    cfg = self.require_config()
                    token = await asyncio.to_thread(self._token_getter, cfg)
                    self._adapter = self._adapter_factory(cfg, token)
        return self._adapter

    def _env_token(self, config: "Config") -> str:
        from .secrets import get_token
        return get_token(config, self.env)

    def _default_adapter(self, config: "Config", token: str) -> JiraAdapter:
        from .actionlog import new_op_id
        from .jira.rest import RestJira

        def on_auth_failure(status: int) -> None:
            with contextlib.suppress(Exception):  # never mask the original 401
                self.actionlog().append(new_op_id(), "auth", "failed", status=status)

        return RestJira(config.api_base, config.email, token, on_auth_failure=on_auth_failure)

    def _default_actionlog(self) -> "ActionLog":
        from .actionlog import ActionLog
        from .config import identity_dir
        cfg = self.require_config()
        return ActionLog(identity_dir("data", cfg.identity) / "actions.log")

    def actionlog(self) -> "ActionLog":
        if self._actionlog is None:
            self._actionlog = (self._actionlog_factory or self._default_actionlog)()
        if not self._pruned:
            self._pruned = True
            self._actionlog.prune()
        return self._actionlog

    @classmethod
    def for_tests(cls, adapter: JiraAdapter, config=None, actionlog=None) -> "AppContext":
        ctx = cls(config_loader=lambda: config)
        ctx._adapter = adapter
        ctx._actionlog = actionlog
        return ctx
