"""In-process source of truth for the board (design §4.6). Pure: no I/O, no Textual."""
import logging
import math
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Literal

from .cache import Snapshot
from .models import Issue
from .results import IssueList

CollectionState = Literal["empty", "stale", "complete", "partial", "failed", "auth_failed", "blocked"]
ACK_RETENTION = 600.0
_NEVER = float("-inf")


class BoardStore:
    def __init__(self, clock: Callable[[], float] = time.monotonic,
                 now: Callable[[], datetime] = lambda: datetime.now(UTC)):
        self._clock, self._now = clock, now
        self._records: dict[str, tuple[Issue, float]] = {}  # id -> (issue, produced_at)
        self._acks: dict[str, float] = {}
        self._subs: list[Callable[[], None]] = []
        self.state: CollectionState = "empty"
        self.synced_at: datetime | None = None
        self.error: str | None = None
        self.last_applied_collection_start = _NEVER
        self._floor = _NEVER  # requests started at or before the last clear() are dead
        self._last_token = _NEVER

    def subscribe(self, fn: Callable[[], None]) -> None:
        self._subs.append(fn)

    def _notify(self) -> None:
        for fn in list(self._subs):
            try:
                fn()
            except Exception:  # one broken view must not stop the others or the mutation
                logging.getLogger(__name__).exception("board store subscriber failed")

    def issues(self) -> list[Issue]:
        return sorted((i for i, _ in self._records.values()), key=lambda i: i.key)

    def get(self, issue_id: str) -> Issue | None:
        rec = self._records.get(issue_id)
        return rec[0] if rec else None

    def _token(self) -> float:
        """Strictly increasing, so same-tick requests/acks never tie."""
        self._last_token = max(self._clock(), math.nextafter(self._last_token, math.inf))
        return self._last_token

    def token(self) -> float:
        """Start token for any request. Every `started` passed to apply_issue/apply_collection
        must come from token() or begin_collection()."""
        return self._token()

    def begin_collection(self) -> float:
        return self._token()

    def note_ack(self, issue_id: str, at: float | None = None) -> None:
        self._acks[issue_id] = self._token() if at is None else at
        self._notify()

    def load_snapshot(self, snap: Snapshot) -> None:
        if self.state == "blocked":
            return
        self._records = {i.id: (i, _NEVER) for i in snap.issues}
        self.state, self.synced_at, self.error = "stale", snap.synced_at, None
        self._notify()

    def _upsert(self, started: float, issue: Issue) -> bool:
        rec = self._records.get(issue.id)
        if started <= self._floor or started <= self._acks.get(issue.id, _NEVER):
            return False
        if rec and (started <= rec[1] or issue.updated < rec[0].updated):
            return False
        self._records[issue.id] = (issue, started)
        return True

    def apply_issue(self, started: float, issue: Issue) -> None:
        if self.state != "blocked" and self._upsert(started, issue):
            self._notify()

    def update_issue(self, started: float, issue: Issue) -> None:
        """Refresh a card already on the board (`show`, preview); never adds one."""
        if issue.id in self._records:
            self.apply_issue(started, issue)

    def apply_collection(self, started: float, result: IssueList) -> None:
        if (self.state == "blocked" or started <= self._floor
                or started < self.last_applied_collection_start):
            return
        received = {i.id for i in result.issues}
        for issue in result.issues:
            self._upsert(started, issue)
        self.error = None
        if result.complete:
            now = self._clock()
            for iid, (_, produced) in list(self._records.items()):
                if iid in received or produced >= started:
                    continue
                if now - self._acks.get(iid, _NEVER) <= ACK_RETENTION:
                    continue
                del self._records[iid]
                self._acks.pop(iid, None)
            self.state, self.synced_at = "complete", self._now()
            self.last_applied_collection_start = started
        else:
            self.state = "partial"
        self._notify()

    def fail(self, state: Literal["failed", "auth_failed"], error: str) -> None:
        if self.state == "blocked":  # sticky until clear("empty")
            return
        self.state, self.error = state, error
        self._notify()

    def clear(self, state: Literal["blocked", "empty"], error: str | None) -> None:
        self._records.clear()
        self._acks.clear()
        self._floor = self.last_applied_collection_start = self._token()
        self.state, self.error = state, error
        self._notify()
