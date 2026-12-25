"""Security boundary: sanitize Jira text, build Jira links, decide link mode."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from typing import Literal

from rich.cells import cell_len
from rich.style import Style

LinkMode = Literal["auto", "always", "never"]

SITE_RE = re.compile(r"[a-z0-9][a-z0-9-]*\.atlassian\.net", re.ASCII)
ISSUE_RE = re.compile(r"[A-Z][A-Z0-9_]+-[0-9]+", re.ASCII)
PROJECT_RE = re.compile(r"[A-Z][A-Z0-9_]+", re.ASCII)

_TO_SPACE = {"\n", "\r", "\t", "\u2028", "\u2029"}
_DROP = {"\ufeff", "\u061c", "\u200e", "\u200f"} | {
    chr(c) for c in (*range(0x202A, 0x202F), *range(0x2066, 0x206A))
}


def sanitize(text: str) -> str:
    out = []
    for ch in text:
        if ch in _TO_SPACE:
            out.append(" ")
        elif ch in _DROP or unicodedata.category(ch) == "Cc":
            continue
        else:
            out.append(ch)
    return "".join(out)


def visible(text: str) -> tuple[str, bool]:
    """Text for a console note or preview: `\n` kept, every other control and bidi character
    shown escaped (`\\x1b`, `\\u202e`) instead of dropped. The bool: anything was escaped."""
    out, hit = [], False
    for ch in text:
        if ch != "\n" and (ch in _DROP or unicodedata.category(ch) == "Cc"):
            out.append(f"\\x{ord(ch):02x}" if ord(ch) <= 0xFF else f"\\u{ord(ch):04x}")
            hit = True
        else:
            out.append(ch)
    return "".join(out), hit


def _url(site: str, key: str, pattern: re.Pattern[str]) -> str | None:
    if SITE_RE.fullmatch(site) and pattern.fullmatch(key):
        return f"https://{site}/browse/{key}"
    return None


def issue_url(site: str, key: str) -> str | None:
    return _url(site, key, ISSUE_RE)


def project_url(site: str, key: str) -> str | None:
    return _url(site, key, PROJECT_RE)


def is_ref(ref: str | None) -> bool:
    """A fully validated ASCII issue or project key."""
    return ref is not None and bool(ISSUE_RE.fullmatch(ref) or PROJECT_RE.fullmatch(ref))


def click_style(ref: str | None, pattern: re.Pattern[str] | None = None) -> Style | None:
    """Security boundary: only a fully validated ASCII key may reach an `@click` action string."""
    ok = is_ref(ref) if pattern is None else ref is not None and pattern.fullmatch(ref)
    return Style(meta={"@click": f"open_ref('{ref}')"}) if ok else None


def is_resolver_url(url: str) -> bool:
    """True only for a URL `issue_url`/`project_url` would build."""
    m = re.fullmatch(r"https://([^/]+)/browse/([^/]+)", url)
    return bool(m) and url in (issue_url(*m.groups()), project_url(*m.groups()))


def osc8(url: str, text: str) -> str:
    return "\x1b]8;;" + url + "\x1b\\" + text + "\x1b]8;;\x1b\\"


_MODES = ("auto", "always", "never")


def resolve_link_mode(
    flag: str | None, env: Mapping[str, str], config_mode: str | None
) -> LinkMode:
    for candidate in (flag, env.get("JBENCH_LINKS"), config_mode):
        if candidate in _MODES:
            return candidate  # type: ignore[return-value]
    return "auto"


def links_enabled(mode: str, is_tty: bool, env: Mapping[str, str]) -> bool:
    if mode == "always":
        return True
    if mode != "auto" or not is_tty:
        return False
    term = env.get("TERM", "")
    if term == "dumb" or env.get("TMUX") or env.get("STY"):
        return False
    if term.startswith(("screen", "tmux")):
        return False
    try:
        vte = int(env.get("VTE_VERSION", "0"))
    except ValueError:
        vte = 0
    return (
        env.get("TERM_PROGRAM") in {"iTerm.app", "WezTerm", "vscode", "ghostty"}
        or bool(env.get("KITTY_WINDOW_ID"))
        or bool(env.get("WT_SESSION"))
        or vte >= 5000
    )


def fit(text: str, width: int) -> str:
    """Truncate with an ellipsis / pad to exactly `width` terminal cells."""
    if width <= 0:
        return ""
    if cell_len(text) <= width:
        return text + " " * (width - cell_len(text))
    out, used = "", 0
    for ch in text:
        w = cell_len(ch)
        if used + w > width - 1:
            break
        out, used = out + ch, used + w
    # pad before the ellipsis so a wide char that didn't fit keeps the width exact
    return out + " " * (width - 1 - used) + "…"
