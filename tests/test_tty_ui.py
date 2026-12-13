import pytest

from jbench.errors import NeedsInput
from jbench.ui import TtyUi


async def test_tty_ui_noninteractive_raises_needs_input():
    ui = TtyUi(interactive=False)
    for coro in (ui.choose("t", ["a"]), ui.ask_text("p"), ui.confirm("c")):
        with pytest.raises(NeedsInput):
            await coro
