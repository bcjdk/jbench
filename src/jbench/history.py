"""Per-account console command history (task text may be sensitive: opt-out, clearable, 0600)."""
import os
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
            return self.path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            return []

    def append(self, line: str) -> None:
        line = sanitize(line.replace("\n", " ").replace("\r", " ")).strip()
        words = line.split()
        if not self.enabled or not line or (words and words[0] == "init"):
            return
        lines = self.load()
        if lines and lines[-1] == line:
            return
        lines = [*lines, line][-self.max_entries:] if self.max_entries else []
        # ponytail: rewrites the whole file per append; fine at <=100k short lines
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        fd = os.open(self.path, flags, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("".join(x + "\n" for x in lines))
        if os.name == "posix":
            self.path.chmod(0o600)

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)
