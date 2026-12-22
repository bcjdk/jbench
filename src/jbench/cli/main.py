import asyncio
import contextlib
import errno
import os
import sys
from collections.abc import Callable

from ..context import AppContext
from ..errors import Cancelled, ExitCode, JbenchError, unknown_outcome
from ..executor import default_executor
from ..links import issue_url, sanitize
from ..requests import DoctorRequest, LogRequest
from ..results import DoctorReport, IssueList, TransitionResult, WriteResult
from ..services.capture import REJECTED_EXIT
from ..ui import TtyUi
from .commands import check_scope, parse_line, wants_json
from .render import describe_op, render, render_error, render_target, render_warnings


def _exit_code(result) -> int:
    if isinstance(result, IssueList) and not result.complete:
        return ExitCode.PARTIAL
    if isinstance(result, DoctorReport):
        return result.exit_code
    if isinstance(result, (WriteResult, TransitionResult)) and result.state in (
            "acked", "acked-inaccessible"):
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


def _unresolved_warnings(ctx: AppContext, exclude: str | None = None) -> list[str]:
    """D9: one stderr line per unresolved operation before a write and on doctor/log; the
    command itself reports any configuration problem."""
    try:
        ops = ctx.actionlog().unresolved()
    except Exception:  # noqa: BLE001
        return []
    return [f"warning: operation {sanitize(r.op)} ({describe_op(r)}) "
            f"has an unknown outcome — run jbench reconcile {sanitize(r.op)}" for r in ops
            if r.op != exclude]


async def _close(ctx: AppContext) -> None:
    # neither a close error nor a Ctrl-C while closing may replace the result
    with contextlib.suppress(Exception, asyncio.CancelledError):
        await ctx.aclose()


async def _execute(ctx: AppContext, request, ui: TtyUi):
    try:
        result = await default_executor(ctx).run(request, ui)
    except BaseException:
        await _close(ctx)
        raise
    await _close(ctx)
    return result


def _interrupted_write(ctx: AppContext | None) -> WriteResult | TransitionResult | JbenchError | None:
    """After Ctrl-C: the outcome of the last write this process sent, read from the action log
    (never 130 once a write was sent). None when nothing was sent or it was definitely rejected."""
    if ctx is None or not ctx.sent_ops:
        return None
    op = ctx.sent_ops[-1]
    try:
        r = ctx.actionlog().operations().get(op)
    except Exception:  # noqa: BLE001 - unreadable log: the outcome is unknown
        r = None
    if r is not None and r.action == "transition":
        if r.state == "rejected":
            reason = r.fields.get("reason", "")
            if reason == "not_sent":
                return None
            return JbenchError(ExitCode(REJECTED_EXIT.get(reason, ExitCode.REJECTED)), "rejected",
                               f"Jira rejected the status change ({sanitize(reason)}); nothing changed")
        if r.state in ("confirmed", "acked", "acked-inaccessible") and r.fields.get("key"):
            key, cfg = r.fields["key"], ctx.config_or_none()
            return TransitionResult(
                op=op, state=r.state, key=key,
                url=issue_url(cfg.site_host, key) if cfg else None,
                project=key.rsplit("-", 1)[0],
                from_status=r.fields.get("from", ""), to_status=r.fields.get("to", ""),
                status=r.fields.get("status") if r.state == "confirmed" else None)
        err = unknown_outcome(op)
        err.extra["op"] = op
        return err
    if r is not None and r.state == "rejected":
        reason = r.fields.get("reason", "")
        if reason == "not_sent":  # classify's network case: the request never reached Jira
            return None
        return JbenchError(ExitCode(REJECTED_EXIT.get(reason, ExitCode.REJECTED)), "rejected",
                           f"Jira rejected the create ({sanitize(reason)}); nothing was created")
    if r is not None and r.state in ("confirmed", "acked", "acked-inaccessible") and r.fields.get("key"):
        key, cfg = r.fields["key"], ctx.config_or_none()
        assignee = r.fields.get("assignee", "me")
        return WriteResult(op=op, state=r.state, key=key,
                           url=issue_url(cfg.site_host, key) if cfg else None,
                           project=r.fields.get("project", key.rsplit("-", 1)[0]),
                           assignee=assignee if assignee in ("me", "default", "none") else "me")
    err = unknown_outcome(op)
    err.extra["op"] = op
    return err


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
    ctx = parsed = None
    stdout_tty = sys.stdout.isatty() if stdout_tty is None else stdout_tty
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
        if parsed.request.needs == "write" or isinstance(parsed.request,
                                                          (DoctorRequest, LogRequest)):
            for w in _unresolved_warnings(ctx, getattr(parsed.request, "op", None)):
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
        outcome = _interrupted_write(ctx)
        if isinstance(outcome, (WriteResult, TransitionResult)):
            site, links = render_target(ctx, parsed.links, parsed.output, stdout_tty)
            _out(render(outcome, parsed.output, site, links=links))
            return _exit_code(outcome)
        print(render_error(outcome or Cancelled("interrupted"), as_json), file=sys.stderr)
        return int(outcome.code) if outcome else ExitCode.INTERRUPTED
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
