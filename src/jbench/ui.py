import signal
import threading
from typing import Protocol

import click

from .errors import Cancelled, NeedsInput
from .links import sanitize
from .services.fields import FieldSpec, serialize


class Ui(Protocol):
    interactive: bool

    async def choose(self, title: str, options: list[str]) -> int: ...
    async def ask_text(self, prompt: str, secret: bool = False) -> str: ...
    async def confirm(self, prompt: str) -> bool: ...
    async def ask_fields(self, title: str, specs: list[FieldSpec],
                         values: dict[str, str | list[str]]) -> dict[str, str | list[str]]: ...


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

    async def ask_fields(self, title, specs, values):
        names = ", ".join(sanitize(s.name) for s in specs)

        def fn():
            click.echo(f"{sanitize(title)} needs more fields:", err=True)
            out: dict[str, str | list[str]] = {}
            for s in specs:
                out[s.field_id] = self._ask_one(s, values.get(s.field_id))
            return out

        return await self._run(f"{sanitize(title)} needs {names}", fn)

    @staticmethod
    def _ask_one(s: FieldSpec, prev):
        name = sanitize(s.name)

        def check(raw):  # click re-asks on BadParameter
            try:
                serialize(s, raw)
            except ValueError as e:
                raise click.BadParameter(str(e)) from None
            return raw

        if s.kind in ("option", "multi_option"):
            ids = [o.id for o in s.options]
            click.echo(name, err=True)
            for i, o in enumerate(s.options, 1):
                click.echo(f"  {i}. {sanitize(o.name)}", err=True)
            prev_ids = [prev] if isinstance(prev, str) else (prev or [])
            default = ",".join(str(ids.index(p) + 1) for p in prev_ids if p in ids) or None

            def pick(text):
                try:
                    idx = [int(x) for x in text.split(",") if x.strip()]
                    chosen = [ids[i - 1] for i in idx if i >= 1]
                    if len(chosen) != len(idx) or not chosen:
                        raise IndexError
                except (ValueError, IndexError):
                    raise click.BadParameter("enter numbers from the list") from None
                if s.kind == "option":
                    if len(chosen) != 1:
                        raise click.BadParameter("choose exactly one")
                    return chosen[0]
                return list(dict.fromkeys(chosen))

            label = "Choice" if s.kind == "option" else "Choices (comma-separated)"
            return click.prompt(label, default=default, value_proc=pick, err=True)
        default = prev if isinstance(prev, str) else (", ".join(prev) if prev else None)
        hint = {"date": " (YYYY-MM-DD)", "labels": " (comma-separated)"}.get(s.kind, "")
        return click.prompt(name + hint, default=default, value_proc=check, err=True)
