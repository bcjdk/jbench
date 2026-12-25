"""Mouse selection in the console log: spans past a line's end must clamp, not crash."""
from __future__ import annotations

import pytest
from textual.app import App, ComposeResult
from textual.geometry import Offset
from textual.selection import Selection

from jbench.tui.console import ConsoleLog

LINES = ["error: short", "second line here", "x"]


class _App(App):
    def compose(self) -> ComposeResult:
        yield ConsoleLog(id="log")


async def _highlighted(selection: Selection, y: int) -> str:
    """Render line y with the selection set; return the text carrying the selection style."""
    app = _App()
    async with app.run_test(size=(80, 10)) as pilot:
        log = app.query_one(ConsoleLog)
        for line in LINES:
            log.write(line)
        await pilot.pause()
        app.screen.selections = {log: selection}
        log._line_cache.clear()
        style = app.screen.get_component_rich_style("screen--selection")
        strip = log._render_line(y, 0, 80)
        return "".join(s.text for s in strip if s.style and s.style.bgcolor == style.bgcolor)


@pytest.mark.parametrize("sel,y,expected", [
    (Selection(Offset(2, 0), Offset(7, 0)), 0, "ror: "),          # normal, inside the line
    (Selection(Offset(7, 0), Offset(40, 0)), 0, "short"),         # ends past the end
    (Selection(Offset(30, 0), Offset(40, 0)), 0, ""),             # wholly past the end
    (Selection(Offset(14, 1), Offset(40, 2)), 1, "re"),           # multi-line: first line to its end
    (Selection(Offset(0, 1), Offset(40, 2)), 2, "x"),             # multi-line: last end past text
    (Selection(None, None), 0, "error: short"),                   # select-all
])
async def test_selection_span_clamps(sel, y, expected):
    assert await _highlighted(sel, y) == expected
