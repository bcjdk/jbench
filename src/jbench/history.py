"""Per-account console command history (task text may be sensitive: opt-out, clearable, 0600)."""
import os
import tempfile
from pathlib import Path
from typing import Protocol

from .config import identity_dir
from .links import sanitize
from .models import Identity


class _Settings(Protocol):
    enabled: bool
    max_entries: int


class History:
    def __init__(self, path: Path, max_entries: int, enabled: bool):
        self.path, self.max_entries, self.enabled = path, max_entries, enabled

    @classmethod
    def for_identity(cls, identity: Identity, settings: _Settings) -> "History":
        return cls(identity_dir("data", identity) / "history", settings.max_entries, settings.enabled)

    def load(self) -> list[str]:
        try:
            text = self.path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return []
        return [sanitize(x) for x in text.splitlines()]  # the file may be edited by hand

    def accept(self, line: str) -> str | None:
        """The normalised entry this history would record for `line`, or None."""
        line = sanitize(line.replace("\n", " ").replace("\r", " ")).strip()
        words = line.split()
        if words[:1] in (["jbench"], ["jb"]):
            words = words[1:]
        if not self.enabled or not line or words[:1] == ["init"]:
            return None
        return line

    def append(self, line: str) -> None:
        line = self.accept(line)
        if line is None:
            return
        lines = self.load()
        if lines and lines[-1] == line:
            return
        lines = [*lines, line][-self.max_entries:] if self.max_entries else []
        # ponytail: rewrites the whole file per append; fine at <=100k short lines
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".history-")  # 0600
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write("".join(x + "\n" for x in lines))
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)
