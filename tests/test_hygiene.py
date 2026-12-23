"""Public-hygiene guard: only synthetic hosts and emails may be committed."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOSTS_OK = {"example.atlassian.net", "example-b.atlassian.net"}
# The repo's own commit identity (public on every commit; AGENTS.md names it for the push check).
EMAIL_OK = {"noreply@anthropic.com", "41323828+bcjdk@users.noreply.github.com"}
EMAIL_DOMAINS_OK = {"example.com", "example.org"}
HOST_RE = re.compile(r"(?<![\w.-])[A-Za-z0-9][A-Za-z0-9.-]*\.atlassian\.net\b", re.IGNORECASE)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})\b")  # TLD must be alphabetic (skips npm pkg@1.2.3)
HOME_RE = re.compile(r"(?<![\w.-])(?:/Users/|/home/|[A-Za-z]:\\Users\\)([^/\s\\|]+)[/\\]")
HOME_OK = {"<name>", "example", "you", "user"}


def _home_hits(text: str) -> list[str]:
    return [m.group(0) for m in HOME_RE.finditer(text) if m.group(1) not in HOME_OK]


def _skip(rel: str) -> bool:
    # Historical review records are never rewritten; uv.lock is generated.
    return rel == "uv.lock" or (rel.startswith("docs/superpowers/specs/") and "review" in rel)


def _files():
    out = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                         cwd=ROOT, capture_output=True, check=True).stdout
    for rel in out.decode().split("\0"):
        p = ROOT / rel
        if not rel or _skip(rel) or not p.is_file():
            continue
        try:
            yield rel, p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue  # binary


def test_home_path_matcher():
    assert _home_hits("/" + "Users/" + "alice/notes.txt")
    assert _home_hits("/" + "home/" + "bob/notes.txt")
    assert _home_hits("C:" + "\\Users\\" + "carol\\notes.txt")
    assert not _home_hits("/" + "Users/" + "<name>/notes.txt")
    assert not _home_hits("/" + "home/" + "example/notes.txt")
    assert not _home_hits("C:" + "\\Users\\" + "you\\notes.txt")


def test_no_real_hosts_or_emails():
    bad = []
    for rel, text in _files():
        bad.extend(f"{rel}: home path {hit}" for hit in _home_hits(text))
        for m in HOST_RE.finditer(text):
            if m.group(0).lower() not in HOSTS_OK:
                bad.append(f"{rel}: host {m.group(0)}")
        for m in EMAIL_RE.finditer(text):
            if m.group(0) not in EMAIL_OK and m.group(1).lower() not in EMAIL_DOMAINS_OK:
                bad.append(f"{rel}: email {m.group(0)}")
    assert not bad, "\n".join(bad)
