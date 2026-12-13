import asyncio
import os
import sys
from collections.abc import Callable

from .. import config as config_mod
from ..context import AppContext
from ..errors import ExitCode, JbenchError
from ..executor import default_executor
from ..links import links_enabled, resolve_link_mode
from ..results import DoctorReport, IssueList
from ..ui import TtyUi
from .commands import parse_line, wants_json
from .render import render, render_error


def _exit_code(result) -> int:
    if isinstance(result, IssueList) and not result.complete:
        return ExitCode.PARTIAL
    if isinstance(result, DoctorReport):
        return result.exit_code
    return ExitCode.OK


def main(argv: list[str] | None = None,
         ctx_factory: Callable[[], AppContext] | None = None,
         stdin_tty: bool | None = None, stdout_tty: bool | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    as_json = wants_json(args)
    try:
        parsed = parse_line(args)
        if parsed.help is not None:
            print(parsed.help.text)
            return ExitCode.OK
        stdin_tty = sys.stdin.isatty() if stdin_tty is None else stdin_tty
        stdout_tty = sys.stdout.isatty() if stdout_tty is None else stdout_tty
        interactive = stdin_tty and stdout_tty and not parsed.no_input
        ctx = (ctx_factory or AppContext)()
        result = asyncio.run(default_executor(ctx).run(parsed.request, TtyUi(interactive)))
        try:
            cfg = ctx.config_or_none()
        except JbenchError as e:
            if e.category != "config_invalid":
                raise
            cfg = None  # render context only: `doctor` must still print its report
        site = None
        links = links_enabled(resolve_link_mode(parsed.links, ctx.env, None), stdout_tty, ctx.env)
        if cfg is not None:
            site = cfg.site_host
            links = links_enabled(resolve_link_mode(parsed.links, ctx.env, cfg.links),
                                  stdout_tty, ctx.env)
            if isinstance(result, IssueList) and result.capabilities_changed:
                config_mod.save_config(cfg.model_copy(update={
                    "capabilities": {**cfg.capabilities, **result.capabilities_changed}}))
        print(render(result, parsed.output, site, links=links))
        return _exit_code(result)
    except JbenchError as e:
        print(render_error(e, as_json), file=sys.stderr)
        return int(e.code)
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return ExitCode.INTERRUPTED
    except Exception as e:
        if os.environ.get("JBENCH_DEBUG") == "1":
            raise
        print(f"error: {e}", file=sys.stderr)
        return ExitCode.INTERNAL


def run() -> None:
    sys.exit(main())
