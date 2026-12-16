"""Where a new issue goes (§4.4): explicit arguments, then working context, then the configured
inbox, then an interactive picker. A candidate that fails validation is an error naming it; the
next step is never tried."""
import asyncio
import contextlib
import difflib
import unicodedata
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel

from ..config import Config, update_config
from ..context import AppContext
from ..errors import ExitCode, JbenchError, NeedsInput
from ..jira.adapter import JiraAdapter
from ..links import ISSUE_RE, PROJECT_RE, sanitize
from ..models import FieldMeta, IssueTypeMeta, Project
from ..ui import Ui

SEARCH = "Search all projects…"
NO_DESTINATION = ("no destination: use -p KEY, set a context (jbench context KEY) "
                  "or configure capture.inbox")


class Destination(BaseModel, frozen=True):
    project: Project
    issuetype: IssueTypeMeta
    parent_key: str | None
    parent_kind: Literal["none", "subtask", "epic_child"]

    def label(self) -> str:
        kind = sanitize(self.issuetype.name)
        if self.parent_kind == "subtask":
            return f"NEW · {kind} of {self.parent_key}"
        if self.parent_kind == "epic_child":
            return f"NEW · {kind} under epic {self.parent_key}"
        return f"NEW · {kind} in {self.project.key} {sanitize(self.project.name)}"


_BAD_CATEGORIES = {"Cc", "Cf", "Zl", "Zp"}  # control, format (ZWSP, bidi), line/paragraph separators
_MAX_PAGES = 100


def normalise_project(s: str) -> str:
    """Syntactic check of a project key or name, before any request. Key-shaped ASCII input is
    upper-cased (keys are case-insensitive); anything else is kept as typed, outer spaces stripped."""
    t = s.strip()
    if not t or len(t) > 255 or any(unicodedata.category(c) in _BAD_CATEGORIES for c in t):
        raise JbenchError(ExitCode.USAGE, "usage", f"invalid project key or name: {sanitize(s)!r}")
    key = t.upper()
    return key if t.isascii() and PROJECT_RE.fullmatch(key) else t


def _fold(s: str) -> str:
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", s.strip()).casefold())


async def _all_projects(adapter: JiraAdapter, query: str | None) -> list[Project]:
    out: list[Project] = []
    start = 0
    for _ in range(_MAX_PAGES):
        page, last = await adapter.list_projects(start, query)
        out += page
        if last or not page:
            break
        start += len(page)
    return out


def _named(projects: list[Project], name: str) -> list[Project]:
    want = _fold(name)  # a hit's key goes to the log, JQL and a shell line: it must be well-formed
    return [p for p in projects if _fold(p.name) == want and PROJECT_RE.fullmatch(p.key)]


def _listing(projects: list[Project]) -> str:
    return "; ".join(_option(p) for p in projects)


async def resolve_project(adapter: JiraAdapter, ref: str,
                          source: Literal["-p", "context"] | None = None) -> tuple[Project, bool]:
    """A project key or its exact whole name (casefold + NFC, outer spaces ignored) -> (project,
    found_by_key). The name only ever travels as the project/search `query` parameter; Jira's
    answer is a pre-filter and equality is decided here. `source` marks a write destination: a
    key-shaped input is then also checked against other projects' names (key/name clash)."""
    text = normalise_project(ref)
    if PROJECT_RE.fullmatch(text):
        try:
            proj = await (_validated(adapter, text, source) if source else adapter.get_project(text))
        except JbenchError as e:
            if e.code != ExitCode.NOT_FOUND:
                raise  # 403 keeps today's permission error
        else:
            if source:
                others = [p for p in _named(await _all_projects(adapter, text), text)
                          if p.key != proj.key]
                if others:
                    raise JbenchError(ExitCode.USAGE, "ambiguous_project",
                                      f"{text!r} is the key of {_option(proj)} and the name of "
                                      f"{_listing(others)} — pass the key you mean")
            return proj, True
    query = unicodedata.normalize("NFC", text)
    seen = await _all_projects(adapter, query)
    hits = _named(seen, text)
    if not hits:  # Jira's own matching may differ from casefold/NFC: check the full list once
        seen = await _all_projects(adapter, None)
        hits = _named(seen, text)
    if len(hits) > 1:
        raise JbenchError(ExitCode.USAGE, "ambiguous_project",
                          f"several projects are named {sanitize(text)!r}: {_listing(hits)} "
                          "— pass the key you mean")
    if hits:
        return hits[0], False
    if ISSUE_RE.fullmatch(text.upper()):  # an issue key passed as a project stays a usage error
        raise JbenchError(ExitCode.USAGE, "usage", f"invalid project key: {sanitize(text)!r} "
                          "(an issue key, and no project has that name)")
    want = _fold(text)
    close = set(difflib.get_close_matches(want, [_fold(p.name) for p in seen], n=5))
    similar = sorted((p for p in seen if want in _fold(p.name) or _fold(p.name) in close),
                     key=lambda p: want not in _fold(p.name))[:5]
    hint = f"; similar: {_listing(similar)}" if similar else ""
    raise JbenchError(ExitCode.NOT_FOUND, "not_found",
                      f"no project has the key or name {sanitize(text)!r}{hint}")


