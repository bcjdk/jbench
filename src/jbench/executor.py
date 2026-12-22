import asyncio
import shlex
from collections.abc import Awaitable, Callable

from . import __version__
from . import config as config_mod
from .context import AppContext
from .errors import ExitCode, JbenchError
from .links import PROJECT_RE, sanitize
from .requests import (
    AddRequest,
    AliasRequest,
    CacheClearRequest,
    CommandRequest,
    ContextRequest,
    DoctorRequest,
    FieldsRequest,
    HistoryClearRequest,
    InitRequest,
    ListRequest,
    LogClearRequest,
    LogoutRequest,
    LogPendingRequest,
    LogRequest,
    OpenRequest,
    PinRequest,
    ProjectsRequest,
    ReconcileRequest,
    SearchRequest,
    ShowRequest,
    StatusRequest,
    SubRequest,
    UnpinRequest,
    VersionRequest,
)
from .results import (
    ContextInfo,
    IssueList,
    LogLines,
    Message,
    PendingList,
    ProjectList,
    Result,
)
from .services.workload import WorkloadService
from .ui import Ui

Handler = Callable[[CommandRequest, AppContext, Ui], Awaitable[Result]]


class Executor:
    def __init__(self, ctx: AppContext):
        self.ctx = ctx
        self._handlers: dict[type[CommandRequest], Handler] = {}

    def register(self, request_type: type[CommandRequest], handler: Handler) -> None:
        self._handlers[request_type] = handler

    async def run(self, request: CommandRequest, ui: Ui) -> Result:
        if request.needs == "config":
            self.ctx.require_config()
        elif request.needs in ("adapter", "write"):
            if self.ctx.identity_blocked:  # the token belongs to another account
                raise JbenchError(ExitCode.AUTH, "identity_mismatch", self.ctx.identity_blocked)
            await self.ctx.adapter()  # raises not_configured unless injected/configured
            if request.needs == "write":
                await self.ctx.ensure_verified()  # one GET /myself per context (D5)
        handler = self._handlers.get(type(request))
        if handler is None:
            raise JbenchError(ExitCode.INTERNAL, "internal",
                              f"no handler for {type(request).__name__}")
        return await handler(request, self.ctx, ui)


async def _svc(ctx: AppContext) -> WorkloadService:
    cfg = ctx.config_or_none()
    return WorkloadService(await ctx.adapter(), cfg.capabilities if cfg else None,
                           cfg.projects.aliases if cfg else None)


async def remember_capabilities[R: (IssueList, ProjectList)](ctx: AppContext, result: R) -> R:
    """Best-effort: persist a learned site capability; a failed save is a warning, never a lost result."""
    cfg = ctx.config_or_none()
    if not result.capabilities_changed or cfg is None:
        return result
    changed = result.capabilities_changed

    def merge(c: config_mod.Config) -> config_mod.Config:
        return c.model_copy(update={"capabilities": {**c.capabilities, **changed}})
    ctx.set_config(merge(cfg))
    try:
        await asyncio.to_thread(config_mod.update_config, cfg, merge)
    except Exception:  # noqa: BLE001 - the capability is re-detected next run
        result.warnings.append("could not save the detected site capability to the config file")
    return result


async def _show(req: ShowRequest, ctx: AppContext, ui: Ui) -> Result:
    return await (await _svc(ctx)).show(req.key)


async def _list(req: ListRequest, ctx: AppContext, ui: Ui) -> Result:
    return await remember_capabilities(
        ctx, await (await _svc(ctx)).list_issues(req.created, req.projects))


async def _search(req: SearchRequest, ctx: AppContext, ui: Ui) -> Result:
    return await (await _svc(ctx)).search(req.text)


async def _projects(req: ProjectsRequest, ctx: AppContext, ui: Ui) -> Result:
    return await remember_capabilities(ctx, await (await _svc(ctx)).projects(req.all))


async def _open(req: OpenRequest, ctx: AppContext, ui: Ui) -> Result:
    return await (await _svc(ctx)).open(req.ref, ctx.require_config().site_host, ctx.env)


async def _version(req, ctx, ui) -> Result:
    return Message(text=f"jbench {__version__}")


async def _log(req: LogRequest, ctx: AppContext, ui: Ui) -> Result:
    log = await asyncio.to_thread(ctx.actionlog)
    return LogLines(lines=await asyncio.to_thread(log.lines, req.limit))


async def _log_pending(req: LogPendingRequest, ctx: AppContext, ui: Ui) -> Result:
    log = await asyncio.to_thread(ctx.actionlog)
    return PendingList(ops=await asyncio.to_thread(log.unresolved))


async def _reconcile(req: ReconcileRequest, ctx: AppContext, ui: Ui) -> Result:
    from .services import reconcile
    return await reconcile.run(req.op, ctx, ui)


async def _log_clear(req: LogClearRequest, ctx: AppContext, ui: Ui) -> Result:
    log = await asyncio.to_thread(ctx.actionlog)
    await asyncio.to_thread(log.clear, req.force)
    return Message(text="Action log cleared")


async def _cache_clear(req: CacheClearRequest, ctx: AppContext, ui: Ui) -> Result:
    from .cache import clear_cache
    await asyncio.to_thread(clear_cache, ctx.require_config().identity)
    return Message(text="Cache cleared")


