"""Pin/unpin projects and project aliases (§4.3/§4.4), stored in config.toml under its lock."""
import asyncio
from collections.abc import Callable, Sequence

from ..config import Config, alias_name_problem, update_config
from ..context import AppContext
from ..errors import ExitCode, JbenchError
from ..links import PROJECT_RE, sanitize
from ..models import Project
from ..requests import AliasRequest, PinRequest, UnpinRequest
from ..results import ProjectPrefsResult
from .destination import resolve_project

CONFIG_CHANGED = "the configuration changed on disk; nothing saved — run the command again"


class PrefsService:
    def __init__(self, ctx: AppContext):
        self.ctx = ctx

    async def _save(self, change: Callable[[Config], Config]) -> Config:
        new = await asyncio.to_thread(update_config, self.ctx.require_config(), change)
        if new is None:
            raise JbenchError(ExitCode.USAGE, "config_changed", CONFIG_CHANGED)
        self.ctx.set_config(new)  # the running session sees it without a reset
        return new

    @staticmethod
    def _result(cfg: Config, notes: Sequence[str] = (),
                warnings: Sequence[str] = ()) -> ProjectPrefsResult:
        return ProjectPrefsResult(pins=list(cfg.projects.pins),
                                  aliases=dict(cfg.projects.aliases),
                                  notes=list(notes), warnings=list(warnings))

    @staticmethod
    def _key(project: Project, ref: str) -> str:
        if not PROJECT_RE.fullmatch(project.key):  # Jira may canonicalise: never store a bad key
            raise JbenchError(ExitCode.NOT_FOUND, "not_found",
                              f"project {sanitize(ref)} is not available")
        return project.key

    def _require_identity(self) -> None:
        if self.ctx.identity_blocked:
            raise JbenchError(ExitCode.AUTH, "identity_mismatch", self.ctx.identity_blocked)

    @staticmethod
    def _shadow(name: str) -> JbenchError:
        return JbenchError(ExitCode.USAGE, "usage",
                           f'"{sanitize(name)}" is a project key; aliases cannot shadow project keys')

    @staticmethod
    async def _resolve(adapter, ref: str, aliases: dict[str, str]):
        try:
            return await resolve_project(adapter, ref, aliases=aliases)
        except JbenchError as e:
            # unknown or inaccessible project -> exit 6 (design §4.7)
            if e.code == ExitCode.PERMISSION:
                raise JbenchError(ExitCode.NOT_FOUND, "not_found", e.message) from e
            raise

    async def pin(self, req: PinRequest) -> ProjectPrefsResult:
        cfg = self.ctx.require_config()
        if req.project is None:
            return self._result(cfg)
        self._require_identity()
        resolved = await self._resolve(await self.ctx.adapter(), req.project,
                                       cfg.projects.aliases)
        key = self._key(resolved.project, req.project)
        notes: list[str] = []

        def change(current: Config) -> Config:
            if key in current.projects.pins:
                notes.append(f"{key} is already pinned")
                return current
            return current.model_copy(update={"projects": current.projects.model_copy(
                update={"pins": [*current.projects.pins, key]})})
        new = await self._save(change)
        return self._result(new, notes, resolved.notes)

    async def unpin(self, req: UnpinRequest) -> ProjectPrefsResult:
        cfg = self.ctx.require_config()
        pins = cfg.projects.pins
        stored = next((p for p in pins if p.casefold() == req.project.casefold()), None)
        warnings: list[str] = []
        if stored is None:
            self._require_identity()
            try:
                resolved = await self._resolve(await self.ctx.adapter(), req.project,
                                               cfg.projects.aliases)
            except JbenchError as e:
                if e.code != ExitCode.NOT_FOUND:
                    raise
                return self._result(cfg, [f"{sanitize(req.project)} is not pinned"])
            warnings = list(resolved.notes)
            key = self._key(resolved.project, req.project)
            stored = next((p for p in pins if p.casefold() == key.casefold()), None)
            if stored is None:
                return self._result(cfg, [f"{key} is not pinned"], warnings)

        def change(current: Config) -> Config:
            rest = [p for p in current.projects.pins if p.casefold() != stored.casefold()]
            return current.model_copy(update={"projects": current.projects.model_copy(
                update={"pins": rest})})
        new = await self._save(change)
        return self._result(new, warnings=warnings)

    async def alias(self, req: AliasRequest) -> ProjectPrefsResult:
        cfg = self.ctx.require_config()
        prefs = cfg.projects
        if req.remove:
            name = (req.name or "").lower()
            if not any(n.lower() == name for n in prefs.aliases):
                return self._result(cfg, [f'no alias "{sanitize(name)}"'])

            def remove(current: Config) -> Config:
                aliases = {n: k for n, k in current.projects.aliases.items()
                           if n.lower() != name}
                return current.model_copy(update={"projects": current.projects.model_copy(
                    update={"aliases": aliases})})
            new = await self._save(remove)
            return self._result(new)

        if req.name is None:
            return self._result(cfg)
        if problem := alias_name_problem(req.name):
            raise JbenchError(ExitCode.USAGE, "usage",
                              f"invalid alias name {sanitize(req.name)!r}: {problem}")
        name = req.name.lower()
        self._require_identity()
        adapter = await self.ctx.adapter()
        try:
            await adapter.get_project(name.upper())
        except JbenchError as e:
            if e.code == ExitCode.NOT_FOUND:
                pass
            elif e.code == ExitCode.PERMISSION:  # exists but not visible: keys still win
                raise self._shadow(name) from e
            else:
                raise
        else:
            raise self._shadow(name)
        if req.project is None:
            raise JbenchError(ExitCode.USAGE, "usage", "give an alias name and a project")
        resolved = await self._resolve(adapter, req.project, prefs.aliases)
        key = self._key(resolved.project, req.project)
        notes: list[str] = []

        def change(current: Config) -> Config:
            old = current.projects.aliases.get(name)
            if old is not None and old != key:
                notes.append(f"{name} now points to {key} (was {old})")
            aliases = {**current.projects.aliases, name: key}
            return current.model_copy(update={"projects": current.projects.model_copy(
                update={"aliases": aliases})})
        new = await self._save(change)
        return self._result(new, notes, resolved.notes)