def _normalise_issue(s: str) -> str:
    key = s.strip().upper()
    if not ISSUE_RE.fullmatch(key):
        raise JbenchError(ExitCode.USAGE, "usage", f"invalid issue key: {sanitize(s)!r}")
    return key


async def issue_types(adapter: JiraAdapter, ctx: AppContext, project: str,
                      refresh: bool = False) -> list[IssueTypeMeta]:
    if refresh or project not in ctx.type_cache:
        ctx.type_cache[project] = await adapter.issue_types(project)
    return ctx.type_cache[project]


async def create_fields(adapter: JiraAdapter, ctx: AppContext, project: str, type_id: str,
                        refresh: bool = False) -> list[FieldMeta]:
    """Create-form fields, cached per session. Callers refetch (refresh=True) once when Jira
    rejects a create for a type- or field-related reason."""
    k = (project, type_id)
    if refresh or k not in ctx.field_cache:
        ctx.field_cache[k] = await adapter.create_fields(project, type_id)
    return ctx.field_cache[k]


async def _validated(adapter: JiraAdapter, key: str, source: str) -> Project:
    prefix = {"-p": f"project {key}", "context": f"context {key}",
              "env": f"JBENCH_CONTEXT {key}",
              "inbox": f"inbox {key} is not available"}[source]
    try:
        return await adapter.get_project(key)
    except JbenchError as e:
        if e.code == ExitCode.PERMISSION:
            reason = "you cannot create issues there"
        elif e.code == ExitCode.NOT_FOUND:
            reason = "project not found or not accessible"
        else:
            raise
        raise JbenchError(e.code, "destination_invalid", f"{prefix}: {reason}") from e


async def _search(adapter: JiraAdapter, ui: Ui) -> str:
    query = (await ui.ask_text("Project search")).strip().lower()
    found: list[Project] = []
    start, last = 0, False
    while not last:
        page, last = await adapter.list_projects(start)
        start += len(page)
        last = last or not page
        found += [p for p in page if _subseq(query, p.key.lower())
                  or _subseq(query, p.name.lower())]
    if not found:
        raise JbenchError(ExitCode.NOT_FOUND, "not_found",
                          f"no project matches {sanitize(query)!r}")
    total, found = len(found), found[:20]  # ponytail: cap of 20 options, user refines the query
    title = "Which project?" + (f" (showing 20 of {total} — refine the search)" if total > 20 else "")
    return found[await ui.choose(title, [_option(p) for p in found])].key


def _subseq(needle: str, hay: str) -> bool:
    it = iter(hay)
    return all(c in it for c in needle)


def _option(p: Project) -> str:
    return f"{p.key}  {sanitize(p.name)}"


async def _pick_project(adapter: JiraAdapter, ui: Ui, relevant: list[Project],
                        recent: Sequence[str]) -> str:
    if not ui.interactive:
        raise NeedsInput(NO_DESTINATION)
    keys = [p.key for p in relevant]
    options = [_option(p) for p in relevant]
    for k in recent:
        if k not in keys:
            keys.append(k)
            options.append(k)
    i = await ui.choose("Create in which project?", [*options, SEARCH])
    return keys[i] if i < len(keys) else await _search(adapter, ui)


