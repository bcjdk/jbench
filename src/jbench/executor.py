from collections.abc import Awaitable, Callable

from .context import AppContext
from .errors import ExitCode, JbenchError
from . import __version__
from .requests import (CommandRequest, ListRequest, OpenRequest, ProjectsRequest,
                       SearchRequest, ShowRequest, VersionRequest)
from .results import Message, Result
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


def default_executor(ctx: AppContext) -> Executor:
    ex = Executor(ctx)
    ex.register(ShowRequest, _show)
    ex.register(ListRequest, _list)
    ex.register(SearchRequest, _search)
    ex.register(ProjectsRequest, _projects)
    ex.register(OpenRequest, _open)
    ex.register(VersionRequest, _version)
    return ex
