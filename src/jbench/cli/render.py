"""Output renderers. Every Jira-derived string passes through `sanitize`;
`osc8` is only used for human output with links enabled."""
import csv
import io
import json
from typing import TYPE_CHECKING, Any

from rich.cells import cell_len

from ..actionlog import OpRecord
from ..errors import JbenchError
from ..links import (
    fit,
    issue_url,
    links_enabled,
    osc8,
    project_url,
    resolve_link_mode,
    sanitize,
)
from ..models import Issue, IssueRef
from ..results import (
    Candidates,
    ContextInfo,
    DoctorReport,
    FieldList,
    HelpText,
    InitDone,
    IssueDetail,
    IssueList,
    LogLines,
    Message,
    Opened,
    PendingList,
    ProjectList,
    ProjectPrefsResult,
    Result,
    TransitionResult,
    WriteResult,
)

if TYPE_CHECKING:
    from ..context import AppContext

SUMMARY_WIDTH = 60
CSV_COLUMNS = ["key", "project", "status", "status_category", "type", "summary", "url",
               "parent", "updated", "priority"]
PROJECT_CSV_COLUMNS = ["key", "name", "url"]


def _clean(v: Any) -> Any:
    if isinstance(v, str):
        return sanitize(v)
    if isinstance(v, list):
        return [_clean(x) for x in v]
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items()}
    return v


def _link(site: str | None, links: bool, url_fn, key: str, text: str) -> str:
    """Link already-sanitized `text`; plain text when links are off or no valid URL."""
    url = url_fn(site, key) if links and site else None
    return osc8(url, text) if url else text


def _ref(site, links, r: IssueRef) -> dict:
    return {"key": sanitize(r.key), "summary": sanitize(r.summary),
            "relation": sanitize(r.relation), "url": site and issue_url(site, r.key)}


def _issue_obj(site: str | None, i: Issue) -> dict:
    p = i.project
    return {
        "key": sanitize(i.key), "url": site and issue_url(site, i.key),
        "summary": sanitize(i.summary), "status": sanitize(i.status),
        "status_category": i.status_category, "type": sanitize(i.issue_type),
        "project": {"key": sanitize(p.key), "name": sanitize(p.name),
                    "url": site and project_url(site, p.key)},
        "parent": ({"key": sanitize(i.parent.key), "url": site and issue_url(site, i.parent.key)}
                   if i.parent else None),
        "updated": i.updated.isoformat(), "priority": sanitize(i.priority) if i.priority else None,
    }


def _detail_obj(site, i: Issue) -> dict:
    return {**_issue_obj(site, i), "subtasks": [_ref(site, False, r) | {"url": site and issue_url(site, r.key)} for r in i.subtasks],
            "links": [_ref(site, False, r) for r in i.links]}


def _guard(cell: str) -> str:
    return "'" + cell if cell[:1] in ("=", "+", "-", "@", "\t", "\r") else cell


def _csv(result: IssueList | IssueDetail | ProjectList, site: str | None) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    if isinstance(result, ProjectList):
        w.writerow(PROJECT_CSV_COLUMNS)
        rows = [[sanitize(p.key), sanitize(p.name), (site and project_url(site, p.key)) or ""]
                for p in result.projects]
    else:
        w.writerow(CSV_COLUMNS)
        issues = result.issues if isinstance(result, IssueList) else [result.issue]
        rows = []
        for i in issues:
            o = _issue_obj(site, i)
            rows.append([o["key"], o["project"]["key"], o["status"], o["status_category"], o["type"],
                         o["summary"], o["url"] or "", o["parent"]["key"] if o["parent"] else "",
                         o["updated"], o["priority"] or ""])
    w.writerows([_guard(c) for c in row] for row in rows)
    return buf.getvalue().rstrip("\n")


def _json(result: Result, site: str | None) -> str:
    if isinstance(result, IssueList):
        d: Any = {"complete": result.complete, "truncated": result.truncated,
                  "issues": [_issue_obj(site, i) for i in result.issues]}
    elif isinstance(result, IssueDetail):
        d = _detail_obj(site, result.issue)
    elif isinstance(result, ProjectList):
        d = {"projects": [{"key": sanitize(p.key), "name": sanitize(p.name),
                           "url": site and project_url(site, p.key)} for p in result.projects]}
    elif isinstance(result, FieldList):
        d = {"project": sanitize(result.project), "type": sanitize(result.type),
             "parent": sanitize(result.parent) if result.parent is not None else None,
             "fields": [{"id": sanitize(f.field_id), "name": sanitize(f.name), "kind": f.kind,
                         "required": f.required,
                         "options": [{"id": sanitize(o.id), "name": sanitize(o.name)}
                                     for o in f.options]} for f in result.fields]}
    elif isinstance(result, WriteResult):
        d = {"op": result.op, "state": result.state, "key": result.key and sanitize(result.key),
             "url": (issue_url(site, result.key) if site and result.key else None)
             or (result.url and sanitize(result.url)),
             "project": sanitize(result.project), "assignee": result.assignee}
    elif isinstance(result, TransitionResult):
        d = {"op": result.op, "state": result.state, "key": sanitize(result.key),
             "url": (issue_url(site, result.key) if site else None)
             or (result.url and sanitize(result.url)),
             "project": sanitize(result.project),
             "from": sanitize(result.from_status), "to": sanitize(result.to_status),
             "status": sanitize(result.status) if result.status is not None else None}
    else:
        d = _clean(result.model_dump(mode="json"))
    return json.dumps(d, ensure_ascii=False)


