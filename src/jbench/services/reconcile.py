"""Reconcile creates whose outcome is unknown (§6.5): an op is confirmed only by its `jbench.op`
marker or by the user's explicit pick, and is never created again without being asked."""
import asyncio
import math
from collections.abc import Callable, Sequence
from datetime import UTC, datetime

from ..actionlog import ActionLog, OpRecord
from ..context import AppContext
from ..errors import ExitCode, JbenchError
from ..links import PROJECT_RE, sanitize
from ..models import Issue
from ..outcome import REPORT, ExecReport, ReconcileKind, ReconcileReport, current
from ..requests import AddRequest, SubRequest
from ..results import Message, Result, WriteResult
from ..ui import Ui
from .capture import MARKER, CaptureService, _append, confirm
from .transition import reconcile_transition

DELAYS: tuple[float, ...] = (0, 10, 10, 10)  # ~30 s for Jira's search index to catch up
_PAGES = 2
_TS = "%Y-%m-%dT%H:%M:%SZ"
_CREATE_AGAIN = "None of these — create it again"


def _again_label(op: OpRecord, ctx: AppContext) -> str | None:
    """With dropped fields the choice names them; None keeps today's wording."""
    ids = op.fields.get("fields")
    if not ids:
        return None
    fids = ids.split(",")
    f = op.fields
    names: dict[str, str] = {}
    for t in ctx.type_cache.get(f.get("project", ""), []):
        if t.name == f.get("type", ""):
            names = {fm.field_id: fm.name for fm in ctx.field_cache.get((f["project"], t.id), [])}
            break
    if not names:  # type name may be uncached: any cached metadata for the project knows the id
        for (project, _), fields in ctx.field_cache.items():
            if project == f.get("project", ""):
                names.update({fm.field_id: fm.name for fm in fields})
    label = ", ".join(sanitize(names.get(i) or i) for i in fids)
    return f"Create again without {label}? Add them in Jira afterwards"


def _mark(kind: ReconcileKind, **kw: str | None) -> None:
    """Record the positive result on the execution's report, if there is one."""
    ex = current()
    if ex is not None and ex.reconcile is not None:
        ex.reconcile.kind = kind
        for k, v in kw.items():
            setattr(ex.reconcile, k, v)


def window_jql(project: str, sent_ts: str, now: datetime) -> str:
    """Relative window: an absolute date would be read in the user's Jira profile timezone."""
    sent = datetime.strptime(sent_ts, _TS).replace(tzinfo=UTC)
    n = math.ceil(max((now - sent).total_seconds(), 0) / 60) + 2
    return (f"project = {project} AND creator = currentUser() AND created >= -{n}m "
            "ORDER BY created DESC")


async def run(op_id: str, ctx: AppContext, ui: Ui) -> Result:
    """`reconcile OP`: look the op up in the action log and do what its state allows."""
    if (ex := current()) is not None:
        ex.reconcile = ReconcileReport(op=op_id)
    log = await asyncio.to_thread(ctx.actionlog)
    r = (await asyncio.to_thread(log.operations)).get(op_id)
    if r is None:
        raise JbenchError(ExitCode.NOT_FOUND, "not_found", f"no operation {op_id} in the action log")
    if r.action not in ("create", "transition"):
        raise JbenchError(ExitCode.USAGE, "usage",
                          f"operation {op_id} is a {sanitize(r.action)} event, not a create "
                          "or a status change")
    if r.state in ("sent", "unknown", "acked"):
        if r.action == "transition":
            return await reconcile_transition(r, ctx=ctx, ui=ui)
        return await reconcile(r, ctx=ctx, ui=ui)
    if r.action == "create":
        if r.state in ("confirmed", "acked-inaccessible"):
            _mark("already_created")
        elif r.state in ("abandoned", "rejected"):
            _mark("already_failed")
    return Message(text=f"operation {op_id} is already {sanitize(r.state)} "
                        f"({sanitize(r.fields.get('key', '-'))})")


