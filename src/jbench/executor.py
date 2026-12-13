from collections.abc import Awaitable, Callable

from .context import AppContext
from .errors import ExitCode, JbenchError
from . import __version__
from .requests import CommandRequest, ShowRequest, VersionRequest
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


async def _show(req: ShowRequest, ctx: AppContext, ui: Ui) -> Result:
    return await WorkloadService(await ctx.adapter()).show(req.key)


async def _version(req, ctx, ui) -> Result:
    return Message(text=f"jbench {__version__}")


def default_executor(ctx: AppContext) -> Executor:
    ex = Executor(ctx)
    ex.register(ShowRequest, _show)
    ex.register(VersionRequest, _version)
    return ex
