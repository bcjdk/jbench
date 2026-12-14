import sys

import pytest

from jbench.history import History
from tests.test_cache import ID, ID2


def mkh(tmp_path, **kw):
    return History(tmp_path / "history", **{"max_entries": 1000, "enabled": True, **kw})


def test_history_append_trim_dedupe(tmp_path):
    h = mkh(tmp_path, max_entries=3)
    for line in ["a", "a", "b", "a", "c", "d"]:
        h.append(line)
    assert h.load() == ["a", "c", "d"]
    h.append("d\x1b[31m\nx")
    assert h.load() == ["c", "d", "d[31m x"]


def test_history_disabled_writes_nothing(tmp_path):
    h = mkh(tmp_path, enabled=False)
    h.append("list")
    assert not (tmp_path / "history").exists() and h.load() == []


def test_history_zero_max_entries_keeps_nothing(tmp_path):
    h = mkh(tmp_path, max_entries=0)
    h.append("list")
    assert h.load() == []


@pytest.mark.parametrize("line", ["init", "  init --site x", "init\t--yes"])
def test_history_never_records_init(tmp_path, line):
    h = mkh(tmp_path)
    h.append(line)
    h.append("list")
    assert h.load() == ["list"]


def test_history_clear_and_mode(tmp_path):
    h = mkh(tmp_path)
    h.append("list")
    if sys.platform != "win32":
        assert (tmp_path / "history").stat().st_mode & 0o777 == 0o600
    h.clear()
    assert h.load() == []
    h.clear()


def test_history_isolated_per_account():
    class S:  # settings stand-in
        enabled, max_entries = True, 10
    a, b = History.for_identity(ID, S), History.for_identity(ID2, S)
    a.append("list")
    b.append("show X-1")
    assert a.load() == ["list"] and b.load() == ["show X-1"]
    assert a.path != b.path