async def reconcile(op: OpRecord, *, ctx: AppContext, ui: Ui,
                    sleep: Callable[[float], object] = asyncio.sleep,
                    delays: Sequence[float] | None = None,
                    now: Callable[[], datetime] | None = None) -> WriteResult:
    f = op.fields
    assignee = f.get("assignee", "me")
    assignee = assignee if assignee in ("me", "default", "none") else "me"
    if op.state == "acked":  # key known: retry retrieval only, never resubmit
        # ponytail: the log keeps the key, not the issue id; the key stands in for note_ack
        res = await confirm(ctx, op.op, f["key"], f["key"], assignee)
        _mark("found", new_key=res.key)
        return res
    project = f.get("project", "")
    if not PROJECT_RE.fullmatch(project):
        raise JbenchError(ExitCode.INTERNAL, "internal",
                          f"operation {op.op} has no valid project in the action log")
    adapter = await ctx.adapter()
    log = await asyncio.to_thread(ctx.actionlog)
    others = await asyncio.to_thread(log.keys_of_other_ops, op.op)
    clock = now or (lambda: datetime.now(UTC))
    seen: dict[str, Issue] = {}
    truncated = False  # some poll stopped at the page cap: absence proves nothing
    for d in DELAYS if delays is None else delays:
        await sleep(d)
        jql = window_jql(project, op.first_ts, clock())
        found: list[Issue] = []
        token = None
        for _ in range(_PAGES):  # ponytail: 200 newest creations per poll; page on if users outrun it
            page = await adapter.search(jql, token, 100)
            found += page.issues
            if page.is_last or not page.next_page_token:
                break
            token = page.next_page_token
        else:
            truncated = True
        for i in found:
            if i.key in others or i.key in seen:
                continue
            seen[i.key] = i
            try:
                mark = await adapter.get_issue_property(i.key, MARKER)
            except JbenchError as e:
                if e.code in (ExitCode.PERMISSION, ExitCode.NOT_FOUND):
                    continue
                raise
            if isinstance(mark, dict) and mark.get("op") == op.op:
                return await _found(ctx, log, op, i, "marker", assignee)

    # Summary/parent only rank what the marker could not prove; they never confirm.
    summary, parent = f.get("summary", ""), f.get("parent", "-")
    cands = sorted(seen.values(), key=lambda i: (
        sanitize(i.summary) != summary, (i.parent.key if i.parent else "-") != parent,
        -(i.created.timestamp() if i.created else 0)))
    if cands:
        if not ui.interactive:
            _mark("unresolved")
            raise JbenchError(
                ExitCode.UNKNOWN_OUTCOME, "unknown_outcome",
                f"no issue carries operation {op.op}'s marker; possible matches: "
                f"{', '.join(i.key for i in cands)} — run `jbench reconcile {op.op}` "
                "interactively to choose", op=op.op, candidates=[i.key for i in cands])
        pick = await ui.choose("Is one of these the task you created?",
                               [*map(_label, cands),
                                *([] if truncated else [_again_label(op, ctx) or _CREATE_AGAIN]),
                                "Decide later"])
        if pick < len(cands):
            i = cands[pick]
            return await _found(ctx, log, op, i, "user_confirmed", assignee)
        if pick == len(cands) and not truncated:
            return await _create_again(op, ctx, ui, assignee)
        _mark("unresolved")
        raise _still_unknown(op.op)
    if truncated:
        if ui.interactive:
            await ui.choose(f"The search in {project} was truncated, so jbench cannot tell whether "
                            "it was created; its outcome stays unknown.", ["Decide later"])
        _mark("unresolved")
        raise JbenchError(ExitCode.UNKNOWN_OUTCOME, "unknown_outcome",
                          f"the search in {project} was truncated (more than {_PAGES * 100} recent "
                          f"issues); the outcome of operation {op.op} stays unknown — check Jira, "
                          f"then run `jbench reconcile {op.op}`", op=op.op, candidates=[])
    if ui.interactive and await ui.choose(
            f"Nothing matching was found in {project}. Jira search can lag; create it again?",
            [_again_label(op, ctx) or "Create it again", "Decide later"]) == 0:
        return await _create_again(op, ctx, ui, assignee)
    _mark("unresolved")
    raise JbenchError(ExitCode.UNKNOWN_OUTCOME, "unknown_outcome",
                      f"Nothing matching was found in {project} for operation {op.op}. Jira search "
                      f"can lag — run `jbench reconcile {op.op}` again later",
                      op=op.op, candidates=[])


async def _found(ctx: AppContext, log: ActionLog, op: OpRecord, i: Issue, reason: str,
                 assignee: str) -> WriteResult:
    warning = None
    try:
        await _append(log, op.op, "acked", key=i.key, reason=reason)
    except OSError:
        warning = f"{i.key} found; the action log could not be updated"
    res = await confirm(ctx, op.op, i.id, i.key, assignee)
    _mark("found", new_key=i.key)
    if warning:
        res.warnings.append(warning)
    return res


def _label(i: Issue) -> str:
    at = i.created.astimezone().strftime("%H:%M") if i.created else "?"
    return f"{sanitize(i.key)}  {sanitize(i.summary)}  (created {at})"


def _still_unknown(op: str) -> JbenchError:
    return JbenchError(ExitCode.UNKNOWN_OUTCOME, "unknown_outcome",
                       f"operation {op} is still unknown — run `jbench reconcile {op}` when ready",
                       op=op)


async def _create_again(op: OpRecord, ctx: AppContext, ui: Ui, assignee: str) -> WriteResult:
    """The user chose to create it again: a new operation from the logged fields. The old op is
    abandoned only once its replacement was sent, so a create that fails before sending leaves
    it unresolved. Runs outside write_lock (CaptureService takes it itself)."""
    f = op.fields
    common = {"summary": f.get("summary", ""), "type": None if f.get("type", "-") == "-" else f["type"],
              "assignee": assignee, "new_despite_unknown": op.op}
    parent = f.get("parent", "-")
    req = (SubRequest(parent=parent, **common) if parent != "-"
           else AddRequest(project=f["project"], project_is_key=True, **common))
    sent_before = len(ctx.sent_ops)
    warning = None
    child = ExecReport()  # the inner create reports apart from the reconcile it belongs to
    token = REPORT.set(child)
    try:
        res = await CaptureService(ctx).create(req, ui)
    finally:
        REPORT.reset(token)
        if len(ctx.sent_ops) > sent_before:
            log = await asyncio.to_thread(ctx.actionlog)
            try:
                await _append(log, op.op, "abandoned", reason="create_again")
                if ctx.store is not None:
                    ctx.store.drop_pending(op.op)
            except OSError:  # the old op stays unresolved; never lose the new create's result
                warning = f"could not mark {op.op} as abandoned in the action log"
        if warning is None:  # an unresolved A keeps its snapshot: no positive kind then
            _mark_again(child)
    if warning:
        res.warnings.append(warning)
    return res


def _mark_again(child: ExecReport) -> None:
    c = child.create
    if c is None:
        return
    if c.kind == "created":
        _mark("again_created", new_op=c.op, new_key=c.key)
    elif c.kind == "uncertain":
        _mark("again_uncertain", new_op=c.op)
    elif not c.attempts:
        _mark("again_not_sent")
    elif c.failure in ("rejected", "cancelled"):
        _mark("again_rejected", new_op=next(reversed(c.attempts)))  # the replacement's last attempt
