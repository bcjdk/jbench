"""Human output as rich `Text` with clickable Jira references (console output)."""
import re

from rich.text import Text

from ..cli.render import render
from ..links import click_style
from ..results import Result

# Only `render` emits OSC 8 (sanitized Jira text has no ESC), so every match is one of its links.
_OSC8 = re.compile(r"\x1b\]8;;https://[^/\x1b]+/browse/([^\x1b]*)\x1b\\([^\x1b]*)\x1b\]8;;\x1b\\")


def render_rich(result: Result, site: str | None) -> Text:
    """Same text as `render(result, "human", site, links=False)`; each link the OSC 8 renderer
    would emit becomes an `open_ref('<KEY>')` span, for keys that pass `click_style` only."""
    linked = render(result, "human", site, links=True)
    out, pos = Text(), 0
    for m in _OSC8.finditer(linked):
        out.append(linked[pos:m.start()])
        out.append(m.group(2), style=click_style(m.group(1)))
        pos = m.end()
    out.append(linked[pos:])
    return out
