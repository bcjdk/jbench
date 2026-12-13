import asyncio
from collections.abc import Awaitable, Callable

from . import __version__
from .context import AppContext
from .errors import ExitCode, JbenchError
from .requests import (
    CommandRequest,
    DoctorRequest,
    InitRequest,
    ListRequest,
    LogClearRequest,
    LogRequest,
    OpenRequest,
    ProjectsRequest,
    SearchRequest,
    ShowRequest,
    VersionRequest,
)
from .results import LogLines, Message, Result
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
        elif request.needs == "adapter":
            await self.ctx.adapter()  # raises not_configured unless injected/configured
        handler = self._handlers.get(type(request))
        if handler is None:
            raise JbenchError(ExitCode.INTERNAL, "internal",
                              f"no handler for {type(request).__name__}")
        return await handler(request, self.ctx, ui)


async def _svc(ctx: AppContext) -> WorkloadService:
    cfg = ctx.config_or_none()
    return WorkloadService(await ctx.adapter(), cfg.capabilities if cfg else None)


async def _show(req: ShowRequest, ctx: AppContext, ui: Ui) -> Result:
    return await (await _svc(ctx)).show(req.key)


async def _list(req: ListRequest, ctx: AppContext, ui: Ui) -> Result:
    return await (await _svc(ctx)).list_issues(req.created, req.projects)


async def _search(req: SearchRequest, ctx: AppContext, ui: Ui) -> Result:
    return await (await _svc(ctx)).search(req.text)


async def _projects(req: ProjectsRequest, ctx: AppContext, ui: Ui) -> Result:
    return await (await _svc(ctx)).projects(req.all)


async def _open(req: OpenRequest, ctx: AppContext, ui: Ui) -> Result:
    return await (await _svc(ctx)).open(req.ref, ctx.require_config().site_host)


async def _version(req, ctx, ui) -> Result:
    return Message(text=f"jbench {__version__}")


async def _log(req: LogRequest, ctx: AppContext, ui: Ui) -> Result:
    log = await asyncio.to_thread(ctx.actionlog)
    return LogLines(lines=await asyncio.to_thread(log.lines, req.limit))


async def _log_clear(req: LogClearRequest, ctx: AppContext, ui: Ui) -> Result:
    log = await asyncio.to_thread(ctx.actionlog)
    await asyncio.to_thread(log.clear, req.force)
    return Message(text="Action log cleared")


async def _doctor(req: DoctorRequest, ctx: AppContext, ui: Ui) -> Result:
    from .services.doctor import DoctorService
    return await DoctorService(ctx).run()


async def _init(req: InitRequest, ctx: AppContext, ui: Ui) -> Result:
    from .services.init import InitService
    try:
        return await InitService(env=ctx.env).run(req, ui)
    finally:
        ctx.reset()  # never keep using the previous identity's config, adapter or log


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
    ex.register(InitRequest, _init)
    ex.register(DoctorRequest, _doctor)
    return ex
