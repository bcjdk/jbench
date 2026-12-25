"""Per-account board snapshot: a startup accelerator, never a source of truth. Load never raises."""
import json
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import identity_dir
from .links import sanitize
from .models import Identity, Issue, valid_status_id


@dataclass(frozen=True)
class Snapshot:
    issues: list[Issue]
    synced_at: datetime


def snapshot_path(identity: Identity) -> Path:
    return identity_dir("cache", identity) / "board.json"


def _clean(v: Any) -> Any:
    """Re-sanitize every string: the file is user-writable and may be tampered with."""
    if isinstance(v, str):
        return sanitize(v)
    if isinstance(v, list):
        return [_clean(x) for x in v]
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items()}
    return v


def _issue(row: Any) -> Issue:
    """The id is checked on the raw value: `_clean` would repair a damaged one into a valid-looking one."""
    sid = valid_status_id(row.get("status_id")) if isinstance(row, dict) else None
    clean = _clean(row)
    if isinstance(clean, dict):
        clean["status_id"] = sid
    return Issue.model_validate(clean)


def load_snapshot(identity: Identity) -> Snapshot | None:
    try:
        d = json.loads(snapshot_path(identity).read_text(encoding="utf-8"))
        if (d["version"] != 1 or d["cloud_id"] != identity.cloud_id
                or d["account_id"] != identity.account_id):
            return None
        return Snapshot(issues=[_issue(i) for i in d["issues"]],
                        synced_at=datetime.fromisoformat(d["synced_at"]))
    except Exception:  # noqa: BLE001 - any unreadable cache is just a cold start
        return None


def save_snapshot(identity: Identity, snap: Snapshot) -> None:
    path = snapshot_path(identity)
    body = {"version": 1, "cloud_id": identity.cloud_id, "account_id": identity.account_id,
            "synced_at": snap.synced_at.isoformat(),
            "issues": [i.model_dump(mode="json") for i in snap.issues]}
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".board-", suffix=".tmp")  # 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(body, f, ensure_ascii=False)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def clear_cache(identity: Identity) -> None:
    snapshot_path(identity).unlink(missing_ok=True)
