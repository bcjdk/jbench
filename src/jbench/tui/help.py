from typing import ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.screen import ModalScreen
from textual.widgets import Input, OptionList
from textual.widgets.option_list import Option


class HistorySearchScreen(ModalScreen[str | None]):
    """Filter-as-you-type search over console history (newest first). Returns the entry or None."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "dismiss(None)", "Cancel"),
        Binding("down", "move(1)", show=False),
        Binding("up", "move(-1)", show=False),
    ]
    DEFAULT_CSS = """
    HistorySearchScreen { align: center middle; }
    HistorySearchScreen > Input, HistorySearchScreen > OptionList { width: 80%; }
    HistorySearchScreen > OptionList { max-height: 12; }
    """

    def __init__(self, entries: list[str]):
        super().__init__()
        self.entries = entries[::-1]

    def compose(self) -> ComposeResult:
        yield Input(placeholder="search history (enter: use, esc: cancel)", id="history-query")
        yield OptionList(*self._options(""), id="history-matches")

    def _options(self, q: str) -> list[Option]:
        q = q.casefold()
        return [Option(Text(e), id=str(i)) for i, e in enumerate(self.entries) if q in e.casefold()]

    def on_input_changed(self, event: Input.Changed) -> None:
        ol = self.query_one(OptionList)
        ol.clear_options()
        ol.add_options(self._options(event.value))
        ol.highlighted = 0 if ol.option_count else None

    def action_move(self, delta: int) -> None:
        ol = self.query_one(OptionList)
        ol.action_cursor_down() if delta > 0 else ol.action_cursor_up()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        ol = self.query_one(OptionList)
        i = ol.highlighted if ol.highlighted is not None else (0 if ol.option_count else None)
        self.dismiss(None if i is None else self.entries[int(ol.get_option_at_index(i).id)])

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(self.entries[int(event.option.id)])
