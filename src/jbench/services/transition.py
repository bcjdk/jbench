"""Status transitions: target matching, labels and the single auto-run gate."""
import unicodedata
from typing import NamedTuple

from ..links import sanitize
from ..models import TransitionMeta
from .fields import FieldSpec


def normalise_target(v: str) -> str:
    return unicodedata.normalize("NFC", v.strip()).casefold()


class Match(NamedTuple):
    cands: list[TransitionMeta]
    auto: bool


def match(transitions: list[TransitionMeta], target: str | None, done: bool) -> Match:
    if done:
        if target is not None:
            raise ValueError("target and done are mutually exclusive")
        if any(t.to_category == "unknown" for t in transitions):
            return Match(list(transitions), False)
        cands = [t for t in transitions if t.to_category == "done"]
        return Match(cands, len(cands) == 1)
    if target is None:
        return Match(list(transitions), False)
    want = normalise_target(target)
    cands = [t for t in transitions if normalise_target(t.to_status) == want]
    if not cands:
        cands = [t for t in transitions if normalise_target(t.name) == want]
    return Match(cands, len(cands) == 1)


def label(t: TransitionMeta, specs: list[FieldSpec]) -> str:
    out = f"{sanitize(t.name)} → {sanitize(t.to_status)}"
    if specs:
        out += f" (needs: {', '.join(sanitize(s.name) for s in specs)})"
    return out


def available_text(transitions: list[TransitionMeta]) -> str:
    if not transitions:
        return "none"
    return ", ".join(f"{sanitize(t.name)} → {sanitize(t.to_status)}" for t in transitions)
