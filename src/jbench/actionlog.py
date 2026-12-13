"""Append-only audit trail of Jira writes and identity events (later the crash-recovery journal)."""
import contextlib
import os
import re
import secrets
import sys
import tempfile
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .errors import ExitCode, JbenchError
from .links import sanitize

_SECRET = re.compile(r"token|password|authorization|secret", re.I)
_PAIR = re.compile(r'(\w+)=("(?:[^"\\]|\\.)*"|\S*)')
_B32 = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford
_TS = "%Y-%m-%dT%H:%M:%SZ"
_OPEN = {"sent", "unknown"}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_op_id() -> str:
    ms = int(_utcnow().timestamp() * 1000)
    head = "".join(_B32[(ms >> s) & 31] for s in range(25, -1, -5))  # 6 chars, 30 bits of ms
    return head + "".join(secrets.choice(_B32) for _ in range(4))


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
def _win_lock(path: Path):
    if sys.platform != "win32":
        yield
        return
    import msvcrt  # ponytail: untested in CI (macOS/Linux only)
    with open(f"{path}.lock", "a+b") as lk:
        msvcrt.locking(lk.fileno(), msvcrt.LK_LOCK, 1)
        try:
            yield
        finally:
            lk.seek(0)
            msvcrt.locking(lk.fileno(), msvcrt.LK_UNLCK, 1)


class ActionLog:
    def __init__(self, path: Path, retention_days: int = 90,
                 clock: Callable[[], datetime] = _utcnow):
        self.path = Path(path)
        self.retention_days = retention_days
        self._clock = clock

    def append(self, op: str, action: str, state: str, **fields: object) -> None:
        for k in fields:
            if _SECRET.search(k):
                raise ValueError(f"refusing to log secret-like key {k!r}")
        parts = [self._clock().strftime(_TS), f"op={_val(op)}", f"action={_val(action)}",
                 f"state={_val(state)}"] + [f"{k}={_val(v)}" for k, v in fields.items()]
        data = (" ".join(parts) + "\n").encode()
        with _win_lock(self.path):
            fd = os.open(self.path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600)
            try:
                os.write(fd, data)  # single write; O_APPEND keeps concurrent lines whole
                os.fsync(fd)
            finally:
                os.close(fd)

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

    def _unresolved(self, lines: list[str]) -> list[str]:
        last: dict[str, str] = {}
        for ln in lines:
            d = self.parse(ln)
            if "op" in d:
                last[d["op"]] = d.get("state", "")
        return [op for op, st in last.items() if st in _OPEN]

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
            with _win_lock(self.path):
                self._rewrite(keep)
        return removed

    def clear(self, force: bool) -> None:
        pending = self.unresolved_ops()
        if pending and not force:
            raise JbenchError(ExitCode.USAGE, "unresolved_ops",
                              f"{len(pending)} unresolved operations; "
                              "see `jbench log pending` or use --force")
        with _win_lock(self.path):
            self._rewrite([])