async def _history_clear(req: HistoryClearRequest, ctx: AppContext, ui: Ui) -> Result:
    from .history import History
    cfg = ctx.require_config()
    await asyncio.to_thread(History.for_identity(cfg.identity, cfg.history).clear)
    return Message(text="History cleared")


async def _doctor(req: DoctorRequest, ctx: AppContext, ui: Ui) -> Result:
    from .services.doctor import DoctorService
    return await DoctorService(ctx).run()


async def _init(req: InitRequest, ctx: AppContext, ui: Ui) -> Result:
    from .services.init import InitService
    try:
        return await InitService(env=ctx.env).run(req, ui)
    finally:
        await ctx.reset()  # never keep using the previous identity's config, adapter or log


async def _capture(req: AddRequest | SubRequest, ctx: AppContext, ui: Ui) -> Result:
    from .services.capture import CaptureService
    return await CaptureService(ctx).create(req, ui)


async def _fields(req: FieldsRequest, ctx: AppContext, ui: Ui) -> Result:
    from .services.capture import list_fields
    return await list_fields(ctx, req, ui)


async def _status(req: StatusRequest, ctx: AppContext, ui: Ui) -> Result:
    from .services.transition import TransitionService
    return await TransitionService(ctx).change(req, ui)


async def _logout(req: LogoutRequest, ctx: AppContext, ui: Ui) -> Result:
    from .services.logout import logout
    return await logout(req, ctx, ui)


async def _prefs(req: PinRequest | UnpinRequest | AliasRequest, ctx: AppContext, ui: Ui) -> Result:
    from .services.prefs import PrefsService
    svc = PrefsService(ctx)
    if isinstance(req, PinRequest):
        return await svc.pin(req)
    if isinstance(req, UnpinRequest):
        return await svc.unpin(req)
    return await svc.alias(req)


async def apply_context(req: ContextRequest, ctx: AppContext) -> ContextInfo:
    """Set, clear or show the session's working context (never written to config).
    Clearing needs no token; the adapter is taken only to validate or to name the project."""
    if req.clear:
        ctx.working_context = ctx.context_source = None
        ctx.context_error = None
        return ContextInfo(key=None)
    if req.key:
        if ctx.identity_blocked:
            raise JbenchError(ExitCode.AUTH, "identity_mismatch", ctx.identity_blocked)
        from .services.destination import resolve_project
        cfg = ctx.config_or_none()
        proj, by_key, notes = await resolve_project(
            await ctx.adapter(), req.key, "context", aliases=cfg.projects.aliases if cfg else {})
        if (by_key and proj.key != req.key) or not PROJECT_RE.fullmatch(proj.key):
            # Jira may canonicalise; the key ends up in a shell line, so refuse rather than guess
            raise JbenchError(ExitCode.NOT_FOUND, "not_found",
                              f"project {sanitize(req.key)} is not available as a context")
        ctx.working_context, ctx.context_source, ctx.context_error = proj.key, "command", None
        return ContextInfo(key=proj.key, project_name=proj.name, warnings=notes)
    if ctx.context_error:
        raise JbenchError(ExitCode.USAGE, "usage", ctx.context_error)
    if not ctx.working_context:
        return ContextInfo(key=None)
    try:  # the name is a courtesy: show works without a token
        name = (await (await ctx.adapter()).get_project(ctx.working_context)).name
    except JbenchError:
        name = None
    return ContextInfo(key=ctx.working_context, project_name=name)


async def _context(req: ContextRequest, ctx: AppContext, ui: Ui) -> Result:
    """Standalone: also the shell line that carries the context into the user's shell."""
    info = await apply_context(req, ctx)
    if req.clear:
        info.export_line = "unset JBENCH_CONTEXT"
    elif req.key:  # the resolved key (PROJECT_RE-checked above), never the typed name
        info.export_line = f"export JBENCH_CONTEXT={shlex.quote(info.key)}"
    return info


def default_executor(ctx: AppContext) -> Executor:
    ex = Executor(ctx)
    ex.register(ShowRequest, _show)
    ex.register(ListRequest, _list)
    ex.register(SearchRequest, _search)
    ex.register(ProjectsRequest, _projects)
    ex.register(OpenRequest, _open)
    ex.register(VersionRequest, _version)
    ex.register(LogRequest, _log)
    ex.register(LogClearRequest, _log_clear)
    ex.register(LogPendingRequest, _log_pending)
    ex.register(ReconcileRequest, _reconcile)
    ex.register(CacheClearRequest, _cache_clear)
    ex.register(HistoryClearRequest, _history_clear)
    ex.register(InitRequest, _init)
    ex.register(DoctorRequest, _doctor)
    ex.register(LogoutRequest, _logout)
    ex.register(AddRequest, _capture)
    ex.register(SubRequest, _capture)
    ex.register(FieldsRequest, _fields)
    ex.register(StatusRequest, _status)
    ex.register(ContextRequest, _context)
    ex.register(PinRequest, _prefs)
    ex.register(UnpinRequest, _prefs)
    ex.register(AliasRequest, _prefs)
    return ex
