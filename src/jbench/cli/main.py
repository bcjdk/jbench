import asyncio
import contextlib
import errno
import os
import sys
from collections.abc import Callable

from ..context import AppContext
from ..errors import Cancelled, ExitCode, JbenchError
from ..executor import default_executor
from ..links import sanitize
from ..results import DoctorReport, IssueList, WriteResult
from ..ui import TtyUi
from .commands import check_scope, parse_line, wants_json
from .render import render, render_error, render_target, render_warnings


def _exit_code(result) -> int:
    if isinstance(result, IssueList) and not result.complete:
        return ExitCode.PARTIAL
    if isinstance(result, DoctorReport):
        return result.exit_code
    if isinstance(result, WriteResult) and result.state in ("acked", "acked-inaccessible"):
        return ExitCode.ACKED_DETAILS_UNAVAILABLE
    return ExitCode.OK


def _out(text: str) -> None:
    try:
        print(text)
        sys.stdout.flush()  # surface a closed pipe here, not at interpreter exit
    except OSError as e:
        if e.errno == errno.EINVAL:  # Windows reports a closed pipe as EINVAL
            raise BrokenPipeError(errno.EPIPE, "broken pipe") from e
        raise


def _unresolved_warnings(ctx: AppContext) -> list[str]:
    """D9: one stderr line per unresolved operation before a write; the write itself reports
    any configuration problem."""
    try:
        ops = ctx.actionlog().unresolved()
    except Exception:  # noqa: BLE001
        return []
    return [f'warning: operation {sanitize(r.op)} ({sanitize(r.action)} '
            f'"{sanitize(r.fields.get("summary", ""))}" in {sanitize(r.fields.get("project", "-"))}) '
            f"has an unknown outcome — run jbench reconcile {sanitize(r.op)}" for r in ops]


async def _execute(ctx: AppContext, request, ui: TtyUi):
    try:
        return await default_executor(ctx).run(request, ui)
    finally:
        with contextlib.suppress(Exception):  # a close error never replaces the result
            await ctx.aclose()


def _launch(ctx: AppContext) -> int:
    ctx.require_config()  # not_configured (exit 2) before any UI starts
    from ..tui.app import JbenchApp  # lazy: textual stays out of the plain CLI path
    app = JbenchApp(ctx)
    app.run()
    return app.return_code or ExitCode.OK  # Textual sets 1 after a fatal error


def main(argv: list[str] | None = None,
         ctx_factory: Callable[[], AppContext] | None = None,
         stdin_tty: bool | None = None, stdout_tty: bool | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    as_json = wants_json(args)
    try:
        if not args:
            stdin_tty = sys.stdin.isatty() if stdin_tty is None else stdin_tty
            stdout_tty = sys.stdout.isatty() if stdout_tty is None else stdout_tty
            if stdin_tty and stdout_tty:
                return _launch((ctx_factory or AppContext)())
        parsed = parse_line(args)
        if parsed.help is not None:
            _out(parsed.help.text)
            return ExitCode.OK
        check_scope(parsed.request, "standalone")
        stdin_tty = sys.stdin.isatty() if stdin_tty is None else stdin_tty
        stdout_tty = sys.stdout.isatty() if stdout_tty is None else stdout_tty
        interactive = stdin_tty and stdout_tty and not parsed.no_input
        ctx = (ctx_factory or AppContext)()
        if parsed.request.needs == "write":
            for w in _unresolved_warnings(ctx):
                print(w, file=sys.stderr)
        result = asyncio.run(_execute(ctx, parsed.request, TtyUi(interactive)))
        site, links = render_target(ctx, parsed.links, parsed.output, stdout_tty)
        _out(render(result, parsed.output, site, links=links))
        for w in render_warnings(result):
            print(w, file=sys.stderr)
        return _exit_code(result)
    except JbenchError as e:
        print(render_error(e, as_json), file=sys.stderr)
        return int(e.code)
    except KeyboardInterrupt:
        print(render_error(Cancelled("interrupted"), as_json), file=sys.stderr)
        return ExitCode.INTERRUPTED
    except BrokenPipeError:
        with contextlib.suppress(OSError, ValueError):  # silence the flush at interpreter exit
            fd = sys.stdout.fileno()
            null = os.open(os.devnull, os.O_WRONLY)
            os.dup2(null, fd)
            os.close(null)
        return ExitCode.BROKEN_PIPE
    except Exception as e:
        if os.environ.get("JBENCH_DEBUG") == "1":
            raise
        err = JbenchError(ExitCode.INTERNAL, "internal", str(e) or type(e).__name__)
        print(render_error(err, as_json), file=sys.stderr)
        return ExitCode.INTERNAL


def run() -> None:
    sys.exit(main())
