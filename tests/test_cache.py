import json
import sys
from datetime import UTC, datetime

import pytest

from jbench.cache import (
    Snapshot,
    clear_cache,
    load_snapshot,
    save_snapshot,
    snapshot_path,
)
from jbench.context import AppContext
from jbench.executor import default_executor
from jbench.jira.fake import FakeJira
from jbench.models import Identity, IssueRef
from jbench.requests import CacheClearRequest, HistoryClearRequest
from jbench.results import Message
from jbench.ui import TtyUi
from tests.helpers import DEMO, ME, mk
from tests.test_config import ACCT, CLOUD, make

ID = Identity(site_host="example.atlassian.net", cloud_id=CLOUD, account_id=ACCT, display_name="U")
ID2 = ID.model_copy(update={"account_id": "557058:00000000-0000-0000-0000-0000000000bb"})
T = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


def snap(*issues):
    return Snapshot(issues=list(issues), synced_at=T)


def test_snapshot_roundtrip():
    # status_id added to the round-trip: cached cards keep the status identity (never used to send)
    i = mk(1, assignee=ME).model_copy(update={"priority": "High", "status_id": "3",
                                              "parent": IssueRef(key="DEMO-9", summary="p")})
    save_snapshot(ID, snap(i))
    got = load_snapshot(ID)
    assert got == snap(i) and got.issues[0].status_id == "3"
    assert json.loads(snapshot_path(ID).read_text())["version"] == 1


def test_entry_without_status_id_loads_with_none():
    save_snapshot(ID, snap(mk(1, assignee=ME)))
    d = json.loads(snapshot_path(ID).read_text())
    for row in d["issues"]:
        row.pop("status_id", None)
    snapshot_path(ID).write_text(json.dumps(d))
    got = load_snapshot(ID)
    assert got is not None and got.issues[0].status_id is None


@pytest.mark.parametrize("bad", ["3\u0000", "3\u202e", "3\n", " 3", 3])
def test_damaged_cached_status_id_loads_as_none(bad):
    # the cache sanitizes strings before validating; a damaged id must be dropped, not repaired
    save_snapshot(ID, snap(mk(1, assignee=ME).model_copy(update={"status_id": "3"})))
    d = json.loads(snapshot_path(ID).read_text())
    d["issues"][0]["status_id"] = bad
    snapshot_path(ID).write_text(json.dumps(d))
    got = load_snapshot(ID)
    assert got is not None and got.issues[0].status_id is None


def test_missing_snapshot_is_none():
    assert load_snapshot(ID) is None


BAD_TIME = json.dumps({"version": 1, "cloud_id": CLOUD, "account_id": ACCT, "synced_at": "x", "issues": []})


@pytest.mark.parametrize("content", ["not json", "[]", '{"version": 2}', '{"version": 1, "issues": 3}', BAD_TIME])
def test_snapshot_corrupt_returns_none(content):
    p = snapshot_path(ID)
    p.write_text(content)
    assert load_snapshot(ID) is None


def test_snapshot_other_identity_ignored():
    save_snapshot(ID, snap(mk(1)))
    snapshot_path(ID2).write_bytes(snapshot_path(ID).read_bytes())  # copied between accounts
    assert load_snapshot(ID2) is None


def test_tampered_snapshot_sanitized():
    save_snapshot(ID, snap(mk(1).model_copy(update={"parent": IssueRef(key="DEMO-9", summary="p")})))
    p = snapshot_path(ID)
    d = json.loads(p.read_text())
    iss = d["issues"][0]
    iss["summary"] = "a\x1b]8;;http://evil\x07b"
    iss["project"]["name"] = "n\x1b[31m"
    iss["parent"]["summary"] = "q\x00r"
    iss["status"] = "S\u202etx"
    p.write_text(json.dumps(d))
    got = load_snapshot(ID).issues[0]
    for s in (got.summary, got.project.name, got.parent.summary, got.status):
        assert "\x1b" not in s and "\x07" not in s and "\x00" not in s and "\u202e" not in s


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes")
def test_snapshot_mode_0600():
    save_snapshot(ID, snap(mk(1)))
    assert snapshot_path(ID).stat().st_mode & 0o777 == 0o600
    assert snapshot_path(ID).parent.stat().st_mode & 0o777 == 0o700


def test_cache_isolated_per_account():
    save_snapshot(ID, snap(mk(1)))
    save_snapshot(ID2, snap(mk(2)))
    assert load_snapshot(ID).issues[0].key == "DEMO-1"
    assert load_snapshot(ID2).issues[0].key == "DEMO-2"
    assert snapshot_path(ID) != snapshot_path(ID2)
    clear_cache(ID)
    assert load_snapshot(ID) is None and load_snapshot(ID2) is not None
    clear_cache(ID)  # idempotent


async def test_cache_clear_and_history_clear_commands():
    from jbench.history import History
    cfg = make()
    ctx = AppContext.for_tests(FakeJira([], [DEMO]), config=cfg)
    ex = default_executor(ctx)
    save_snapshot(cfg.identity, snap(mk(1)))
    h = History.for_identity(cfg.identity, cfg.history)
    h.append("list")
    assert isinstance(await ex.run(CacheClearRequest(), TtyUi(interactive=False)), Message)
    assert load_snapshot(cfg.identity) is None
    assert isinstance(await ex.run(HistoryClearRequest(), TtyUi(interactive=False)), Message)
    assert h.load() == []
