import math
import re
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel

from ..links import sanitize
from ..models import AllowedValue, FieldMeta

FieldKind = Literal["text", "textarea", "number", "date", "datetime",
                    "option", "multi_option", "labels"]
JBENCH_SET: frozenset[str] = frozenset(
    {"summary", "project", "issuetype", "parent", "assignee", "reporter"})
_TEXTAREA = "com.atlassian.jira.plugin.system.customfieldtypes:textarea"
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


class FieldSpec(BaseModel, frozen=True):
    field_id: str
    name: str
    kind: FieldKind
    required: bool
    options: list[AllowedValue] = []


def _kind(f: FieldMeta) -> FieldKind | None:
    t = f.schema_type
    if t == "string":
        return "textarea" if f.custom == _TEXTAREA or f.field_id in ("description", "environment") else "text"
    if t in ("number", "date", "datetime"):
        return t
    if t in ("option", "priority", "resolution"):
        return "option" if f.allowed_values else None
    if t == "array":
        if f.items in ("option", "component", "version"):
            return "multi_option" if f.allowed_values else None
        if f.items == "string" and f.system == "labels":
            return "labels"
    return None


def spec_of(f: FieldMeta, kind: FieldKind, required: bool) -> FieldSpec:
    return FieldSpec(field_id=f.field_id, name=f.name, kind=kind, required=required,
                     options=f.allowed_values)


def offerable(fields: list[FieldMeta]) -> list[FieldSpec]:
    """Fields a person may fill on create: optional (or defaulted) ones jbench can serialize."""
    out = []
    for f in fields:
        if (f.required and not f.has_default) or f.field_id in JBENCH_SET:
            continue
        if (kind := _kind(f)) is not None:
            out.append(spec_of(f, kind, False))
    return out


def classify(fields: list[FieldMeta],
             skip: frozenset[str] = JBENCH_SET) -> tuple[list[FieldSpec], list[FieldMeta]]:
    specs, unsupported = [], []
    for f in fields:
        if not f.required or f.has_default or f.field_id in skip:
            continue
        kind = _kind(f)
        if kind is None:
            unsupported.append(f)
        else:
            specs.append(FieldSpec(field_id=f.field_id, name=f.name, kind=kind, required=True,
                                   options=f.allowed_values))
    return specs, unsupported


def _adf(s: str) -> dict:
    """Blank lines separate paragraphs; a single newline inside one becomes a hardBreak."""
    paragraphs = []
    for para in re.split(r"\n[ \t]*\n", s):
        lines = [ln for ln in para.strip("\n").split("\n")]
        if not any(ln.strip() for ln in lines):
            continue
        nodes: list[dict] = []
        for i, ln in enumerate(lines):
            if i:
                nodes.append({"type": "hardBreak"})
            if ln:
                nodes.append({"type": "text", "text": ln})
        paragraphs.append({"type": "paragraph", "content": nodes})
    return {"type": "doc", "version": 1, "content": paragraphs}


def serialize(spec: FieldSpec, raw: str | list[str]) -> Any:
    def bad(msg: str) -> ValueError:
        return ValueError(f"{sanitize(spec.name)}: {msg}")

    k = spec.kind
    if k == "multi_option":
        ids = [raw] if isinstance(raw, str) else raw
        valid = {o.id for o in spec.options}
        if not ids or any(i not in valid for i in ids):
            raise bad("choose from the listed options")
        return [{"id": i} for i in dict.fromkeys(ids)]
    if k == "labels":
        parts = raw if isinstance(raw, list) else raw.split(",")
        labels = [p.strip() for p in parts if p.strip()]
        if not labels:
            raise bad("required")
        if any(re.search(r"\s", p) for p in labels):
            raise bad("labels cannot contain spaces")
        return labels
    if not isinstance(raw, str):
        raise bad("expected a single value")
    s = raw.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not s:
        raise bad("required")
    if k == "text":
        return s
    if k == "textarea":
        return _adf(s)
    if k == "number":
        try:
            n = float(s)
        except ValueError:
            raise bad("not a number") from None
        if not math.isfinite(n):
            raise bad("not a number")
        return int(n) if n.is_integer() and "." not in s and "e" not in s.lower() else n
    if k == "date":
        try:
            if not _DATE_RE.fullmatch(s):
                raise ValueError
            date.fromisoformat(s)
        except ValueError:
            raise bad("use YYYY-MM-DD") from None
        return s
    if k == "datetime":
        try:
            dt = datetime.fromisoformat(s)
        except ValueError:
            dt = None
        if dt is None or dt.tzinfo is None:
            raise bad("use ISO-8601 with a UTC offset, e.g. 2026-01-31T10:00+01:00")
        return dt.strftime("%Y-%m-%dT%H:%M:%S.000%z")
    # option
    if s not in {o.id for o in spec.options}:
        raise bad("choose one of the listed options")
    return {"id": s}
