"""Text-rendered board: one `Lane` widget per project, each a single `rich.text.Text`."""
from dataclasses import replace
from typing import ClassVar

from rich.cells import cell_len, chop_cells
from rich.style import Style
from rich.text import Text
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.events import Click, Resize
from textual.geometry import Region
from textual.message import Message
from textual.reactive import reactive
from textual.timer import Timer
from textual.widgets import Static

from jbench.links import ISSUE_RE, PROJECT_RE, click_style, fit, is_ref, sanitize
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
from jbench.tui.theme import role_styles

SEP = " │ "
POSTIT_LINES = 4
NAME_MAX = 40  # lane header project-name cap, cells
_DEFAULT_WIDTH = 80


def _sep_style(roles: dict[str, Style]) -> Style:
    return roles.get("muted", Style()) + Style(dim=True, bold=False)


def col_width(width: int) -> int:
    return max((width - 2 * len(SEP)) // len(COLUMNS), 10)


FILTER_DEBOUNCE = 0.15

Span = tuple[int, int, Style | None]


def _issue_link(key: str | None) -> Style | None:
    return click_style(key, ISSUE_RE)


class RefLinks:
    """Widget mixin: target of `open_ref` click actions (Textual runs `@click` actions on the
    clicked widget). Re-validates the key, then asks the app to open it via the executor."""

    def action_open_ref(self, ref: str) -> None:
        if is_ref(ref):
            self.post_message(Board.OpenRequested(ref))  # type: ignore[attr-defined]


def _row(content: str, width: int, issue_id: str | None, style: Style | str = "",
         links: tuple[Span, ...] = ()) -> Text:
    t = Text(fit(content, width), style=style)
    if issue_id is not None:
        t.stylize(Style(meta={"card": issue_id}))
    for start, end, link in links:  # truncation keeps char offsets; Text clips past the end
        if link is not None and end > start:
            t.stylize(link, start, end)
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


def _keyed(link: Style | None, roles: dict[str, Style], selected: bool) -> Style | None:
    """Link span for a key: link colour (not on the selected band) plus the unchanged `@click` meta."""
    if link is None:
        return None
    return link + (Style(bold=True) if selected else roles.get("link", Style()))


def wrap_cells(text: str, width: int) -> list[str]:
    """Greedy word wrap by terminal cells; a word wider than a line is chopped."""
    lines: list[str] = []
    cur = ""
    for word in text.split():
        for part in chop_cells(word, width) if cell_len(word) > width else [word]:
            if cur and cell_len(cur) + 1 + cell_len(part) <= width:
                cur += " " + part
            else:
                if cur:
                    lines.append(cur)
                cur = part
    if cur:
        lines.append(cur)
    return lines


_PRIORITY_ROLE = {"Highest": "failed", "High": "pending"}


def _postit(card: CardModel, width: int, selected: bool, sel: Style,
            roles: dict[str, Style] | None = None) -> list[Text]:
    roles = roles or {}
    iid, key = card.issue.id, sanitize(card.issue.key)
    inner = width - 4
    chunks = wrap_cells(sanitize(card.issue.summary), inner) or [""]
    if len(chunks) > 2:
        chunks = [chunks[0], fit(" ".join(chunks[1:]), inner)]
    chunks += [""] * (2 - len(chunks))
    top = _edge("┌", ("» " if selected else "") + key, "┐", width)
    style = sel if selected else Style()
    link = _issue_link(card.issue.key)
    k0 = 3 + 2 * selected
    bottom = _bottom(card)
    parent = card.issue.parent.key if card.parent_label and not card.flagged and card.issue.parent else None
    plink = _issue_link(parent)
    last = _row(_edge("└", bottom, "┘", width), width, iid, style, ((3, 3 + len(bottom), plink),))
    if plink is not None and parent and not selected and (at := bottom.rfind(sanitize(parent))) >= 0:
        last.stylize(roles.get("link", Style()), 3 + at, 3 + at + len(sanitize(parent)))
    prio = card.issue.priority
    if not selected and not card.flagged and not card.parent_label and prio in _PRIORITY_ROLE:
        at = 3 + len(sanitize(card.issue.issue_type)) + 3
        last.stylize(roles.get(_PRIORITY_ROLE[prio], Style()), at, at + len(sanitize(prio)))
    return [
        _row(top, width, iid, style, ((k0, k0 + len(key), _keyed(link, roles, selected)),)),
        *[_row(f"│ {fit(c, inner)} │", width, iid, style,
               ((2, 2 + len(c.rstrip()), link),)) for c in chunks],
        last,
    ]


def _compact(card: CardModel, width: int, selected: bool, sel: Style,
             roles: dict[str, Style] | None = None) -> list[Text]:
    roles = roles or {}
    i = card.issue
    link = _issue_link(i.key)
    parts: list[tuple[str, Style | None]] = [("» " if selected else "  ", None)]
    if card.child_of:
        parts.append(("└ ", None))
    parts.append((sanitize(i.key), _keyed(link, roles, selected)))
    if not card.child_of and i.hierarchy_level == -1 and i.parent:
        parts += [(" ", None), (f"↑{sanitize(i.parent.key)}", _keyed(_issue_link(i.parent.key), roles, selected))]
    if card.flagged:
        parts.append((" ⚠", None))
    parts += [(" ", None), (sanitize(i.summary), link)]
    spans, pos = [], 0
    for text, style in parts:
        spans.append((pos, pos + len(text), style))
        pos += len(text)
    return [_row("".join(t for t, _ in parts), width, i.id, sel if selected else Style(), tuple(spans))]


def card_height(compact: bool) -> int:
    return 1 if compact else POSTIT_LINES


def lane_height(lane: LaneModel, compact: bool) -> int:
    """Line count of `render_lane` output, computed without rendering."""
    if lane.collapsed:
        return 1
    h = card_height(compact)
    return 1 + max(len(lane.visible(c)) * h + (1 if hidden_count(lane, c) else 0) for c in range(len(COLUMNS)))


def _column(lane: LaneModel, c: int, width: int, compact: bool, sel_row: int | None,
            roles: dict[str, Style]) -> list[Text]:
    out: list[Text] = []
    for r, card in enumerate(lane.visible(c)):
        build = _compact if compact else _postit
        out += build(card, width, r == sel_row, Style(bold=True, reverse=True) + roles.get("selected", Style()), roles)
    if (n := hidden_count(lane, c)):
        more = _row(f"+{n} more (↓ to expand)", width, None, roles.get("muted", Style()))
        more.stylize(Style(meta={"more": True}))
        out.append(more)
    return out


def render_lane(lane: LaneModel, sel: tuple[int, int] | None, width: int, compact: bool,
                roles: dict[str, Style] | None = None) -> Text:
    p = lane.project
    n = sum(lane.counts)
    mark = "» " if sel and sel[1] < 0 else ""
    key = sanitize(p.key)
    head, tail = f"{'▸' if lane.collapsed else '▾'} {mark}{key}  ", f" ({n})"
    room = min(width - cell_len(head) - cell_len(tail), NAME_MAX)
    name = fit(sanitize(p.name), room).rstrip() if room > 0 else ""
    # exactly one line: `lane_height` (placeholders, culling, reveal) assumes it
    roles = roles or {}
    pad = max(width - cell_len(head + name + tail), 0)
    band = roles.get("band", Style())
    text = Text(fit(head + name + " " * pad + tail, width))
    text.stylize(Style(bold=True) + roles.get("lane-header", Style()) + band, 0, len(text))  # header line only
    text.stylize(Style(meta={"header": True}))
    k0 = 2 + len(mark)
    text.stylize(Style(bold=False), k0 + len(key), len(text))
    text.stylize(roles.get("muted", Style()), len(head + name), len(text))  # the count
    if (link := click_style(p.key, PROJECT_RE)):
        text.stylize(link + roles.get("link", Style()), k0, k0 + len(key))
        text.stylize(link, k0 + len(key) + 2, k0 + len(key) + 2 + len(name))
    if lane.collapsed:
        return text
    cw = col_width(width)
    cols = [_column(lane, c, cw, compact, sel[1] if sel and sel[0] == c else None, roles)
            for c in range(len(COLUMNS))]
    for y in range(max(map(len, cols), default=0)):
        text.append("\n")
        for c, col in enumerate(cols):
            if c:
                text.append(SEP, style=_sep_style(roles))
            text.append_text(col[y] if y < len(col) else Text(" " * cw))
    return text


class Lane(RefLinks, Static):
    """One project row. Re-renders only when (signature, selection, width) changes, and only
    while near the viewport; otherwise it is an empty placeholder of the right height."""

    def __init__(self, project_key: str):
        # untrusted key: only a validated one may become a widget id (else BadIdentifier)
        super().__init__("", id=f"lane-{project_key}" if PROJECT_RE.fullmatch(project_key) else None, markup=False)
        self.lane: LaneModel | None = None
        self.text = Text("")
        self._key: tuple | None = None
        self._height = -1

    def update_model(self, lane: LaneModel, selection_row: tuple[int, int] | None,
                     width: int, compact: bool = False, visible: bool = True) -> None:
        key = (lane.signature(), selection_row, width, compact)
        self.lane = lane
        if key == self._key:
            return
        height = lane_height(lane, compact)
        if visible:
            self._key = key
            self.text = render_lane(lane, selection_row, width, compact, self._roles())
        elif self._key is None and height == self._height:
            return  # already an up-to-date placeholder
        else:
            self._key, self.text = None, Text("")
        if height != self._height:
            self._height = height
            self.styles.height = height
        self.update(self.text)

    def _roles(self) -> dict[str, Style]:
        return role_styles(self.app.get_css_variables())

    # Link colour lives on the key spans (see `_keyed`); the widget-level link style carries no
    # colour so summaries stay in the default foreground, and hover only adds an underline.
    @property
    def link_style(self) -> Style:
        return self.styles.link_style

    @property
    def link_style_hover(self) -> Style:
        return self.styles.link_style_hover

    def on_click(self, event: Click) -> None:
        """Non-primary buttons never follow links (only the right button opens the card menu);
        primary on a link span is handled by Textual's `@click` broker (Widget._on_click);
        anything else bubbles to the Board."""
        if event.button != 1:
            event.prevent_default()
            event.stop()
            if event.button == 3 and (iid := event.style.meta.get("card")):
                self.post_message(Board.ContextMenuRequested(iid, event.screen_x, event.screen_y))


class Board(VerticalScroll, can_focus=True):
    BINDINGS: ClassVar[list[Binding]] = [
        Binding("up,k", "move('up')", "Up", show=False),
        Binding("down,j", "move('down')", "Down", show=False),
        Binding("left,h", "move('left')", "Left", show=False),
        Binding("right,l", "move('right')", "Right", show=False),
        Binding("enter", "preview", "Preview", show=False),
        Binding("o", "open", "Open in Jira", show=False),
        Binding("m", "menu", "Card menu", show=False),
        Binding("z", "toggle_lane", "Collapse lane", show=False),
        Binding("v", "toggle_compact", "Compact", show=False),
        Binding("R", "refresh_board", "Refresh", show=False),
    ]
    DEFAULT_CSS = """
    Board { height: 1fr; }
    Board > #board-header { dock: top; height: 1; background: $panel; text-style: bold; }
    Lane { height: auto; margin-bottom: 1; link-style: none; link-style-hover: underline; }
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
        self._filter_timer: Timer | None = None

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

    def watch_scroll_y(self, old_value: float, new_value: float) -> None:
        super().watch_scroll_y(old_value, new_value)
        if round(old_value) != round(new_value) and self.is_attached:
            self._sync_lanes()

    def set_filter(self, text: str) -> None:
        """Debounced filter (the header Input will call this)."""
        if self._filter_timer is not None:
            self._filter_timer.stop()
        self._filter_timer = self.set_timer(
            FILTER_DEBOUNCE, lambda: setattr(self, "view", replace(self.view, filter_text=text)))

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
        sep = _sep_style(role_styles(self.app.get_css_variables()))
        head = Text()
        for i, (name, n) in enumerate(zip(COLUMNS, counts, strict=True)):
            if i:
                head.append(SEP, style=sep)
            head.append(fit(f"{name}  {n}", cw))
        self._header.update(head)
        self._sync_lanes()
        self.call_after_refresh(self._reveal)

    def _sync_lanes(self) -> None:
        """Mount/remove/update lanes; only lanes within one screen of the viewport render."""
        w, compact = self._width, self.view.compact
        screen = self.scrollable_content_region.height or self.app.size.height
        lo, hi = self.scroll_y - screen, self.scroll_y + 2 * screen
        keys = [la.project.key for la in self._lanes]
        for k in [k for k in self._widgets if k not in keys]:
            self._widgets.pop(k).remove()
        y = 0
        for li, la in enumerate(self._lanes):
            k = la.project.key
            here = self.selection is not None and self.selection.lane == li
            sel = (self.selection.column, self.selection.row) if here else None
            h = lane_height(la, compact)
            visible = here or (y < hi and y + h > lo)
            y += h + 1  # Lane margin-bottom
            widget = self._widgets.get(k)
            if widget is None:
                widget = self._widgets[k] = Lane(k)
                nxt = next((self._widgets[x] for x in keys[li + 1:] if x in self._widgets), None)
                widget.update_model(la, sel, w, compact, visible)
                self.mount(widget, before=nxt) if nxt else self.mount(widget)
            else:
                widget.update_model(la, sel, w, compact, visible)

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

    def action_menu(self) -> None:
        """Keyboard equivalent of right-click (some terminals keep the right button)."""
        s, issue = self.selection, self.selected_issue()
        if s is None or issue is None:
            return
        widget = self._widgets.get(self._lanes[s.lane].project.key)
        x = y = 0
        if widget is not None and widget.is_mounted:
            x = widget.region.x + s.column * (col_width(self._width) + len(SEP))
            y = widget.region.y + 2 + s.row * card_height(self.view.compact)
        self.post_message(self.ContextMenuRequested(issue.id, x, y))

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

    def on_click(self, event: Click) -> None:
        """Primary click that no link consumed: select a card / collapsed header, expand '+N more'."""
        lane = event.widget
        if event.button != 1 or not isinstance(lane, Lane) or lane.lane is None:
            return
        meta = event.style.meta
        li = next((i for i, la in enumerate(self._lanes) if la.project.key == lane.lane.project.key), None)
        if li is None:
            return
        la = self._lanes[li]
        if (iid := meta.get("card")):
            if (sel := reselect(self._lanes, iid)):
                self._select(sel)
        elif meta.get("more"):
            self.view = replace(self.view, expanded=self.view.expanded | {la.project.key})
        elif meta.get("header") and la.collapsed:
            self._select(Selection(li, 0, -1))
