"""Append-only audit trail of Jira writes and identity events (later the crash-recovery journal)."""
import contextlib
import os
import re
import secrets
import sys
import tempfile
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import BaseModel

from .errors import ExitCode, JbenchError
from .links import sanitize

_SECRET = re.compile(r"token|password|authorization|secret", re.IGNORECASE)
_PAIR = re.compile(r'(\w+)=("(?:[^"\\]|\\.)*"|\S*)')
_B32 = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford
_KEY = re.compile(r"[a-z][a-z0-9_]*")
_TS = "%Y-%m-%dT%H:%M:%SZ"
_OPEN = {"sent", "unknown"}


def _utcnow() -> datetime:
    return datetime.now(UTC)


_ids_lock = threading.Lock()
_last_id = [-1, 0]  # (ms, 20-bit counter) of the previous id in this process


def new_op_id(clock: Callable[[], datetime] = _utcnow) -> str:
    """13 chars: 45 bits of ms + a 20-bit tail. The tail starts random and counts up while
    the clock stands still (Windows ticks every ~15 ms), so ids from one process never
    repeat and stay sorted. ponytail: the random start leaves >=2^19 ids of headroom per ms."""
    ms = int(clock().timestamp() * 1000)
    with _ids_lock:
        if ms == _last_id[0]:
            tail = _last_id[1] + 1
            if tail >= 1 << 20:
                ms, tail = ms + 1, secrets.randbelow(1 << 19)
        else:
            tail = secrets.randbelow(1 << 19)
        _last_id[:] = [ms, tail]
    head = "".join(_B32[(ms >> s) & 31] for s in range(40, -1, -5))  # 9 chars
    return head + "".join(_B32[(tail >> s) & 31] for s in (15, 10, 5, 0))


OP_RE = re.compile(f"[{_B32}]{{13}}")


class OpRecord(BaseModel):
    """Merged view of every line of one operation; the last value of each field wins."""
    op: str
    action: str
    state: str
    fields: dict[str, str]
    first_ts: str
    last_ts: str


def _val(v: object) -> str:
    s = "-" if v is None else sanitize(str(v))
    if s == "" or any(c in s for c in ' ="\\'):
        s = '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return s


def _unq(v: str) -> str:
    if v.startswith('"'):
        return re.sub(r"\\(.)", r"\1", v[1:-1])
    return v


