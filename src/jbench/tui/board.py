"""Text-rendered board: one `Lane` widget per project, each a single `rich.text.Text`."""
from dataclasses import replace
from typing import ClassVar

from rich.cells import cell_len, chop_cells
from rich.style import Style
from rich.text import Text
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.events import MouseDown, Resize
from textual.geometry import Region
from textual.message import Message
from textual.reactive import reactive
from textual.widgets import Static

from jbench.links import fit, sanitize
from jbench.store import BoardStore
from jbench.tui.board_model import (
    COLUMNS,
    VISIBLE_ROWS,
    CardModel,
    LaneModel,
    Selection,
    ViewState,
    build_lanes,
    column_counts,
    hidden_count,
    move,
    reselect,
    selected_issue,
)

SEP = " │ "
POSTIT_LINES = 4
_DEFAULT_WIDTH = 80


def col_width(width: int) -> int:
    return max((width - 2 * len(SEP)) // len(COLUMNS), 10)


def _row(content: str, width: int, issue_id: str | None, style: str = "") -> Text:
    t = Text(fit(content, width), style=style)
    if issue_id is not None:
        t.stylize(Style(meta={"card": issue_id}))
    return t


def _bottom(card: CardModel) -> str:
    i = card.issue
    if card.flagged:
        return f"⚠ {sanitize(i.status)}"
    if card.parent_label:
        return sanitize(card.parent_label)
    return sanitize(i.issue_type if i.priority is None else f"{i.issue_type} · {i.priority}")


def _edge(left: str, label: str, right: str, width: int) -> str:
    label = fit(label, max(width - 4, 1)).rstrip()
    return left + "─ " + label + " " + "─" * max(width - cell_len(label) - 5, 0) + right


def _postit(card: CardModel, width: int, selected: bool) -> list[Text]:
    iid, key = card.issue.id, sanitize(card.issue.key)
    inner = width - 4
    chunks = chop_cells(sanitize(card.issue.summary), inner) or [""]
    if len(chunks) > 2:
        chunks = [chunks[0], fit(chunks[1] + chunks[2], inner)]
    chunks += [""] * (2 - len(chunks))
    top = _edge("┌", ("»" if selected else "") + key, "┐", width)
    style = "bold reverse" if selected else ""
    return [
        _row(top, width, iid, style),
        *[_row(f"│ {fit(c, inner)} │", width, iid, "bold" if selected else "") for c in chunks],
        _row(_edge("└", _bottom(card), "┘", width), width, iid, style),
    ]


def _compact(card: CardModel, width: int, selected: bool) -> list[Text]:
    i = card.issue
    parts = [("»" if selected else " ")]
    if card.child_of:
        parts.append("└ ")
    parts.append(sanitize(i.key))
    if not card.child_of and i.hierarchy_level == -1 and i.parent:
        parts.append(f" ↑{sanitize(i.parent.key)}")
    if card.flagged:
        parts.append(" ⚠")
    parts.append(" " + sanitize(i.summary))
    return [_row("".join(parts), width, i.id, "bold reverse" if selected else "")]


def card_height(compact: bool) -> int:
    return 1 if compact else POSTIT_LINES


def _column(lane: LaneModel, c: int, width: int, compact: bool, sel_row: int | None) -> list[Text]:
    out: list[Text] = []
    for r, card in enumerate(lane.visible(c)):
        build = _compact if compact else _postit
        out += build(card, width, r == sel_row)
    if (n := hidden_count(lane, c)):
        out.append(_row(f"+{n} more (↓ to expand)", width, None, "dim"))
    return out


def render_lane(lane: LaneModel, sel: tuple[int, int] | None, width: int, compact: bool) -> Text:
    p = lane.project
    n = sum(lane.counts)
    mark = "»" if sel and sel[1] < 0 else ""
    text = Text(f"{'▸' if lane.collapsed else '▾'} {mark}{sanitize(p.key)}  {sanitize(p.name)}  {n}", style="bold")
    if lane.collapsed:
        return text
    cw = col_width(width)
    cols = [_column(lane, c, cw, compact, sel[1] if sel and sel[0] == c else None)
            for c in range(len(COLUMNS))]
    for y in range(max(map(len, cols), default=0)):
        text.append("\n")
        for c, col in enumerate(cols):
            if c:
                text.append(SEP, style="dim")
            text.append_text(col[y] if y < len(col) else Text(" " * cw))
    return text


class Lane(Static):
    """One project row. Re-renders only when (signature, selection, width) changes."""

    def __init__(self, project_key: str):
        super().__init__("", id=f"lane-{project_key}", markup=False)
        self.lane: LaneModel | None = None
        self.text = Text("")
        self._key: tuple | None = None

    def update_model(self, lane: LaneModel, selection_row: tuple[int, int] | None,
                     width: int, compact: bool = False) -> None:
        key = (lane.signature(), selection_row, width, compact)
        self.lane = lane
        if key == self._key:
            return
        self._key = key
        self.text = render_lane(lane, selection_row, width, compact)
        self.update(self.text)


class Board(VerticalScroll, can_focus=True):
    BINDINGS: ClassVar[list[Binding]] = [
        Binding("up,k", "move('up')", "Up", show=False),
        Binding("down,j", "move('down')", "Down", show=False),
        Binding("left,h", "move('left')", "Left", show=False),
        Binding("right,l", "move('right')", "Right", show=False),
        Binding("enter", "preview", "Preview", show=False),
        Binding("o", "open", "Open in Jira", show=False),
        Binding("z", "toggle_lane", "Collapse lane", show=False),
        Binding("v", "toggle_compact", "Compact", show=False),
        Binding("R", "refresh_board", "Refresh", show=False),
    ]
    DEFAULT_CSS = """
    Board { height: 1fr; }
    Board > #board-header { dock: top; height: 1; background: $panel; text-style: bold; }
    Lane { height: auto; margin-bottom: 1; }
    """
    view: reactive[ViewState] = reactive(ViewState(), init=False)

    class PreviewRequested(Message):
        def __init__(self, issue_id: str):
            super().__init__()
            self.issue_id = issue_id

    class OpenRequested(Message):
        def __init__(self, ref: str):
            super().__init__()
            self.ref = ref

    class ContextMenuRequested(Message):
        def __init__(self, issue_id: str, screen_x: int, screen_y: int):
            super().__init__()
            self.issue_id, self.screen_x, self.screen_y = issue_id, screen_x, screen_y

    class RefreshRequested(Message):
        pass

    def __init__(self, store: BoardStore, site: str | None):
        super().__init__()
        self.store, self.site = store, site
        self.selection: Selection | None = None
        self.header_text = ""
        self._lanes: list[LaneModel] = []
        self._widgets: dict[str, Lane] = {}
        self._header = Static("", id="board-header", markup=False)
        self._width = _DEFAULT_WIDTH

    def on_mount(self) -> None:
        self.mount(self._header)
        self.store.subscribe(self._on_store)
        self._rebuild()

    def _on_store(self) -> None:
        if self.is_attached:
            self._rebuild()

    def watch_view(self) -> None:
        self._rebuild()

    def on_resize(self, event: Resize) -> None:
        self._rebuild()

    def selected_issue(self):
        return selected_issue(self._lanes, self.selection) if self.selection else None

    # -- model/selection ---------------------------------------------------------------
    def _first_selectable(self) -> Selection | None:
        for li, la in enumerate(self._lanes):
            if la.collapsed:
                return Selection(li, 0, -1)
            for c in range(len(COLUMNS)):
                if la.columns[c]:
                    return Selection(li, c, 0)
        return None

    def _rebuild(self) -> None:
        old = self.selected_issue()
        fallback = self.selection
        view = self.view
        for _ in range(2):
            lanes = build_lanes(self.store.issues(), view)
            sel = reselect(lanes, old.id if old else "", fallback) if fallback else None
            self._lanes = lanes
            if sel is None:
                sel = self._first_selectable()
            if sel and sel.row >= VISIBLE_ROWS and lanes[sel.lane].project.key not in view.expanded:
                view = replace(view, expanded=view.expanded | {lanes[sel.lane].project.key})
                continue
            break
        if view is not self.view:
            self.set_reactive(Board.view, view)
        self.selection = sel
        self._draw()

    def _draw(self) -> None:
        w = self.scrollable_content_region.width or self._width
        self._width = w
        counts = column_counts(self._lanes)
        cw = col_width(w)
        self.header_text = SEP.join(
            fit(f"{name}  {n}", cw) for name, n in zip(COLUMNS, counts, strict=True)).rstrip()
        self._header.update(Text(self.header_text))
        keys = [la.project.key for la in self._lanes]
        for k in [k for k in self._widgets if k not in keys]:
            self._widgets.pop(k).remove()
        for li, la in enumerate(self._lanes):
            k = la.project.key
            sel = (self.selection.column, self.selection.row) if self.selection and self.selection.lane == li else None
            widget = self._widgets.get(k)
            if widget is None:
                widget = self._widgets[k] = Lane(k)
                nxt = next((self._widgets[x] for x in keys[li + 1:] if x in self._widgets), None)
                widget.update_model(la, sel, w, self.view.compact)
                self.mount(widget, before=nxt) if nxt else self.mount(widget)
            else:
                widget.update_model(la, sel, w, self.view.compact)
        self.call_after_refresh(self._reveal)

    def _reveal(self) -> None:
        s = self.selection
        if s is None or s.lane >= len(self._lanes):
            return
        widget = self._widgets.get(self._lanes[s.lane].project.key)
        if widget is None or not widget.is_mounted:
            return
        h = card_height(self.view.compact) if s.row >= 0 else 1
        y = widget.virtual_region.y + (1 + s.row * h if s.row >= 0 else 0)
        self.scroll_to_region(Region(0, y, 1, h), animate=False, center=False, immediate=False)

    # -- actions -----------------------------------------------------------------------
    def action_move(self, direction: str) -> None:
        if self.selection is None:
            return
        new = move(self._lanes, self.selection, direction)
        if new is None:
            return
        self._select(new)

    def _select(self, new: Selection) -> None:
        key = self._lanes[new.lane].project.key
        if new.row >= VISIBLE_ROWS and key not in self.view.expanded:
            self.selection = new
            self.view = replace(self.view, expanded=self.view.expanded | {key})
            return
        self.selection = new
        self._draw()

    def action_preview(self) -> None:
        if self.selection and self.selection.row < 0:
            self.action_toggle_lane()
        elif (i := self.selected_issue()):
            self.post_message(self.PreviewRequested(i.id))

    def action_open(self) -> None:
        if (i := self.selected_issue()):
            self.post_message(self.OpenRequested(i.key))

    def action_toggle_lane(self) -> None:
        if self.selection is None:
            return
        key = self._lanes[self.selection.lane].project.key
        coll = self.view.collapsed
        self.view = replace(self.view, collapsed=coll - {key} if key in coll else coll | {key})

    def action_toggle_compact(self) -> None:
        self.view = replace(self.view, compact=not self.view.compact)

    def action_refresh_board(self) -> None:
        self.post_message(self.RefreshRequested())

    def on_mouse_down(self, event: MouseDown) -> None:
        if event.button == 3 and (iid := event.style.meta.get("card")):
            self.post_message(self.ContextMenuRequested(iid, event.screen_x, event.screen_y))
