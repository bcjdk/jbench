"""Pure board layout model: issues + view state -> lanes/columns/cards and selection movement."""
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from jbench.models import Issue, Project
from jbench.store import PendingOp, StatusMark

COLUMNS = ("TO DO", "IN PROGRESS", "DONE · last 7 days")
VISIBLE_ROWS = 3
_COLUMN = {"new": 0, "indeterminate": 1, "done": 2, "unknown": 0}


def column_of(issue: Issue) -> int:
    return _COLUMN[issue.status_category]


@dataclass(frozen=True)
class CardModel:
    issue: Issue
    column: int
    flagged: bool
    child_of: str | None
    parent_label: str | None
    mark: StatusMark | None = None


@dataclass(frozen=True)
class LaneModel:
    project: Project
    collapsed: bool
    expanded: bool
    columns: tuple[tuple[CardModel, ...], ...]
    counts: tuple[int, int, int]
    pending: tuple[PendingOp, ...] = ()  # drawn first in TO DO; not counted

    def visible(self, column: int) -> tuple[CardModel, ...]:
        cards = self.columns[column]
        return cards if self.expanded else cards[:VISIBLE_ROWS]

    def signature(self) -> int:
        """Hash of everything drawn; hidden (undrawn) cards only count via `counts`."""
        return hash((
            self.project.key, self.project.name, self.collapsed, self.expanded, self.counts,
            tuple((p.op, p.state, p.key) for p in self.pending),
            tuple(
                tuple((c.issue.key, c.issue.summary, c.issue.status, c.issue.issue_type, c.issue.priority,
                       c.parent_label, c.flagged, c.child_of,
                       (c.mark.op, c.mark.state, c.mark.to_status, c.mark.status) if c.mark else None)
                      for c in self.visible(i))
                for i in range(len(self.columns))
            ),
        ))


@dataclass(frozen=True)
class ViewState:
    filter_text: str = ""
    collapsed: frozenset[str] = field(default_factory=frozenset)
    expanded: frozenset[str] = field(default_factory=frozenset)
    compact: bool = False


def _matches(i: Issue, needle: str) -> bool:
    return any(needle in s.casefold() for s in (i.key, i.summary, i.project.key, i.project.name))


def _label(i: Issue) -> str | None:
    if i.parent is None:
        return None
    if i.hierarchy_level == -1:
        return f"Sub-task of {i.parent.key}"
    return f"Under {i.parent.key}" if i.hierarchy_level == 0 else None


def _order(cards: list[Issue], compact: bool) -> list[tuple[Issue, str | None]]:
    cards = sorted(cards, key=lambda i: (-i.updated.timestamp(), i.key))
    if not compact:
        return [(i, None) for i in cards]
    present = {i.key for i in cards}
    kids: dict[str, list[Issue]] = {}
    roots = []
    for i in cards:
        if i.parent and i.parent.key in present and i.parent.key != i.key:
            kids.setdefault(i.parent.key, []).append(i)
        else:
            roots.append(i)
    out: list[tuple[Issue, str | None]] = []
    seen: set[str] = set()

    def walk(i: Issue, parent: str | None) -> None:
        if i.key in seen:
            return
        seen.add(i.key)
        out.append((i, parent))
        for k in kids.get(i.key, ()):
            walk(k, i.key)

    for r in roots:
        walk(r, None)
    for i in cards:  # parent cycles: never drop a card
        walk(i, None)
    return out


def build_lanes(issues: Iterable[Issue], view: ViewState, pending: Iterable[PendingOp] = (),
                names: Mapping[str, str] = {},
                marks: Mapping[str, StatusMark] = {}) -> list[LaneModel]:
    needle = view.filter_text.strip().casefold()
    by_project: dict[str, list[Issue]] = {}
    for i in issues:
        if not needle or _matches(i, needle):
            by_project.setdefault(i.project.key, []).append(i)
    ops: dict[str, list[PendingOp]] = {}
    for p in pending:  # ignore the filter: an unresolved create must stay visible
        ops.setdefault(p.project_key, []).append(p)
    lanes = []
    for pkey in sorted(by_project.keys() | ops.keys()):
        group = by_project.get(pkey, [])
        cols = []
        for c in range(len(COLUMNS)):
            ordered = _order([i for i in group if column_of(i) == c], view.compact)
            cols.append(tuple(
                CardModel(i, c, i.status_category == "unknown", parent, _label(i), marks.get(i.key))
                for i, parent in ordered))
        project = group[0].project if group else Project(id="", key=pkey, name=names.get(pkey, pkey))
        lanes.append(LaneModel(
            project, pkey in view.collapsed, pkey in view.expanded, tuple(cols),
            (len(cols[0]), len(cols[1]), len(cols[2])),
            tuple(ops.get(pkey, ()))))
    return lanes


