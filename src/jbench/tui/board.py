"""Text-rendered board: one `Lane` widget per project, each a single `rich.text.Text`."""
import shlex
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, ClassVar

from rich.cells import cell_len, chop_cells
from rich.style import Style
from rich.text import Text
from textual.await_remove import AwaitRemove
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.css.query import NoMatches
from textual.events import Click, Resize
from textual.geometry import Region
from textual.message import Message
from textual.reactive import reactive
from textual.timer import Timer
from textual.widgets import Input, Static

from jbench.errors import JbenchError
from jbench.links import (
    ISSUE_RE,
    PROJECT_RE,
    click_style,
    fit,
    is_ref,
    sanitize,
    visible,
)
from jbench.models import Issue
from jbench.outcome import ReconcileReport
from jbench.results import FieldList, WriteResult
from jbench.services.fields import FieldSpec
from jbench.store import BoardStore, PendingOp, StatusMark
from jbench.tui.board_model import (
    COLUMNS,
    VISIBLE_ROWS,
    CardModel,
    LaneModel,
    Selection,
    ViewState,
    at,
    build_lanes,
    column_counts,
    hidden_count,
    move,
    reselect,
    row_index,
    rows,
    selected_issue,
)
from jbench.tui.capture import BUSY_NOTE, HINT, UNKNOWN_NOTE, CaptureEditor
from jbench.tui.theme import role_styles
from jbench.tui.tui_ui import FieldsScreen, PromptScreen

if TYPE_CHECKING:
    from jbench.tui.console import Execution

FieldValues = dict[str, str | list[str]]


@dataclass(frozen=True)
class Snapshot:
    """A submitted draft as it was accepted: what the card gave up, kept until the create settles."""
    key: str  # the draft key (`lane:KEY` / `card:KEY`)
    where: str  # `DEMO` or `under DEMO-1`
    type: str | None  # the FieldList's type, if `tab` resolved one
    summary: str
    fields: FieldValues
    meta: FieldList | None


def _shown(lines: list[str]) -> str:
    """Untrusted lines as plain text: control and bidi characters escaped visibly, `\\n` kept."""
    out, escaped = [], False
    for line in lines:
        text, hit = visible(line)
        out.append(text)
        escaped = escaped or hit
    if escaped:
        out.append("(control characters shown escaped)")
    return "\n".join(out)


def describe(title: str, snap: Snapshot, ops: tuple[str, ...]) -> str:
    """What the user entered, for a console note and the `?` preview (one rendering)."""
    head = f"{title} — {snap.where}" + (f" · {snap.type}" if snap.type else "")
    if ops:
        head += " · op " + ", ".join(ops)
    lines = [head, f"summary: {snap.summary}"]
    specs = {f.field_id: f for f in snap.meta.fields} if snap.meta is not None else {}
    order = {fid: n for n, fid in enumerate(specs)}
    for fid in sorted(snap.fields, key=lambda f: order.get(f, len(order))):
        raw = snap.fields[fid]
        values = [raw] if isinstance(raw, str) else list(raw)
        spec = specs.get(fid)
        if spec is not None and spec.kind in ("option", "multi_option"):
            names = {o.id: o.name for o in spec.options}
            values = [names.get(x, x) for x in values]
        lines.append(f"{spec.name if spec is not None else fid}: {', '.join(values)}")
    return _shown(lines)


def describe_log(p: PendingOp, logged: dict[str, str] | None) -> str:
    """The `?` preview without a snapshot: the card's summary and the field ids of the `sent`
    line (never values). `logged` None: the log could not be read."""
    where = p.project_key + (f" under {p.parent_key}" if p.parent_key else "")
    lines = [f"From the action log — {where} · op {p.op}", f"summary: {p.summary}"]
    if logged is None:
        lines.append("(the action log could not be read)")
    elif logged.get("fields"):
        lines.append(f"fields: {logged['fields']}")
    return _shown(lines)


def _wire(spec: FieldSpec, raw: str | list[str]) -> str:
    """A field's raw form value as `--field` VALUE: options always by id, labels as typed."""
    if spec.kind == "option":
        return f"id:{raw}"
    if spec.kind == "multi_option":
        return ",".join(f"id:{i}" for i in ([raw] if isinstance(raw, str) else raw))
    return raw if isinstance(raw, str) else ",".join(raw)


SEP = " │ "
POSTIT_LINES = 4
CARD_MIN = 53  # capture card floor: border, padding and the 47-cell hint all fit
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


_COLUMN_STATUS = ("to do", "in progress", "done")  # a status named like its column needs no badge