async def _choose_type(adapter: JiraAdapter, cfg: Config, ctx: AppContext, ui: Ui,
                       project: str, subtask: bool, type_name: str | None) -> IssueTypeMeta:
    def eligible(types: list[IssueTypeMeta]) -> list[IssueTypeMeta]:
        return [t for t in types if t.subtask == subtask
                and (subtask or t.hierarchy_level in (0, None))]

    cached = project in ctx.type_cache
    elig = eligible(await issue_types(adapter, ctx, project))
    if type_name is not None:
        want = type_name.strip().lower()
        hit = [t for t in elig if t.name.lower() == want]
        if not hit and cached:  # the cache may predate a new type: refetch once
            elig = eligible(await issue_types(adapter, ctx, project, refresh=True))
            hit = [t for t in elig if t.name.lower() == want]
        if not hit:
            names = ", ".join(sanitize(t.name) for t in elig) or "none"
            raise JbenchError(ExitCode.REJECTED, "no_issue_type",
                              f"{project} has no {'sub-task ' if subtask else ''}issue type "
                              f"{sanitize(type_name)!r} (available: {names})")
        return hit[0]
    if not elig:
        raise JbenchError(ExitCode.REJECTED, "no_issue_type",
                          f"{project} has no issue type usable for "
                          f"{'sub-tasks' if subtask else 'new issues'}")
    mem = f"{project}:subtask" if subtask else project
    remembered = cfg.capture.issue_types.get(mem)
    for t in elig:
        if t.id == remembered:
            return t
    if len(elig) == 1:
        return elig[0]
    if not subtask:
        tasks = [t for t in elig if t.name.lower() == "task"]
        if len(tasks) == 1:
            return tasks[0]
    chosen = elig[await ui.choose(f"Issue type in {project}?", [sanitize(t.name) for t in elig])]
    with contextlib.suppress(Exception):  # remembering is best-effort, never fails the create
        new = await asyncio.to_thread(
            update_config, cfg, lambda c: c.model_copy(update={"capture": c.capture.model_copy(
                update={"issue_types": {**c.capture.issue_types, mem: chosen.id}})}))
        if new is not None:
            ctx.set_config(new)  # the running session sees it without a reset
    return chosen


async def resolve(*, adapter: JiraAdapter, cfg: Config, ctx: AppContext, ui: Ui,
                  project: str | None, parent: str | None, type_name: str | None,
                  relevant: list[Project], recent: Sequence[str] = ()) -> Destination:
    explicit_proj = (await resolve_project(adapter, project, "-p"))[0] if project is not None else None
    explicit = explicit_proj.key if explicit_proj else None
    parent_key, kind, subtask = None, "none", False
    if parent is not None:
        parent_key = _normalise_issue(parent)
        issue = await adapter.get_issue(parent_key)
        if explicit is not None and explicit != issue.project.key:
            raise JbenchError(ExitCode.USAGE, "conflict_destination",
                              f"parent {parent_key} is in {issue.project.key}, "
                              f"but -p {explicit} was given")
        if issue.hierarchy_level == 0:
            kind, subtask = "subtask", True
        elif issue.hierarchy_level == 1:
            kind = "epic_child"
        elif issue.hierarchy_level == -1:
            raise JbenchError(ExitCode.USAGE, "parent_invalid",
                              f"{parent_key} is a sub-task; sub-tasks cannot have children")
        else:
            raise JbenchError(ExitCode.REJECTED, "parent_invalid",
                              f"{parent_key} cannot be a parent here (hierarchy level "
                              f"{issue.hierarchy_level if issue.hierarchy_level is not None else 'unknown'})")
        proj = issue.project
    elif explicit_proj is not None:
        proj = explicit_proj
    elif ctx.context_error:
        raise JbenchError(ExitCode.USAGE, "usage", ctx.context_error)
    elif ctx.working_context:
        proj = await _validated(adapter, ctx.working_context,
                                "context" if ctx.context_source == "command" else "env")
    elif cfg.capture.inbox:
        proj = await _validated(adapter, cfg.capture.inbox, "inbox")
    else:
        picked = await _pick_project(adapter, ui, relevant, recent)
        proj = await adapter.get_project(picked)
    itype = await _choose_type(adapter, cfg, ctx, ui, proj.key, subtask, type_name)
    return Destination(project=proj, issuetype=itype, parent_key=parent_key, parent_kind=kind)
