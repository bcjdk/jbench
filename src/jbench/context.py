import asyncio
import contextlib
import os
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Literal

from .errors import ExitCode, JbenchError
from .jira.adapter import JiraAdapter
from .links import PROJECT_RE
from .models import FieldMeta, IssueTypeMeta

if TYPE_CHECKING:
    from .actionlog import ActionLog
    from .config import Config
    from .store import BoardStore

IDENTITY_CHANGED = "identity changed — restart jbench"


def _not_configured() -> JbenchError:
    return JbenchError(ExitCode.USAGE, "not_configured",
                       "jbench is not configured — run `jbench init`")


def _load_config() -> "Config | None":
    from .config import load_config
    return load_config()


def _env_context(env: Mapping[str, str]) -> tuple[str | None, str | None]:
    raw = env.get("JBENCH_CONTEXT", "")
    key = raw.strip().upper()
    if not key:
        return None, None
    if PROJECT_RE.fullmatch(key):
        return key, None
    return None, f"JBENCH_CONTEXT={raw!r} is not a project key"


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
        self._verify_lock = asyncio.Lock()
        self.write_lock = asyncio.Lock()  # held by a write from `sent` to its outcome (D5)
        self.identity_blocked: str | None = None  # set on identity mismatch; sticky
        self.identity_verified = False  # the token's account matched the config (GET /myself)
        self.generation = 0  # bumped by every reset(): a write refuses to send across one (D7)
        self.store: BoardStore | None = None  # the TUI's board store; None in the CLI
        self.sent_ops: list[str] = []  # creates whose `sent` line landed (CLI interrupt reporting)
        # session metadata caches for capture (cleared by reset())
        self.type_cache: dict[str, list[IssueTypeMeta]] = {}
        self.field_cache: dict[tuple[str, str], list[FieldMeta]] = {}
        # field values the user entered per (project, issuetype id), pre-filled on the next ask
        self.field_values: dict[tuple[str, str], dict[str, str | list[str]]] = {}
        self.working_context, self.context_error = _env_context(env)
        # where the working context came from (the destination label names it)
        self.context_source: Literal["env", "command"] | None = (
            "env" if self.working_context else None)

    def _block(self, message: str) -> None:
        self.identity_blocked = message
        if self.store is not None:
            self.store.clear("blocked", message)

    async def reset(self) -> None:
        """Close the adapter and forget config and action log (after `init` changed them).

        Runs under write_lock, so a client is never closed under an in-flight write. If the
        reloaded config names another account, the context is blocked until restart (D7)."""
        async with self.write_lock:
            old = self._config if self._loaded else None
            self._loaded = self._pruned = self.identity_verified = False
            self._config = self._actionlog = None
            self.generation += 1
            self.type_cache.clear()
            self.field_cache.clear()
            with contextlib.suppress(Exception):  # a failed close must not keep stale state
                await self.aclose()
            if old is None:
                return
            try:
                new = await asyncio.to_thread(self.config_or_none)
            except Exception:  # noqa: BLE001 - an invalid config surfaces on next use
                return
            if new is not None and (new.cloud_id, new.account_id) != (old.cloud_id,
                                                                      old.account_id):
                self._block(IDENTITY_CHANGED)

    async def ensure_verified(self) -> None:
        """Check once per context (shared by the Syncer and writes) that the token's account
        is the configured one; on mismatch block the context and raise identity_mismatch."""
        if self.identity_verified:
            return
        async with self._verify_lock:
            if self.identity_verified:
                return
            if self.identity_blocked:
                raise JbenchError(ExitCode.AUTH, "identity_mismatch", self.identity_blocked)
            from .services import verify_identity
            gen = self.generation
            cfg = self.require_config()
            adapter = await self.adapter()
            log = await asyncio.to_thread(self._log_or_none)
            try:
                await verify_identity(adapter, cfg, log)
            except JbenchError as e:
                if e.category == "identity_mismatch" and gen == self.generation:
                    self._block(e.message)
                raise
            self.identity_verified = gen == self.generation  # a reset meanwhile: check again

    def _log_or_none(self) -> "ActionLog | None":
        try:
            return self.actionlog()
        except Exception:  # noqa: BLE001 - verify_identity tolerates a missing log
            return None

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

    def existing_actionlog(self) -> "ActionLog | None":
        """The action log only if its file exists: a read-only command never creates one."""
        if self._actionlog is not None:
            return self._actionlog if self._actionlog.path.exists() else None
        cfg = self.config_or_none()
        if cfg is None:
            return None
        from .actionlog import ActionLog
        from .config import identity_dir
        path = identity_dir("data", cfg.identity) / "actions.log"
        return ActionLog(path) if path.exists() else None

    @classmethod
    def for_tests(cls, adapter: JiraAdapter, config=None, actionlog=None) -> "AppContext":
        ctx = cls(config_loader=lambda: config)
        ctx._adapter = adapter
        ctx._actionlog = actionlog
        return ctx
