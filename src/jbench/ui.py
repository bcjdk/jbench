import asyncio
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
            raise NeedsInput(prompt)
        try:
            return await asyncio.to_thread(fn)
        except click.Abort:
            raise Cancelled() from None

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
