import signal
import threading
from typing import Protocol

import click

from .errors import Cancelled, NeedsInput


class Ui(Protocol):
    interactive: bool

    async def choose(self, title: str, options: list[str]) -> int: ...
    async def ask_text(self, prompt: str, secret: bool = False) -> str: ...
    async def confirm(self, prompt: str) -> bool: ...


class TtyUi:
    def __init__(self, interactive: bool):
        self.interactive = interactive

    async def _run(self, prompt: str, fn):
        if not self.interactive:
            raise NeedsInput(f"input required: {prompt}")
        # Standalone CLI only: prompt on the main thread (blocking the loop is fine here) with
        # Python's default SIGINT handler, so Ctrl-C interrupts input() and getpass restores echo.
        # asyncio.run's own handler would only cancel the task and leave input() blocked.
        # An ignored SIGINT (e.g. a background job) stays ignored.
        swap = (threading.current_thread() is threading.main_thread()
                and signal.getsignal(signal.SIGINT) is not signal.SIG_IGN)
        old = signal.signal(signal.SIGINT, signal.default_int_handler) if swap else None
        try:
            return fn()
        except click.Abort:
            raise Cancelled() from None
        finally:
            if swap:
                signal.signal(signal.SIGINT, old)

    async def choose(self, title: str, options: list[str]) -> int:
        def fn():
            click.echo(title, err=True)
            for i, o in enumerate(options, 1):
                click.echo(f"  {i}. {o}", err=True)
            return click.prompt("Choice", type=click.IntRange(1, len(options)), err=True) - 1

        return await self._run(title, fn)

    async def ask_text(self, prompt: str, secret: bool = False) -> str:
        return await self._run(
            prompt, lambda: click.prompt(prompt, hide_input=secret, err=True))

    async def confirm(self, prompt: str) -> bool:
        return await self._run(prompt, lambda: click.confirm(prompt, err=True))
