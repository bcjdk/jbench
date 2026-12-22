"""Inline capture editor for the board (design §3.6). It only edits text: the board turns a
submission into the same `add`/`sub` console line a user would type (decision D1)."""
from typing import ClassVar

from rich.text import Text
from textual.binding import Binding, BindingType
from textual.message import Message
from textual.widgets import Input

HINT = "enter create · tab fields · esc keep · ctrl+u clear"
BUSY_NOTE = "console busy — try again when the current command finishes"
UNKNOWN_NOTE = "an earlier create of this text has an unknown outcome — r to reconcile first"


class CaptureEditor(Input):
    """One-line summary editor; `draft_key` is `lane:KEY` or `card:KEY`."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "close", "Close, keep text"),
        Binding("ctrl+u", "clear", "Clear text"),
        # Wins over focus traversal in the editor only; the console's `tab` is its own binding.
        Binding("tab", "fields", "Add fields"),
    ]
    DEFAULT_CSS = """
    CaptureEditor { position: absolute; layer: capture; height: 3; border: round $jb-pending;
                    background: $surface; }
    CaptureEditor:focus { border: round $jb-pending; }
    """

    class Closed(Message):
        pass

    class FieldsRequested(Message):
        def __init__(self, draft_key: str):
            super().__init__()
            self.draft_key = draft_key

    def __init__(self, draft_key: str, lane_key: str, title: str, value: str = ""):
        super().__init__(value=value, id="capture-editor")
        self.draft_key, self.lane_key = draft_key, lane_key
        self.border_title = Text(title)  # Text: project names are untrusted, never markup
        self.border_subtitle = HINT

    def action_close(self) -> None:
        self.post_message(self.Closed())

    def action_clear(self) -> None:
        self.value = ""

    def action_fields(self) -> None:
        self.post_message(self.FieldsRequested(self.draft_key))