def column_counts(lanes: Iterable[LaneModel]) -> tuple[int, int, int]:
    lanes = list(lanes)
    return (sum(la.counts[0] for la in lanes), sum(la.counts[1] for la in lanes),
            sum(la.counts[2] for la in lanes))


def hidden_count(lane: LaneModel, column: int) -> int:
    return len(lane.columns[column]) - len(lane.visible(column))


@dataclass(frozen=True)
class Selection:
    lane: int
    column: int
    row: int
    pending: int | None = None  # index of a pending row above the issue cards (TO DO)


def selected_issue(lanes: list[LaneModel], sel: Selection) -> Issue | None:
    if sel.pending is None and 0 <= sel.lane < len(lanes) and 0 <= sel.column < len(COLUMNS):
        cards = lanes[sel.lane].columns[sel.column]
        if 0 <= sel.row < len(cards):
            return cards[sel.row].issue
    return None


def rows(lane: LaneModel, column: int, visible: bool = False) -> int:
    """Selectable rows of a column: in TO DO the pending rows come first."""
    if lane.collapsed:
        return 0
    cards = lane.visible(column) if visible else lane.columns[column]
    return (len(lane.pending) if column == 0 else 0) + len(cards)


def row_index(lane: LaneModel, sel: Selection) -> int:
    """Drawn row of a selection within its column (pending rows included)."""
    if sel.pending is not None:
        return sel.pending
    return (len(lane.pending) if sel.column == 0 else 0) + sel.row


def at(j: int, lane: LaneModel, column: int, index: int) -> Selection:
    n = len(lane.pending) if column == 0 else 0
    return Selection(j, column, 0, pending=index) if index < n else Selection(j, column, index - n)


def _selectable(lane: LaneModel, column: int) -> bool:
    return rows(lane, column) > 0


def _header(j: int) -> Selection:
    return Selection(j, 0, -1)


def _enter(lane: LaneModel, j: int, col: int | None, last: bool) -> Selection | None:
    """Selection when stepping into lane j: its header if collapsed, else a row in `col`
    (or, for a header origin, the first non-empty column); None if nothing to land on."""
    if lane.collapsed:
        return _header(j)
    c = col if col is not None else next((c for c in range(len(COLUMNS)) if rows(lane, c)), None)
    if c is None or not rows(lane, c):
        return None
    return at(j, lane, c, max(rows(lane, c, visible=True) - 1, 0) if last else 0)


def move(lanes: list[LaneModel], sel: Selection, direction: str) -> Selection | None:
    """Next selection, or `sel` unchanged at an edge; None when there are no lanes.

    A collapsed lane is one position (its header, row -1). Pending rows sit above the TO DO
    cards. A returned row beyond the visible rows means the caller should mark the lane expanded.
    """
    if not lanes or not (0 <= sel.lane < len(lanes)):
        return None
    lane, col = sel.lane, sel.column
    la = lanes[lane]
    header = sel.row < 0 and sel.pending is None
    if direction in ("up", "down"):
        down = direction == "down"
        if not header:
            v, n = row_index(la, sel), rows(la, col)
            if down and v + 1 < n:
                return at(lane, la, col, v + 1)
            if not down and v > 0:
                return at(lane, la, col, min(v, n) - 1)
        for j in (range(lane + 1, len(lanes)) if down else range(lane - 1, -1, -1)):
            if (new := _enter(lanes[j], j, None if header else col, last=not down)):
                return new
        return sel
    if header:
        return sel
    v = row_index(la, sel)
    step = 1 if direction == "right" else -1
    for c in range(col + step, len(COLUMNS) if step > 0 else -1, step):
        if _selectable(la, c):
            return at(lane, la, c, min(v, max(rows(la, c, visible=True) - 1, 0)))
    return sel


def reselect(lanes: list[LaneModel], issue_id: str, fallback: Selection | None = None) -> Selection | None:
    """Locate `issue_id`; else clamp `fallback` to the nearest existing card; else None.

    The row may be >= VISIBLE_ROWS; the caller must then mark the lane expanded.
    """
    for li, lane in enumerate(lanes):
        for ci, cards in enumerate(lane.columns):
            for ri, card in enumerate(cards):
                if card.issue.id == issue_id:
                    return _header(li) if lane.collapsed else Selection(li, ci, ri)
    if fallback is None or not lanes:
        return None
    li = min(max(fallback.lane, 0), len(lanes) - 1)
    if lanes[li].collapsed:
        return _header(li)
    cols = [c for c in range(len(COLUMNS)) if lanes[li].columns[c]]
    if not cols:
        return None
    ci = min(cols, key=lambda c: abs(c - fallback.column))
    return Selection(li, ci, min(max(fallback.row, 0), len(lanes[li].columns[ci]) - 1))