@contextlib.contextmanager
def _lock(path: Path):
    """Exclusive inter-process lock on <path>.lock, held across append and prune/clear.

    Not re-entrant: never call append while holding it."""
    fd = os.open(f"{path}.lock", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        if sys.platform == "win32":
            import msvcrt  # ponytail: exercised by the windows-latest CI job; contention untested
            msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
    finally:
        os.close(fd)  # closing releases the lock


class ActionLog:
    def __init__(self, path: Path, retention_days: int = 90,
                 clock: Callable[[], datetime] = _utcnow):
        self.path = Path(path)
        self.retention_days = retention_days
        self._clock = clock

    def append(self, op: str, action: str, state: str, **fields: object) -> None:
        for k in fields:
            if not _KEY.fullmatch(k) or k == "ts":
                raise ValueError(f"invalid log key {k!r}")
            if _SECRET.search(k):
                raise ValueError(f"refusing to log secret-like key {k!r}")
        parts = [self._clock().strftime(_TS), f"op={_val(op)}", f"action={_val(action)}",
                 f"state={_val(state)}"] + [f"{k}={_val(v)}" for k, v in fields.items()]
        data = (" ".join(parts) + "\n").encode()
        os.makedirs(self.path.parent, 0o700, exist_ok=True)
        with _lock(self.path):
            created = not self.path.exists()
            fd = os.open(self.path, os.O_APPEND | os.O_CREAT | os.O_RDWR, 0o600)
            try:
                if hasattr(os, "fchmod"):  # POSIX: tighten a file loosened outside jbench
                    os.fchmod(fd, 0o600)
                if os.fstat(fd).st_size and (os.lseek(fd, -1, os.SEEK_END),
                                             os.read(fd, 1))[1] != b"\n":
                    data = b"\n" + data  # torn last line: don't glue onto it
                if os.write(fd, data) != len(data):  # single write; O_APPEND
                    raise OSError("short write to action log")
                os.fsync(fd)
            finally:
                os.close(fd)
            if created and os.name != "nt":  # make the new directory entry durable too
                with contextlib.suppress(OSError):  # best-effort; the file fsync above is strict
                    dfd = os.open(self.path.parent, os.O_RDONLY)
                    try:
                        os.fsync(dfd)
                    finally:
                        os.close(dfd)

    @staticmethod
    def parse(line: str) -> dict[str, str]:
        ts, _, rest = line.strip().partition(" ")
        d = {"ts": ts}
        d.update({k: _unq(v) for k, v in _PAIR.findall(rest)})
        return d

    def _all(self) -> list[str]:
        try:
            return self.path.read_text(encoding="utf-8", errors="replace").splitlines()
        except FileNotFoundError:
            return []

    def lines(self, limit: int) -> list[str]:
        return self._all()[-limit:] if limit > 0 else []

    def _ops(self, lines: list[str]) -> dict[str, OpRecord]:
        out: dict[str, OpRecord] = {}
        for ln in lines:
            d = self.parse(ln)
            op = d.get("op")
            if not op:
                continue
            ts = d.pop("ts")
            for k in ("op", "action", "state"):
                d.setdefault(k, "")
            r = out.get(op)
            if r is None:
                out[op] = OpRecord(op=op, action=d.pop("action"), state=d.pop("state"),
                                   fields={k: v for k, v in d.items() if k != "op"},
                                   first_ts=ts, last_ts=ts)
            else:
                r.action = d.pop("action") or r.action
                r.state = d.pop("state") or r.state
                r.fields.update({k: v for k, v in d.items() if k != "op"})
                r.last_ts = ts
        return out

    def operations(self) -> dict[str, OpRecord]:
        with _lock(self.path):
            return self._ops(self._all())

    def unresolved(self) -> list[OpRecord]:
        return [r.model_copy(update={"state": "unknown"})
                for r in self.operations().values() if r.state in _OPEN]

    def keys_of_other_ops(self, exclude_op: str) -> set[str]:
        """Every key= any other create operation ever logged (raw lines, not the last-wins merge)."""
        with _lock(self.path):
            lines = [self.parse(ln) for ln in self._all()]
        return {d["key"] for d in lines if d.get("action") == "create"
                and d.get("op") not in (None, exclude_op) and d.get("key")}

    def _unresolved(self, lines: list[str]) -> list[str]:
        return [op for op, r in self._ops(lines).items() if r.state in _OPEN]

    def unresolved_ops(self) -> list[str]:
        return self._unresolved(self._all())

    def _rewrite(self, lines: list[str]) -> None:
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".actions.")  # 0600
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write("".join(ln + "\n" for ln in lines))
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise

    def prune(self) -> int:
        with _lock(self.path):
            lines = self._all()
            keep_ops = set(self._unresolved(lines))
            cutoff = (self._clock() - timedelta(days=self.retention_days)).strftime(_TS)
            keep = []
            for ln in lines:
                d = self.parse(ln)
                # ISO timestamps sort lexically; unparseable lines are kept
                if d["ts"] >= cutoff or d.get("op") in keep_ops or not re.fullmatch(
                        r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", d["ts"]):
                    keep.append(ln)
            removed = len(lines) - len(keep)
            if removed:
                self._rewrite(keep)
            return removed

    def clear(self, force: bool) -> None:
        with _lock(self.path):
            pending = self.unresolved_ops()
            if pending and not force:
                n = len(pending)
                raise JbenchError(ExitCode.USAGE, "unresolved_ops",
                                  f"{n} unresolved operation{'' if n == 1 else 's'} in the action "
                                  "log; use --force only if you are sure they are settled in Jira")
            self._rewrite([])
