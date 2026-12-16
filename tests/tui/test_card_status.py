"""A card whose Jira status is not its column's own name shows that status top right."""
from rich.style import Style

from jbench.tui.board import _compact, _postit, status_badge
from jbench.tui.board_model import CardModel
from jbench.tui.theme import DEFAULTS, ROLES
from tests.tui.test_board_render import iss

ROLES_STYLES = {"status": Style(color="cyan"), "link": Style(color="blue")}


def card(status, cat="indeterminate", column=1, flagged=False, **kw):
    return CardModel(iss(7, cat=cat, status=status, **kw), column, flagged, None, None)


def test_badge_only_when_status_differs_from_column_name():
    assert status_badge(card("Review/QA")) == "Review/QA"
    assert status_badge(card("In Progress")) is None
    assert status_badge(card("in progress ")) is None  # case and outer spaces ignored
    assert status_badge(card("To Do", cat="new", column=0)) is None
    assert status_badge(card("Backlog", cat="new", column=0)) == "Backlog"
    assert status_badge(card("Done", cat="done", column=2)) is None
    assert status_badge(card("Closed", cat="done", column=2)) == "Closed"
    assert status_badge(card("Weird", cat="unknown", column=0, flagged=True)) is None  # ⚠ shows it


def test_badge_is_sanitized():
    b = status_badge(card("Re\x1b[31mview\x07"))
    assert b is not None and "\x1b" not in b and "\x07" not in b


def test_postit_top_edge_has_key_left_and_status_right_in_its_own_colour():
    top = _postit(card("Review/QA"), 34, False, Style(), ROLES_STYLES)[0]
    assert top.plain.startswith("┌─ DEMO-7 ") and top.plain.endswith(" Review/QA ─┐")
    assert len(top.plain) == 34
    at = top.plain.index("Review/QA")
    assert any(s.style == ROLES_STYLES["status"] and s.start == at and s.end == at + 9 for s in top.spans)


def test_postit_without_badge_is_unchanged():
    top = _postit(card("In Progress"), 34, False, Style(), ROLES_STYLES)[0]
    assert top.plain.startswith("┌─ DEMO-7 ─") and top.plain.endswith("─┐") and "In Progress" not in top.plain


def test_narrow_postit_key_wins_badge_shortened_or_dropped():
    top = _postit(card("Waiting for customer approval"), 26, False, Style(), ROLES_STYLES)[0]
    assert top.plain.startswith("┌─ DEMO-7 ") and len(top.plain) == 26 and "…" in top.plain
    tiny = _postit(card("Review/QA"), 14, False, Style(), ROLES_STYLES)[0]
    assert "DEMO-7" in tiny.plain and "Review" not in tiny.plain and len(tiny.plain) == 14


def test_selected_postit_badge_takes_the_selection_style():
    top = _postit(card("Review/QA"), 34, True, Style(reverse=True), ROLES_STYLES)[0]
    assert "Review/QA" in top.plain
    assert not any(s.style == ROLES_STYLES["status"] for s in top.spans)


def test_compact_status_right_aligned_and_summary_truncated_first():
    line = _compact(card("Review/QA", summary="a rather long summary text here"), 40, False,
                    Style(), ROLES_STYLES)[0]
    assert len(line.plain) == 40 and line.plain.rstrip().endswith("Review/QA")
    assert "DEMO-7" in line.plain and "…" in line.plain
    at = line.plain.index("Review/QA")
    assert any(s.style == ROLES_STYLES["status"] and s.start == at for s in line.spans)
    # no link colour bleeds into the padding or the badge
    assert not any(s.style == ROLES_STYLES["link"] and s.end > at for s in line.spans)


def test_compact_too_narrow_drops_badge():
    line = _compact(card("Review/QA"), 14, False, Style(), ROLES_STYLES)[0]
    assert "DEMO-7" in line.plain and "Review" not in line.plain


def test_status_role_has_a_default_colour_not_used_by_other_roles():
    assert "status" in ROLES
    others = {v for k, v in DEFAULTS.items() if k != "status"}
    assert DEFAULTS["status"] not in others