def _human_list(r: IssueList, site, links) -> str:
    out: list[str] = []
    groups: dict[str, list[Issue]] = {}
    for i in r.issues:
        groups.setdefault(i.project.key, []).append(i)
    for issues in groups.values():
        p = issues[0].project
        out.append(f"{_link(site, links, project_url, p.key, sanitize(p.key))}  "
                   f"{_link(site, links, project_url, p.key, sanitize(p.name))}")
        for i in issues:
            key = sanitize(i.key)
            summ = fit(sanitize(i.summary), SUMMARY_WIDTH).rstrip()
            out.append("  " + _link(site, links, issue_url, i.key, key) + " " * max(12 - cell_len(key), 1)
                       + fit(sanitize(i.status), 14) + " " + _link(site, links, issue_url, i.key, summ))
    if not r.complete:
        out.append("(partial result)")
    if r.truncated:
        out.append(f"(showing first {len(r.issues)} results)")
    return "\n".join(out) if out else "No issues."


def _human_ref(site, links, r: IssueRef) -> str:
    rel = f"{sanitize(r.relation)} " if r.relation else ""
    s = f"  {rel}{_link(site, links, issue_url, r.key, sanitize(r.key))}"
    return s + (f"  {_link(site, links, issue_url, r.key, sanitize(r.summary))}" if r.summary else "")


def _human_detail(i: Issue, site, links) -> str:
    L = lambda k, t: _link(site, links, issue_url, k, sanitize(t))
    out = [f"{L(i.key, i.key)}  {L(i.key, i.summary)}",
           f"Status:  {sanitize(i.status)}", f"Type:    {sanitize(i.issue_type)}",
           (f"Project: {_link(site, links, project_url, i.project.key, sanitize(i.project.key))}  "
            f"{_link(site, links, project_url, i.project.key, sanitize(i.project.name))}")]
    if i.priority:
        out.append(f"Priority: {sanitize(i.priority)}")
    if i.parent:
        out.append("Parent:" + _human_ref(site, links, i.parent))
    for title, refs in (("Subtasks:", i.subtasks), ("Links:", i.links)):
        if refs:
            out.append(title)
            out += [_human_ref(site, links, r) for r in refs]
    return "\n".join(out)


def _human_write(r: WriteResult, site, links) -> str:
    proj = _link(site, links, project_url, r.project, sanitize(r.project))
    if r.project_name:
        proj += " " + _link(site, links, project_url, r.project, sanitize(r.project_name))
    if r.key:
        head = f"Created {_link(site, links, issue_url, r.key, sanitize(r.key))} in {proj}"
    else:
        head = f"Created an issue in {proj} (key not known yet)"
    if r.state != "confirmed":
        head += f" ({sanitize(r.state)})"
    return "\n".join([head] + [sanitize(n) for n in r.notes])


def _human_fields(r: FieldList) -> str:
    where = f"{sanitize(r.project)} · {sanitize(r.type)}"
    if r.parent is not None:
        where += f" under {sanitize(r.parent)}"
    out: list[str] = [where]
    if not r.fields:
        out.append("No fields.")
    for f in r.fields:
        out.append(f"{sanitize(f.name)} ({sanitize(f.field_id)}) · {f.kind}"
                   + (" · required" if f.required else ""))
        out += [f"  {sanitize(o.name)} (id:{sanitize(o.id)})" for o in f.options]
    return "\n".join(out)


def _human_transition(r: TransitionResult, site, links) -> str:
    key = _link(site, links, issue_url, r.key, sanitize(r.key))
    if r.state == "observed":
        head = (f"{key} is {sanitize(r.status or r.to_status)} "
                "(observed — jbench cannot prove its own change did it)")
    else:
        head = f"{key}  {sanitize(r.from_status)} → {sanitize(r.to_status)}"
        if r.state != "confirmed":
            head += f" ({sanitize(r.state)})"
    return "\n".join([head] + [sanitize(n) for n in r.notes])


def describe_op(r: OpRecord) -> str:
    f = r.fields
    if r.action == "transition":
        return (f'transition {sanitize(f.get("key", "-"))} '
                f'"{sanitize(f.get("from", "-"))}" → {sanitize(f.get("to", "-"))}')
    return (f'{sanitize(r.action)} "{sanitize(f.get("summary", ""))}" '
            f'in {sanitize(f.get("project", "-"))}')


