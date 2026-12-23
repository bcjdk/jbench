"""Slice 4c / Task 4: `visible` makes control and bidi characters readable, keeps newlines."""
from jbench.links import visible


def test_visible_escapes_controls_keeps_newlines():
    assert visible("a\x1b[31mb\nc\td\x07") == ("a\\x1b[31mb\nc\\x09d\\x07", True)
    assert visible("plain text\nline two") == ("plain text\nline two", False)


def test_visible_escapes_bidi():
    assert visible("a\u202eb\ufeffc\u2066") == ("a\\u202eb\\ufeffc\\u2066", True)
    assert visible("") == ("", False)
