"""`--field NAME=VALUE` (add/sub): decide everything about a supplied field before anything is logged."""
import unicodedata
from typing import NamedTuple

from ..errors import ExitCode, JbenchError
from ..links import sanitize
from ..models import FieldMeta
from .fields import JBENCH_SET, FieldSpec, _kind, offerable, spec_of

_SET_BY = {"summary": "the summary argument", "project": "-p", "issuetype": "--type",
           "parent": "sub PARENT", "assignee": "--assignee", "reporter": "Jira (the reporter)"}


class FieldArg(NamedTuple):
    name: str
    value: str


class UnknownOption(JbenchError):
    """An option value that matches nothing in this metadata (the caller may refetch once)."""


def _fold(s: str) -> str:
    return unicodedata.normalize("NFC", s).casefold()


def _usage(msg: str) -> JbenchError:
    return JbenchError(ExitCode.USAGE, "invalid_field", msg)


def parse_field_args(raw: list[str]) -> list[FieldArg]:
    out = []
    for a in raw:
        name, eq, value = a.partition("=")
        if not eq or not name.strip():
            raise JbenchError(ExitCode.USAGE, "invalid_field_arg", "--field takes NAME=VALUE")
        out.append(FieldArg(name.strip(), value))
    return out


def _listing(items: list[str]) -> str:
    return ", ".join(sanitize(i) for i in items)


def _find(name: str, meta: list[FieldMeta]) -> FieldMeta:
    hit = [f for f in meta if f.field_id == name]
    if not hit:
        hit = [f for f in meta if _fold(f.name) == _fold(name)]
    if len(hit) > 1:
        raise _usage(f"several fields are called {sanitize(name)!r}; use the id: "
                     + _listing([f"{f.name} ({f.field_id})" for f in hit]))
    if not hit:
        known = [s.name for s in offerable(meta)] + [
            f.name for f in meta if f.required and not f.has_default
            and f.field_id not in JBENCH_SET and _kind(f)]
        raise _usage(f"unknown field {sanitize(name)!r}; fields you can set: "
                     + _listing(list(dict.fromkeys(known))))
    return hit[0]


def _option_id(spec: FieldSpec, value: str) -> str:
    listing = _listing([f"{o.name} (id:{o.id})" for o in spec.options])
    v = value.strip()
    if v.startswith("id:"):
        oid = v[3:]
        if any(o.id == oid for o in spec.options):
            return oid
        raise UnknownOption(ExitCode.USAGE, "invalid_field",
                            f"{sanitize(spec.name)}: no option with id {sanitize(oid)!r}; options: {listing}")
    hits = [o for o in spec.options if _fold(o.name) == _fold(v)]
    if len(hits) == 1:
        return hits[0].id
    if not hits:
        raise UnknownOption(ExitCode.USAGE, "invalid_field",
                            f"{sanitize(spec.name)}: no option named {sanitize(v)!r}; options: {listing}")
    raise _usage(f"{sanitize(spec.name)}: several options are named {sanitize(v)!r}; use id:<id>: {listing}")


def resolve_field_args(args: list[FieldArg],
                       meta: list[FieldMeta]) -> list[tuple[FieldSpec, str | list[str]]]:
    out: list[tuple[FieldSpec, str | list[str]]] = []
    seen: set[str] = set()
    for a in args:
        f = _find(a.name, meta)
        if f.field_id in JBENCH_SET:
            raise _usage(f"{sanitize(f.name)} is set by {_SET_BY[f.field_id]}, not --field")
        kind = _kind(f)
        if kind is None:
            raise JbenchError(ExitCode.NEEDS_INPUT, "unsupported_fields",
                              f"jbench can't fill the field {sanitize(f.name)}; set it in Jira")
        if f.field_id in seen:
            raise _usage(f"{sanitize(f.name)} was given more than once")
        seen.add(f.field_id)
        spec = spec_of(f, kind, f.required and not f.has_default)
        raw: str | list[str] = a.value
        if kind == "option":
            raw = _option_id(spec, a.value)
        elif kind == "multi_option":
            raw = [_option_id(spec, p) for p in a.value.split(",") if p.strip()]
        out.append((spec, raw))
    return out
