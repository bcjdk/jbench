import pytest

from jbench.models import TransitionMeta
from jbench.services.fields import FieldSpec, classify
from jbench.services.transition import (
    Match,
    available_text,
    label,
    match,
    normalise_target,
)
from tests.helpers import DEFAULT_WORKFLOW

TRANSITIONS = DEFAULT_WORKFLOW["In Progress"]
RESOLVE, CLOSE, BACK = TRANSITIONS


def test_match_by_destination_status():
    m = match(TRANSITIONS, "Done", False)
    assert m == Match([RESOLVE, CLOSE], False)


def test_match_falls_back_to_transition_name():
    assert match(TRANSITIONS, "Resolve", False) == Match([RESOLVE], True)
    assert match(TRANSITIONS, " back to to do ", False) == Match([BACK], True)
    assert match(TRANSITIONS, "Missing", False) == Match([], False)
    tricky = [
        TransitionMeta(id="1", name="Done", to_status="Open", to_category="new"),
        TransitionMeta(id="2", name="Finish", to_status="Done", to_category="done"),
    ]
    assert match(tricky, "Done", False) == Match([tricky[1]], True)


def test_match_casefold_nfc_exact_only():
    assert normalise_target("  Re\u0301VIEW\t") == "réview"
    ts = [
        TransitionMeta(id="11", name="Start", to_status="In Progress", to_category="indeterminate"),
        TransitionMeta(id="51", name="Submit", to_status="Réview", to_category="indeterminate"),
    ]
    assert match(ts, " in progress ", False) == Match([ts[0]], True)
    assert match(ts, "In Prog", False) == Match([], False)
    assert match(ts, "Re\u0301view", False) == Match([ts[1]], True)


def test_done_selects_done_category():
    assert match(TRANSITIONS, None, True) == Match([RESOLVE, CLOSE], False)
    assert match(DEFAULT_WORKFLOW["In Review"], None, True) == Match([RESOLVE], True)
    assert match(DEFAULT_WORKFLOW["To Do"], None, True) == Match([], False)


def test_done_refuses_when_a_category_is_unknown():
    unknown = TransitionMeta(id="41", name="Close", to_status="Done", to_category="unknown")
    assert match([RESOLVE, unknown], None, True) == Match([RESOLVE, unknown], False)


def test_done_single_unknown_category_not_auto():
    back = TransitionMeta(id="21", name="Back to To Do", to_status="To Do", to_category="unknown")
    assert match([back], None, True) == Match([back], False)


def test_auto_only_for_single_exact_match():
    start = DEFAULT_WORKFLOW["To Do"][0]
    assert match(TRANSITIONS, None, False) == Match(TRANSITIONS, False)
    assert match([start], None, False) == Match([start], False)
    assert match([start], "Start", False) == Match([start], True)
    assert match([start], "In Progress", False) == Match([start], True)
    assert match(TRANSITIONS, "Done", False) == Match([RESOLVE, CLOSE], False)


def test_match_rejects_target_with_done():
    with pytest.raises(ValueError):
        match(TRANSITIONS, "Done", True)


def test_label_lists_required_fields():
    specs, unsupported = classify(RESOLVE.fields)
    assert unsupported == []
    assert label(RESOLVE, specs) == "Resolve → Done (needs: Resolution)"
    assert label(CLOSE, []) == "Close → Done"
    two = [FieldSpec(field_id="a", name="Due date", kind="date", required=True),
           FieldSpec(field_id="b", name="Notes", kind="text", required=True)]
    assert label(CLOSE, two) == "Close → Done (needs: Due date, Notes)"


def test_label_is_literal_text():
    t = TransitionMeta(id="90", name="[b]x[/b]", to_status="Done\x1b[31m", to_category="done")
    spec = FieldSpec(field_id="f", name="[i]Why[/i]", kind="text", required=True)
    assert label(t, [spec]) == "[b]x[/b] → Done[31m (needs: [i]Why[/i])"
    assert "\x1b" not in label(t, [spec])


def test_available_text():
    assert available_text([]) == "none"
    assert available_text([RESOLVE, CLOSE]) == "Resolve → Done, Close → Done"
    t = TransitionMeta(id="90", name="[b]x[/b]", to_status="Done\x1b[31m", to_category="done")
    assert available_text([t]) == "[b]x[/b] → Done[31m"
