from typing import ClassVar, Literal

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Input, OptionList, Static
from textual.widgets.option_list import Option

COPY_TIP = ("  Drag over console output, then ctrl+c. If nothing pastes, your terminal blocks\n"
            "  app clipboard access (iTerm2: Settings > General > Selection). Or hold Option\n"
            "  (iTerm2) / Shift (most other terminals) while dragging, and copy as usual.")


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


class HelpScreen(ModalScreen[None]):
    """Key bindings for the layer you came from, plus the global ones. Plain Text only."""

    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "dismiss", "Close")]
    DEFAULT_CSS = """
    HelpScreen { align: center middle; }
    HelpScreen > VerticalScroll { width: 70; max-height: 80%; border: round $accent; padding: 0 1; }
    """

    def __init__(self, layer: Literal["board", "console", "overlay"], source: Screen | None = None):
        super().__init__()
        self.help_layer, self.source = layer, source  # source: the overlay F1 was pressed on

    @staticmethod
    def _rows(bindings) -> Text:
        out = Text()
        seen = set()
        for b in bindings:
            if isinstance(b, Binding) and b.description and not b.system:
                row = (b.key_display or b.key.replace(",", " / "), b.description)
                if row not in seen:
                    seen.add(row)
                    out.append(f"  {row[0]:<14}{row[1]}\n")
        return out

    def compose(self) -> ComposeResult:
        # Lazy: board/console/app import this module.
        from .app import JbenchApp
        from .board import Board
        from .console import ConsoleInput
        layer = {"board": ("Board", Board), "console": ("Console", ConsoleInput),
                 "overlay": ("Overlay", type(self.source))}[self.help_layer]
        with VerticalScroll():
            yield Static(Text(f"{layer[0]} keys", style="bold"))
            yield Static(self._rows(layer[1].BINDINGS))
            yield Static(Text("Global keys", style="bold"))
            yield Static(self._rows(JbenchApp.BINDINGS))
            yield Static(Text("Copying text", style="bold"))
            yield Static(Text(COPY_TIP + "\n"))
            yield Static(Text("esc closes this help", style="dim"))