def mark_badge(card: CardModel) -> tuple[str, str] | None:
    """(label, role) of the card's status mark (T8). The label never relies on colour."""
    m = card.mark
    if m is None:
        return None
    to = sanitize(m.to_status)
    if m.state == "sent":
        return f"◌ → {to}", "pending"
    if m.state == "unknown":
        return f"? → {to}", "uncertain"
    if m.state == "acked":
        return f"→ {to} unconfirmed", "uncertain"
    return f"≈ {sanitize(m.status or m.to_status)}", "muted"


def status_badge(card: CardModel) -> str | None:
    """The card's mark when it has one, else its real Jira status when that is not simply its
    column's name (e.g. `Review/QA` in IN PROGRESS). Flagged cards already show `⚠ status` on
    their bottom edge."""
    if (m := mark_badge(card)) is not None:
        return m[0]
    if card.flagged:
        return None
    s = sanitize(card.issue.status).strip()
    return s if s and s.casefold() != _COLUMN_STATUS[card.column] else None


def _badge_style(card: CardModel, roles: dict[str, Style]) -> Style | None:
    m = mark_badge(card)
    return roles.get(m[1]) if m else roles.get("status")


_MARK_HINTS = ("r reconcile · x dismiss", "r reconcile · x", "r · x")


def _bottom(card: CardModel, width: int = 0) -> str:
    i = card.issue
    if card.mark is not None and card.mark.state == "unknown":
        # the longest hint that fits, so the key and `r` stay readable on a narrow column
        return next((h for h in _MARK_HINTS if cell_len(h) <= width - 4), _MARK_HINTS[-1])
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
    head = ("» " if selected else "") + key
    top, badge_at = _edge("┌", head, "┐", width), None
    if badge := status_badge(card):
        prefix, room = f"┌─ {head} ", width - cell_len(head) - 9  # "┌─ " head " " ─ " " badge " ─┐"
        if room >= 3:
            b = fit(badge, min(cell_len(badge), room)).rstrip()
            fill = width - cell_len(prefix) - cell_len(b) - 4
            top, badge_at = prefix + "─" * fill + " " + b + " ─┐", (len(prefix) + fill + 1, len(b))
    style = sel if selected else Style()
    link = _issue_link(card.issue.key)
    k0 = 3 + 2 * selected
    bottom = _bottom(card, width)
    hint = card.mark is not None and card.mark.state == "unknown"  # `_bottom` shows the recovery hint
    parent = (card.issue.parent.key
              if card.parent_label and not card.flagged and not hint and card.issue.parent else None)
    plink = _issue_link(parent)
    last = _row(_edge("└", bottom, "┘", width), width, iid, style, ((3, 3 + len(bottom), plink),))
    if plink is not None and parent and not selected and (at := bottom.rfind(sanitize(parent))) >= 0:
        last.stylize(roles.get("link", Style()), 3 + at, 3 + at + len(sanitize(parent)))
    prio = card.issue.priority
    if not selected and not card.flagged and not card.parent_label and prio in _PRIORITY_ROLE:
        at = 3 + len(sanitize(card.issue.issue_type)) + 3
        last.stylize(roles.get(_PRIORITY_ROLE[prio], Style()), at, at + len(sanitize(prio)))
    top_spans: tuple[Span, ...] = ((k0, k0 + len(key), _keyed(link, roles, selected)),)
    if badge_at and not selected:
        top_spans += ((badge_at[0], badge_at[0] + badge_at[1], _badge_style(card, roles)),)
    return [
        _row(top, width, iid, style, top_spans),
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
    head = cell_len("".join(t for t, _ in parts))
    parts += [(" ", None), (sanitize(i.summary), link)]
    left = "".join(t for t, _ in parts)
    badge, b = status_badge(card), ""
    if badge and (room := min(cell_len(badge), width // 3)) >= 3 and width - room - 2 > head + 1:
        b = fit(badge, room).rstrip()
        left = fit(left, width - cell_len(b) - 2)  # the summary gives way, never the key
    spans, pos = [], 0
    for text, style in parts:
        spans.append((pos, min(pos + len(text), len(left)), style))
        pos += len(text)
    if b:
        spans.append((len(left) + 2, len(left) + 2 + len(b), None if selected else _badge_style(card, roles)))
        left += "  " + b
    return [_row(left, width, i.id, sel if selected else Style(), tuple(spans))]


# state -> (role, label, recovery hint); the text markers carry the meaning without colour
_PENDING = {
    "sent": ("pending", "◌ creating…", ""),
    "unknown": ("uncertain", "? outcome unknown", "r reconcile · x dismiss"),
    "acked": ("uncertain", "acked {key}", "r retry"),
    "acked-inaccessible": ("muted", "✓ {key} created, not viewable", "x dismiss"),
}


def _pending(p: PendingOp, width: int, compact: bool, selected: bool, sel: Style,
             roles: dict[str, Style]) -> list[Text]:
    """A pending create: never a Jira issue, so no card meta and no issue link."""
    role, label, hint = _PENDING.get(p.state, ("uncertain", "? " + p.state, "x dismiss"))
    label = ("» " if selected else "") + label.format(key=sanitize(p.key or "?"))
    summary = sanitize(p.summary)
    style = sel if selected else Style()
    meta = Style(meta={"pending": p.op})
    if compact:
        rows_ = [Text(fit(f"{label}{' · ' + hint if hint else ''}  {summary}", width), style=style)]
        if not selected:
            rows_[0].stylize(roles.get(role, Style()), 0, len(label))
    else:
        inner = width - 4
        chunks = wrap_cells(summary, inner) or [""]
        if len(chunks) > 2:
            chunks = [chunks[0], fit(" ".join(chunks[1:]), inner)]
        chunks += [""] * (2 - len(chunks))
        bottom = hint or (f"under {sanitize(p.parent_key)}" if p.parent_key else "")
        rows_ = [Text(fit(_edge("┌", label, "┐", width), width), style=style),
                 *[Text(fit(f"│ {fit(c, inner)} │", width), style=style) for c in chunks],
                 Text(fit(_edge("└", bottom, "┘", width), width), style=style)]
        if not selected:
            rows_[0].stylize(roles.get(role, Style()), 3, 3 + len(label))
    for t in rows_:
        t.stylize(meta)
    return rows_


def card_height(compact: bool) -> int:
    return 1 if compact else POSTIT_LINES


def lane_height(lane: LaneModel, compact: bool) -> int:
    """Line count of `render_lane` output, computed without rendering."""
    if lane.collapsed:
        return 1
    h = card_height(compact)
    return 1 + max(rows(lane, c, visible=True) * h + (1 if hidden_count(lane, c) else 0)
                   for c in range(len(COLUMNS)))


def _column(lane: LaneModel, c: int, width: int, compact: bool, sel_row: int | None,
            roles: dict[str, Style], sel_pending: int | None = None) -> list[Text]:
    out: list[Text] = []
    sel = Style(bold=True, reverse=True) + roles.get("selected", Style())
    for r, p in enumerate(lane.pending if c == 0 else ()):
        out += _pending(p, width, compact, r == sel_pending, sel, roles)
    for r, card in enumerate(lane.visible(c)):
        build = _compact if compact else _postit
        out += build(card, width, r == sel_row, sel, roles)
    if (n := hidden_count(lane, c)):
        more = _row(f"+{n} more (↓ to expand)", width, None, roles.get("muted", Style()))
        more.stylize(Style(meta={"more": True}))
        out.append(more)
    return out


def render_lane(lane: LaneModel, sel: tuple[int, int, int | None] | tuple[int, int] | None,
                width: int, compact: bool, roles: dict[str, Style] | None = None) -> Text:
    p = lane.project
    n = sum(lane.counts)
    mark = "» " if sel and sel[1] < 0 and (len(sel) < 3 or sel[2] is None) else ""
    key = sanitize(p.key)
    head, tail = f"{'▸' if lane.collapsed else '▾'} {mark}{key}  ", f" ({n}) [+]"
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
    if (link := click_style(p.key, PROJECT_RE)):  # by key: a pending-only lane has no project id
        text.stylize(link + roles.get("link", Style()), k0, k0 + len(key))
        text.stylize(link, k0 + len(key) + 2, k0 + len(key) + 2 + len(name))
        if (plus := text.plain.rfind("[+]")) >= 0:  # same as `n` in this lane
            text.stylize(Style(meta={"new": p.key}) + roles.get("link", Style()), plus, plus + 3)
    if lane.collapsed:
        return text
    cw = col_width(width)
    sel_pending = sel[2] if sel and len(sel) > 2 else None
    cols = [_column(lane, c, cw, compact,
                    sel[1] if sel and sel[0] == c and sel_pending is None else None, roles,
                    sel_pending if sel and sel[0] == c else None)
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

    def update_model(self, lane: LaneModel, selection_row: tuple[int, int, int | None] | None,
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
        Binding("n", "new_task", "New task in lane", show=False),
        Binding("N", "new_child", "New child of card", show=False),
        Binding("s", "status", "Change status", show=False),
        Binding("r", "recover", "Reconcile pending/marked card", show=False),
        Binding("x", "dismiss", "Dismiss pending/marked card", show=False),
    ]
    DEFAULT_CSS = """
    Board { height: 1fr; layers: default capture; }
    Board > #board-header { dock: top; height: 1; background: $panel; text-style: bold; }
    Lane { height: auto; margin-bottom: 1; link-style: none; link-style-hover: underline; }
    """
    view: reactive[ViewState] = reactive(ViewState(), init=False)

    class PreviewRequested(Message):
        def __init__(self, issue_id: str):
            super().__init__()
            self.issue_id = issue_id

    class PendingPreviewRequested(Message):
        def __init__(self, op: str):
            super().__init__()
            self.op = op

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
        # Capture (§3.6): session-only drafts keyed `lane:KEY` / `card:KEY`; lines this board
        # started.
        self.drafts: dict[str, str] = {}
        # Accepted creates (execution id -> the execution and the draft it took), until they settle;
        # `_kept`: snapshots of creates whose outcome is uncertain, by operation id.
        self._submitted: dict[int, tuple[Execution, Snapshot]] = {}
        self._kept: dict[str, Snapshot] = {}
        self._dismissed: set[str] = set()  # `?` cards hidden with `x` (op ids)
        self._early: dict[str, ReconcileReport] = {}  # reconcile results that beat the outcome
        self._removals: list[AwaitRemove] = []  # a closed editor leaves the DOM a moment later
        # `tab` (slice 4b): optional fields added to a draft (field id -> raw value as the form
        # gives it, option ids), the FieldList they were picked from, and `fields` lines in flight.
        self.draft_fields: dict[str, FieldValues] = {}
        self.draft_meta: dict[str, FieldList] = {}
        self._fields_inflight: dict[str, str] = {}
        self._info: Static | None = None
        self._editor: CaptureEditor | None = None
        self.run_line: Callable[[str], Execution | None] = lambda line: None  # set by the app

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

    def selected_pending(self) -> PendingOp | None:
        s = self.selection
        if s is None or s.pending is None or s.lane >= len(self._lanes):
            return None
        ops = self._lanes[s.lane].pending
        return ops[s.pending] if s.pending < len(ops) else None

    # -- model/selection ---------------------------------------------------------------
    def _first_selectable(self) -> Selection | None:
        for li, la in enumerate(self._lanes):
            if la.collapsed:
                return Selection(li, 0, -1)
            for c in range(len(COLUMNS)):
                if rows(la, c):
                    return at(li, la, c, 0)
        return None

    def _rebuild(self) -> None:
        old = self.selected_issue()
        old_op = self.selected_pending()
        fallback = self.selection
        view = self.view
        for _ in range(2):
            lanes = build_lanes(self.store.issues(), view, self.store.pending(), marks=self.store.marks())
            sel = next((Selection(li, 0, 0, pending=pi) for li, la in enumerate(lanes)
                        if old_op and not la.collapsed
                        for pi, p in enumerate(la.pending) if p.op == old_op.op), None)
            if sel is None and fallback:
                sel = reselect(lanes, old.id if old else "", replace(fallback, pending=None))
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
        self.call_after_refresh(self._place_editor)
        self.call_after_refresh(self._width_settled)

    def _width_settled(self) -> None:
        """A scrollbar that appears (or goes) after a draw changes the content width without a
        Resize; lanes must render at the width they actually get, or `[+]` wraps off the header."""
        if self.is_attached and (w := self.scrollable_content_region.width) and w != self._width:
            self._draw()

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
            sel = (self.selection.column, self.selection.row, self.selection.pending) if here else None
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
        header = s.row < 0 and s.pending is None
        h = 1 if header else card_height(self.view.compact)
        y = widget.virtual_region.y + (0 if header else 1 + row_index(self._lanes[s.lane], s) * h)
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
        elif (p := self.selected_pending()) is not None:
            self.post_message(self.PendingPreviewRequested(p.op))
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
            y = widget.region.y + 2 + row_index(self._lanes[s.lane], s) * card_height(self.view.compact)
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
        if (key := meta.get("new")):
            self._open_lane(key)
        elif (iid := meta.get("card")):
            if (sel := reselect(self._lanes, iid)):
                self._select(sel)
        elif (op := meta.get("pending")):
            pi = next((i for i, p in enumerate(la.pending) if p.op == op), None)
            if pi is not None:
                self._select(Selection(li, 0, 0, pending=pi))
        elif meta.get("more"):
            self.view = replace(self.view, expanded=self.view.expanded | {la.project.key})
        elif meta.get("header") and la.collapsed:
            self._select(Selection(li, 0, -1))

    # -- capture (§3.6) ----------------------------------------------------------------
    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        # Typing in the editor never triggers board keys (it is a descendant of the board).
        return not isinstance(self.app.focused, CaptureEditor)

    def _issue_by_key(self, key: str) -> Issue | None:
        return next((i for i in self.store.issues() if i.key == key), None)

    def _title(self, draft_key: str) -> str:
        """Destination preview computed locally; the resolved type shows in the result."""
        kind, ref = draft_key.split(":", 1)
        if kind == "card":
            level = (i.hierarchy_level if (i := self._issue_by_key(ref)) else None) or 0
            what = "Task under epic" if level == 1 else "Child of" if level > 1 else "Sub-task of"
            return f"NEW · {what} {ref}"
        name = next((sanitize(la.project.name) for la in self._lanes if la.project.key == ref), ref)
        return f"NEW · Task in {ref}" + (f" {name}" if name != ref else "")

    def _open(self, draft_key: str) -> None:
        kind, ref = draft_key.split(":", 1)
        lane_key = ref if kind == "lane" else (
            i.project.key if (i := self._issue_by_key(ref)) else ref.rsplit("-", 1)[0])
        self.close_editor(focus=False)
        if lane_key in self.view.collapsed:
            self.view = replace(self.view, collapsed=self.view.collapsed - {lane_key})
        self._editor = ed = CaptureEditor(draft_key, lane_key, self._title(draft_key),
                                          self.drafts.get(draft_key, ""))
        self._subtitle(ed)
        self.mount(ed)
        self._sync_info()
        self._place_editor()
        self.call_after_refresh(self._place_editor, True)
        ed.focus()

    def _subtitle(self, ed: CaptureEditor) -> None:
        """Warn (never block) when this text already has a create with an unknown outcome."""
        text = ed.value.strip()
        dup = text and any(p.state == "unknown" and p.summary.strip() == text
                           and self._draft_key(p) == ed.draft_key for p in self.store.pending())
        ed.border_subtitle = UNKNOWN_NOTE if dup else HINT

    def on_input_changed(self, event: Input.Changed) -> None:
        if isinstance(event.input, CaptureEditor):
            self._subtitle(event.input)

    def _open_lane(self, key: str) -> None:
        if PROJECT_RE.fullmatch(key):
            self._open(f"lane:{key}")

    def _place_editor(self, reveal: bool = False) -> None:
        """Overlay row under the lane header, over the top of the TO DO column."""
        ed = self._editor
        if ed is None or not ed.is_attached:
            return
        lane = self._widgets.get(ed.lane_key)
        y = lane.virtual_region.y + 1 if lane is not None and lane.is_mounted else 0
        ed.styles.offset = (0, y)
        width = min(self._width, max(col_width(self._width), CARD_MIN))
        ed.styles.width = width
        if (info := self._info) is not None and info.is_attached:
            ed.styles.height, ed.styles.padding = 4, (0, 2, 1, 2)
            # inside the border (1) and padding (2), where the summary text starts
            info.styles.offset, info.styles.width = (3, y + 2), max(width - 6, 1)
            info.update(Text(fit(self.card_line(ed.draft_key), max(width - 6, 1)).rstrip()))
        else:
            ed.styles.height, ed.styles.padding = 3, (0, 2)
        if reveal:  # only on open: a store update must not fight the user's scrolling
            self.scroll_to_region(Region(0, y, 1, 3), animate=False, immediate=False)

    def close_editor(self, focus: bool = True, keep: bool = True) -> None:
        """Close and keep the text as the draft for its lane/card (empty text: no draft);
        `keep=False` closes without storing the text (a submit: the text left with the line)."""
        ed, self._editor = self._editor, None
        if ed is None:
            return
        if self._info is not None:
            self._removals.append(self._info.remove())
            self._info = None
        if keep and ed.value:
            self.drafts[ed.draft_key] = ed.value
        else:
            self.drafts.pop(ed.draft_key, None)
        if focus:
            self.focus()
        self._removals.append(ed.remove())

    def on_capture_editor_closed(self, message: CaptureEditor.Closed) -> None:
        message.stop()
        self.close_editor()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        ed = event.input
        if not isinstance(ed, CaptureEditor):
            return
        event.stop()
        text = ed.value
        if not text.strip():
            return
        key = ed.draft_key
        line = shlex.join(self._command(key, text))
        meta = self.draft_meta.get(key)
        execution = self.run_line(line)
        if execution is None:
            ed.border_subtitle = BUSY_NOTE  # text, fields and focus stay in the editor
            return
        # Accepted: the draft leaves the card with the line. Nothing on the card can be mistaken
        # for it afterwards, whatever the outcome; `write_done` settles from this snapshot.
        _, ref = key.split(":", 1)
        snapshot = Snapshot(key, ref if key.startswith("lane:") else f"under {ref}",
                            meta.type if meta is not None else None, text,
                            dict(self.draft_fields.get(key, {})), meta)
        self._submitted[execution.id] = (execution, snapshot)
        self.drafts.pop(key, None)
        self.draft_fields.pop(key, None)
        self.draft_meta.pop(key, None)
        self.close_editor(keep=False)

    def _card_empty(self, key: str) -> bool:
        """Nothing on the card for `key`: no text, fields, type, `fields` request or open editor."""
        return not (self.drafts.get(key) or key in self.draft_fields or key in self.draft_meta
                    or key in self._fields_inflight.values()
                    or (self._editor is not None and self._editor.draft_key == key))

    def _returned(self, snapshot: Snapshot, ops: tuple[str, ...]) -> None:
        """A not-created submission whose card is no longer empty: shown in the console."""
        self._note("not restored — this card has a newer draft", snapshot, ops)

    def _settle_uncertain(self, op: str, snapshot: Snapshot) -> None:
        """An unknown outcome: keep the snapshot, unless a reconcile already settled `op` (its
        buffered result is consumed here, once). A card dismissed meanwhile gets its note now."""
        keep = True
        if (early := self._early.pop(op, None)) is not None:
            keep = self._apply_reconcile(op, early, snapshot)
        if not keep:
            return
        self._kept[op] = snapshot
        if op in self._dismissed:
            self._note("what you entered", snapshot, (op,))

    def _note(self, title: str, snap: Snapshot, ops: tuple[str, ...]) -> None:
        """What the user entered, in the console scrollback only (never history, log or cache).
        Plain `Text`; control and bidi characters shown escaped. Not gated by `echo_commands`."""
        try:
            self.app.query_one("#console").log_line(Text(describe(title, snap, ops)))
        except NoMatches:
            pass

    def entered_text(self, op: str) -> Text | None:
        """The `?` preview body for `op` when this session kept its snapshot, else None."""
        snap = self._kept.get(op)
        return Text(describe("What you entered (this session)", snap, (op,))) if snap else None

    def _apply_reconcile(self, op: str, rep: ReconcileReport, snap: Snapshot) -> bool:
        """The design's reconcile table for one snapshot; True: keep it. Notes name the operation(s)."""
        kind = rep.kind
        both = (op, rep.new_op) if rep.new_op else (op,)
        if kind in (None, "unresolved", "again_not_sent"):
            return True
        if kind == "again_created":
            self._note(f"not carried over automatically to {rep.new_key}", snap, both)
        elif kind == "again_uncertain":
            self._note(f"not carried over automatically (replacement {rep.new_op}: outcome unknown)",
                       snap, both)
        elif kind == "again_rejected":
            self._note("the replacement was rejected; nothing was created by that attempt — "
                       "what you entered", snap, both)
        elif kind == "already_failed":
            self._note("what you entered", snap, (op,))
        return False  # found, already_created: nothing to show

    def _on_reconcile(self, rep: ReconcileReport) -> None:
        """A finished reconcile of `rep.op` (typed or board): settle its kept snapshot, or, while
        the create that made it has not been delivered yet, remember the result for then."""
        op = rep.op
        if (snap := self._kept.get(op)) is not None:
            if not self._apply_reconcile(op, rep, snap):
                del self._kept[op]
        elif any(op in ex.report.create.attempts for ex, _ in self._submitted.values()
                 if ex.report.create is not None):
            old = self._early.get(op)
            if old is None or old.kind in (None, "unresolved", "again_not_sent"):
                self._early[op] = rep  # a buffered drop is final; a keep is replaceable

    def _command(self, key: str, text: str) -> list[str]:
        """The console line for a draft: today's `add`/`sub` unless `tab` resolved a FieldList."""
        kind, ref = key.split(":", 1)
        argv = ["add", "-p", ref] if kind == "lane" else ["sub", ref]
        if (meta := self.draft_meta.get(key)) is not None:
            argv += ["--type", meta.type]
            have = self.draft_fields.get(key, {})
            for spec in meta.fields:  # createmeta order, whatever the order they were added in
                if spec.field_id in have:
                    argv += ["--field", f"{spec.field_id}={_wire(spec, have[spec.field_id])}"]
        # `--`: a summary starting with `-` is never an option
        return [*argv, "--", text]

    def write_done(self, execution: "Execution", result: WriteResult | None,
                   error: JbenchError | None) -> None:
        """Console callback for every finished add/sub/reconcile run. Only a create this board
        submitted settles here, once, from its own execution's report (never from the draft that
        is on the card now); a reconcile run (typed or not) settles the kept snapshot of its operation."""
        got = self._submitted.pop(execution.id, None)
        if not self.is_attached:
            return
        if (rec := execution.report.reconcile) is not None:
            self._on_reconcile(rec)
        if got is None:
            return
        snapshot = got[1]
        created = execution.report.create
        if created is None:  # cancelled before it started, or refused before any capture
            # A returned WriteResult proves an issue exists: restoring the draft would invite a
            # duplicate in Jira. Only a missing report with no result is `not_created`.
            kind = "created" if (result is not None and error is None) else "not_created"
        else:
            kind = created.kind
        if kind == "created":
            return
        if kind == "uncertain":
            assert created is not None and created.op is not None
            self._settle_uncertain(created.op, snapshot)
            return
        key = snapshot.key
        if not self._card_empty(key):  # never overwrite what the user has on the card now
            self._returned(snapshot, tuple(created.attempts) if created else ())
            return
        self.drafts[key] = snapshot.summary
        if snapshot.fields:
            self.draft_fields[key] = dict(snapshot.fields)
        if snapshot.meta is not None:
            self.draft_meta[key] = snapshot.meta
        self.call_later(self._reopen, key)

    async def _reopen(self, key: str) -> None:
        """Show a restored draft again, once an editor closed a moment ago has left the DOM (the
        widget ids are unique). Only where the user already is: never pull focus out of the
        console, the filter or a hidden board (keystrokes would land in an invisible editor)."""
        removals, self._removals = self._removals, []
        for removal in removals:
            await removal
        if not self.is_attached:
            return
        if self._editor is None and self.display and self.app.focused in (None, self):
            self._open(key)
        else:
            kind, ref = key.split(":", 1)
            self.notify(f"{ref}: create failed — draft kept, press {'n' if kind == 'lane' else 'N'} "
                        "to edit", severity="warning")

    # -- optional fields (slice 4b) ----------------------------------------------------
    def card_line(self, key: str) -> str:
        """`Task · + Description, Priority` (names sanitized; just the type once all are removed)."""
        meta = self.draft_meta.get(key)
        if meta is None:
            return ""
        have = self.draft_fields.get(key, {})
        names = [sanitize(s.name) for s in meta.fields if s.field_id in have]
        return sanitize(meta.type) + (" · + " + ", ".join(names) if names else "")

    def _sync_info(self) -> None:
        """Mount or drop the card's `type · + fields` row to match the open draft."""
        ed = self._editor
        want = ed is not None and ed.draft_key in self.draft_meta
        if want and self._info is None:
            self._info = Static("", id="capture-info", markup=False)
            self._info.styles.layer = "capture"
            self._info.styles.position = "absolute"
            self._info.styles.height = 1
            self._info.styles.background = self.app.get_css_variables().get("surface", "black")
            self.mount(self._info)
        elif not want and self._info is not None:
            self._info.remove()
            self._info = None
        self.call_after_refresh(self._place_editor)

    def on_capture_editor_fields_requested(self, message: CaptureEditor.FieldsRequested) -> None:
        message.stop()
        ed, key = self._editor, message.draft_key
        if ed is None or ed.draft_key != key:
            return
        kind, ref = key.split(":", 1)
        argv = ["fields", "-p", ref] if kind == "lane" else ["fields", "--parent", ref]
        if (meta := self.draft_meta.get(key)) is not None:
            argv += ["--type", meta.type]
        line = shlex.join(argv)
        if not self.run_line(line):
            ed.border_subtitle = BUSY_NOTE
            return
        self._fields_inflight[line] = key

    def fields_done(self, line: str, result: FieldList | None, error: JbenchError | None) -> None:
        """Console callback for every finished `fields` line; only ours matter."""
        key = self._fields_inflight.pop(line, None)
        ed = self._editor
        if key is None or not self.is_attached or ed is None or ed.draft_key != key:
            return
        if result is None:
            # Text, not str: a Jira message in a border title is parsed as markup
            ed.border_subtitle = Text(sanitize(error.message if error else "fields unavailable"))  # type: ignore[assignment]
            return
        if (old := self.draft_meta.get(key)) is not None and old.type != result.type:
            self.draft_fields.pop(key, None)  # values were picked for another type
        self.draft_meta[key] = result
        have = self.draft_fields.get(key)
        if have is not None:  # a field Jira stopped offering cannot be sent
            for fid in [f for f in have if f not in {s.field_id for s in result.fields}]:
                del have[fid]
        self._sync_info()
        self._picker(key)

    def _picker(self, key: str) -> None:
        meta = self.draft_meta[key]
        specs = [s for s in meta.fields if not s.required]
        have = self.draft_fields.get(key, {})
        names = [sanitize(s.name) + (" (added)" if s.field_id in have else "") for s in specs]
        if not specs:
            if self._editor is not None:
                self._editor.border_subtitle = "no optional fields for this type"
            return

        def picked(i: int | None) -> None:
            if i is None:
                self._back_to_editor(key)
            elif specs[i].field_id in self.draft_fields.get(key, {}):
                self.app.push_screen(PromptScreen(sanitize(specs[i].name), ["Edit", "Remove"]),
                                     lambda n: self._edit_or_remove(key, specs[i], n))
            else:
                self._form(key, specs[i])

        title = f"Add a field — {sanitize(meta.project)} · {sanitize(meta.type)}"
        self.app.push_screen(PromptScreen(title, names), picked)

    def _edit_or_remove(self, key: str, spec: FieldSpec, choice: int | None) -> None:
        if choice == 0:
            self._form(key, spec)
            return
        if choice == 1:
            self.draft_fields.get(key, {}).pop(spec.field_id, None)
            self._sync_info()
        self._back_to_editor(key)

    def _form(self, key: str, spec: FieldSpec) -> None:
        values = dict(self.draft_fields.get(key, {}))

        def done(got: tuple[bool, dict] | None) -> None:
            if got is not None and got[0] and key in self.draft_meta:
                self.draft_fields.setdefault(key, {})[spec.field_id] = got[1][spec.field_id]
                self._sync_info()
            self._back_to_editor(key)

        self.app.push_screen(FieldsScreen(sanitize(spec.name), [spec], values, heading="optional field"), done)

    def _back_to_editor(self, key: str) -> None:
        if self._editor is not None and self._editor.draft_key == key:
            self._editor.focus()

    def action_new_task(self) -> None:
        if self.selection is not None and self.selection.lane < len(self._lanes):
            self._open_lane(self._lanes[self.selection.lane].project.key)

    def action_new_child(self) -> None:
        self._new_child(self.selected_issue())

    def _new_child(self, issue: Issue | None) -> None:
        if issue is None or not ISSUE_RE.fullmatch(issue.key):
            return
        if issue.hierarchy_level == -1:
            self.notify("sub-tasks cannot have children", severity="warning")
            return
        self._open(f"card:{issue.key}")

    def action_status(self) -> None:
        if self.selected_pending() is not None:
            self.notify("not created yet", severity="warning")
            return
        self._status(self.selected_issue())

    def _status(self, issue: Issue | None) -> None:
        """Run the console's `status KEY` (the picker comes from Jira's transitions)."""
        if issue is None or not ISSUE_RE.fullmatch(issue.key):
            return
        if not self.run_line(shlex.join(["status", issue.key])):
            self.notify(BUSY_NOTE, severity="warning")

    def request_status(self, issue_id: str) -> None:
        """Card menu: `Change status…` on the clicked card."""
        self._status(self.store.get(issue_id))

    def request_child(self, issue_id: str) -> None:
        """Card menu: `New subtask…` on the clicked card (same as `N`)."""
        self._new_child(self.store.get(issue_id))

    @staticmethod
    def _draft_key(p: PendingOp) -> str:
        return f"card:{p.parent_key}" if p.parent_key else f"lane:{p.project_key}"

    def _selected_mark(self) -> StatusMark | None:
        i = self.selected_issue() if self.selected_pending() is None else None
        return self.store.marks().get(i.key) if i is not None else None

    def action_recover(self) -> None:
        if (m := self._selected_mark()) is not None:
            if m.state in ("unknown", "acked"):
                if not self.run_line(shlex.join(["reconcile", m.op])):
                    self.notify(BUSY_NOTE, severity="warning")
            elif m.state == "sent":
                self.notify("still changing — wait for the outcome", severity="information")
            return
        p = self.selected_pending()
        if p is None:
            return
        if p.state in ("unknown", "acked"):
            if not self.run_line(shlex.join(["reconcile", p.op])):
                self.notify(BUSY_NOTE, severity="warning")
        elif p.state == "sent":
            self.notify("still creating — wait for the outcome", severity="information")

    def action_dismiss(self) -> None:
        """Hide the card's pending state or mark; the operation stays in the action log and
        `log pending`."""
        if (m := self._selected_mark()) is not None:
            if m.state != "sent":
                self.store.drop_mark(m.key)
            return
        p = self.selected_pending()
        if p is not None and p.state != "sent":
            if (snap := self._kept.get(p.op)) is not None:
                self._note("what you entered", snap, (p.op,))  # before the card goes
            self._dismissed.add(p.op)  # an outcome still to come prints it then
            self.store.drop_pending(p.op)