def _human_pending(r: PendingList) -> str:
    if not r.ops:
        return "No unresolved operations."
    return "\n".join(
        f"{sanitize(o.op)}  {sanitize(o.state)}  {sanitize(o.action)}  "
        f"{sanitize(o.fields.get('project', '-'))}  \"{sanitize(o.fields.get('summary', ''))}\"  "
        f"{sanitize(o.fields.get('key', '-'))}" if o.action == "create" else
        f"{sanitize(o.op)}  {sanitize(o.state)}  {describe_op(o)}" for o in r.ops)


def _human_candidates(r: Candidates, site, links) -> str:
    if not r.issues:
        return f"No candidates for {sanitize(r.op)}."
    return "\n".join(
        f"{_link(site, links, issue_url, i.key, sanitize(i.key))}  "
        f"{_link(site, links, issue_url, i.key, sanitize(i.summary))}" for i in r.issues)


def render_target(ctx: "AppContext", links_flag: str | None, output: str,
                  is_tty: bool) -> tuple[str | None, bool]:
    """(site, links) for rendering; shared by the CLI and the console. Only human output links."""
    try:
        cfg = ctx.config_or_none()
    except JbenchError as e:
        if e.category != "config_invalid":
            raise
        cfg = None  # render context only: `doctor` must still print its report
    mode = resolve_link_mode(links_flag, ctx.env, cfg.links if cfg else None)
    links = output == "human" and links_enabled(mode, is_tty, ctx.env)
    return (cfg.site_host if cfg else None), links


def render(result: Result, output: str, site: str | None, links: bool) -> str:
    if isinstance(result, (HelpText, Message)):
        return result.text
    if output == "json":
        return _json(result, site)
    if output == "csv" and isinstance(result, (IssueList, IssueDetail, ProjectList)):
        return _csv(result, site)
    if isinstance(result, IssueList):
        return _human_list(result, site, links)
    if isinstance(result, IssueDetail):
        return _human_detail(result.issue, site, links)
    if isinstance(result, ProjectList):
        if not result.projects:
            return "No projects."
        return "\n".join(
            f"{_link(site, links, project_url, p.key, sanitize(p.key))}"
            f"{' ' * max(12 - cell_len(sanitize(p.key)), 0)}  "
            f"{_link(site, links, project_url, p.key, sanitize(p.name))}" for p in result.projects)
    if isinstance(result, WriteResult):
        return _human_write(result, site, links)
    if isinstance(result, FieldList):
        return _human_fields(result)
    if isinstance(result, TransitionResult):
        return _human_transition(result, site, links)
    if isinstance(result, ContextInfo):
        if result.export_line:
            return result.export_line
        if not result.key:
            return "No working context"
        name = f" {sanitize(result.project_name)}" if result.project_name else ""
        return f"Working context: {sanitize(result.key)}{name}"
    if isinstance(result, ProjectPrefsResult):
        lines = ([sanitize(result.confirmation)] if result.confirmation else [])
        lines += [f"pinned: {sanitize(p)}" for p in result.pins] or ["no pins"]
        lines += [f"{sanitize(n)} → {sanitize(k)}" for n, k in result.aliases.items()] or ["no aliases"]
        return "\n".join(lines)
    if isinstance(result, PendingList):
        return _human_pending(result)
    if isinstance(result, Candidates):
        return _human_candidates(result, site, links)
    if isinstance(result, Opened):
        return f"{'Opened' if result.launched else 'Open in your browser:'} {sanitize(result.url)}"
    if isinstance(result, DoctorReport):
        return "\n".join(f"{'✓' if c.ok else '✗'} {sanitize(c.name)} — {sanitize(c.detail)}"
                         for c in result.checks)
    if isinstance(result, LogLines):
        return "\n".join(sanitize(ln) for ln in result.lines)
    if isinstance(result, InitDone):
        ident = result.identity
        return "\n".join([f"Signed in as {sanitize(ident.display_name)} on {sanitize(ident.site_host)}"]
                         + [sanitize(n) for n in result.notes]
                         + [f"warning: {sanitize(w)}" for w in result.warnings])
    return str(result)


def render_warnings(result: Result) -> list[str]:
    """Warning lines for results that carry them outside their main output (stderr / console)."""
    if isinstance(result, ProjectPrefsResult):
        ws = [*result.notes, *result.warnings]
    else:
        ws = (result.warnings
              if isinstance(result, (IssueList, ProjectList, WriteResult, TransitionResult,
                                     ContextInfo, Opened, FieldList)) else [])
    return [f"warning: {sanitize(w)}" for w in ws]


def render_error(err: JbenchError, as_json: bool) -> str:
    if as_json:
        extra = {k: v for k, v in err.extra.items() if k not in ("op", "candidates")}
        for k in ("op", "candidates"):
            if k in err.extra:
                v = err.extra[k]
                extra[k] = [str(x) for x in v] if k == "candidates" else str(v)
        return json.dumps({"error": {"code": int(err.code), "category": err.category,
                                     "message": sanitize(err.message), **_clean(extra)}},
                          ensure_ascii=False)
    return f"error: {sanitize(err.message)}"
