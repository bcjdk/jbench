"""Create issues (§4.5): journal before send, never resend a sent write, and every operation that
reached `sent` gets exactly one outcome line."""
import asyncio
import contextlib

from ..actionlog import ActionLog, new_op_id
from ..config import Config, update_config
from ..context import AppContext
from ..errors import Cancelled, ExitCode, JbenchError, unknown_outcome
from ..links import issue_url, sanitize
from ..outcome import CreateReport, current
from ..requests import AddRequest, FieldsRequest, SubRequest
from ..results import FieldList, WriteResult
from ..store import PendingOp
from ..ui import Ui
from .destination import Destination, create_fields, issue_types, resolve_destination
from .field_args import UnknownOption, parse_field_args, resolve_field_args
from .fields import FieldSpec, offerable, serialize
from .fields import classify as classify_fields

MARKER = "jbench.op"
MARKER_WARNING = ("this site rejects jbench's duplicate-protection marker; recovery after a lost "
                  "response will ask you to pick")
_ASSIGNEE_OPTIONS = ["Use the project's default assignee", "Leave unassigned", "Cancel"]
_REJECTED = {ExitCode.PERMISSION, ExitCode.NOT_FOUND, ExitCode.CONFLICT, ExitCode.REJECTED}


def classify(exc: BaseException) -> tuple[str, str, int]:
    """(state, reason, exit code) for anything raised by create_issue after `sent` (brief step 7)."""
    if isinstance(exc, JbenchError):
        c, cat = exc.code, exc.category
        if c == ExitCode.NETWORK and cat == "network":
            return "rejected", "not_sent", 11
        if c == ExitCode.NETWORK and cat == "rate_limited":
            return "rejected", "rate_limited", 11
        if c == ExitCode.AUTH:
            return "rejected", "redirect" if cat == "redirect_refused" else "auth", 4
        if c in _REJECTED:
            return "rejected", cat, int(c)
        return "unknown", cat, 10
    return "unknown", type(exc).__name__, 10


# The exit code classify gives each logged `rejected` reason (anything else is 8).
REJECTED_EXIT = {"auth": 4, "redirect": 4, "rate_limited": 11, "not_sent": 11,
                 "permission_denied": 5, "not_found": 6, "conflict": 7}


def _reject_reason(e: JbenchError) -> str:
    errs = e.extra.get("field_errors") or {}
    parts = (["properties_unsupported"] if "properties" in errs else []) + (
        ["assignee"] if "assignee" in errs else []) + (
        ["fields"] if set(errs) - {"properties", "assignee"} else [])
    return ",".join(parts)


async def _outcome(log: ActionLog, op: str, state: str, *, action: str = "create",
                   **fields: object) -> None:
    """An outcome line that cannot be written leaves the op `sent` in the log: report it unknown."""
    try:
        await _append(log, op, state, action=action, **fields)
    except OSError:
        raise _unknown(op) from None


def _unknown(op: str) -> JbenchError:
    err = unknown_outcome(op)
    err.extra["op"] = op
    return err


async def _append(log: ActionLog, op: str, state: str, *, action: str = "create",
                  **fields: object) -> None:
    """Append off the loop; a cancellation while appending still waits for the line to land."""
    fut = asyncio.ensure_future(asyncio.to_thread(log.append, op, action, state, **fields))
    try:
        await asyncio.shield(fut)
    except asyncio.CancelledError:
        while not fut.done():
            try:
                await asyncio.wait([fut])
            except asyncio.CancelledError:  # ponytail: repeated cancels wait for one short fsync
                pass
        fut.result()
        raise


async def _logged(log: ActionLog, op: str, state: str, res: WriteResult) -> bool:
    """A line after Jira created the issue: if it cannot be written, keep the key (exit 12)."""
    try:
        await _append(log, op, state, key=res.key)
        return True
    except OSError:
        res.warnings.append(f"created {res.key}; the action log could not be updated")
        return False


def _pending(ctx: AppContext, op: str, dest: Destination, summary: str, state, key=None,
             message: str = "") -> None:
    if ctx.store is not None:
        ctx.store.set_pending(PendingOp(op=op, project_key=dest.project.key, summary=summary,
                                        parent_key=dest.parent_key, state=state, key=key,
                                        message=message))


async def confirm(ctx: AppContext, op: str, issue_id: str, key: str,
                  assignee: str = "me") -> WriteResult:
    """Move an acknowledged create to confirmed / acked-inaccessible (one helper for create,
    reconcile and retrieval retry). Never takes write_lock."""
    store = ctx.store
    acked_at = 0.0
    if store is not None:
        acked_at = store.token()
        store.note_ack(issue_id, at=acked_at)  # before the token, so the re-read is accepted
    started = store.token() if store is not None else 0.0
    cfg = ctx.require_config()
    adapter = await ctx.adapter()
    log = await asyncio.to_thread(ctx.actionlog)
    res = WriteResult(op=op, state="acked", key=key, url=issue_url(cfg.site_host, key),
                      project=key.rsplit("-", 1)[0], assignee=assignee)
    try:
        issue = await adapter.get_issue(key)
    except asyncio.CancelledError:
        raise _acked_error(op, key) from None
    except JbenchError as e:
        if e.code in (ExitCode.PERMISSION, ExitCode.NOT_FOUND):
            res.notes.append(f"{key} was created, but you cannot view it in Jira")
            if await _logged(log, op, "acked-inaccessible", res):
                res.state = "acked-inaccessible"
        else:
            res.warnings.append(f"{key} was created, but its details could not be read: "
                                f"{sanitize(e.message)} — do not create it again")
        return _keep_pending(store, res)
    if store is not None and issue.id != issue_id:  # retrieval retry acked by key: protect the real id
        store.note_ack(issue.id, at=acked_at)
    if not await _logged(log, op, "confirmed", res):
        return _keep_pending(store, res)
    mine = issue.assignee_account_id == cfg.account_id
    res.state, res.project, res.project_name, res.assigned_to_me = (
        "confirmed", issue.project.key, issue.project.name, mine)
    if not mine:
        if issue.assignee_account_id is None:
            where = "unassigned"
        elif issue.assignee_name:
            where = f"assigned to {sanitize(issue.assignee_name)}"
        else:
            where = "assigned to someone else"
        res.notes.append(f"{key} was created {where}, so it is not on your board")
    if store is not None:
        if mine:
            store.apply_issue(started, issue)
        store.drop_pending(op)
    return res


def _keep_pending(store, res: WriteResult) -> WriteResult:
    old = next((p for p in store.pending() if p.op == res.op), None) if store is not None else None
    if old is not None:
        store.set_pending(old.model_copy(update={"state": res.state, "key": res.key}))
    return res


class CaptureService:
    def __init__(self, ctx: AppContext):
        self.ctx = ctx

    async def create(self, req: AddRequest | SubRequest, ui: Ui) -> WriteResult:
        report = CreateReport()  # facts as they happen; attached to the execution report if any
        if (execution := current()) is not None:
            execution.create = report
        rejections: list[BaseException] = []  # the rejections of sent attempts, by identity
        cancels: list[BaseException] = []  # errors made from a cancelled prompt
        try:
            return await self._create(req, ui, report, rejections, cancels)
        except BaseException as e:
            if isinstance(e, (Cancelled, asyncio.CancelledError)) or any(e is c for c in cancels):
                report.failure = "cancelled"
            elif any(e is x for x in rejections):
                report.failure = "rejected"
            else:
                report.failure = "other"
            raise

    async def _create(self, req: AddRequest | SubRequest, ui: Ui, report: CreateReport,
                      rejections: list[BaseException], cancels: list[BaseException]) -> WriteResult:
        ctx = self.ctx
        gen = ctx.generation  # D7: refuse to send across a reset
        cfg = ctx.require_config()
        adapter = await ctx.adapter()
        log = await asyncio.to_thread(ctx.actionlog)
        dest = await resolve_destination(
            ctx=ctx, adapter=adapter, cfg=cfg, ui=ui, project=getattr(req, "project", None),
            parent=getattr(req, "parent", None), type_name=req.type,
            project_is_key=getattr(req, "project_is_key", False), log=log)
        await self._duplicate_guard(log, req, dest, ui)

        proj, type_id = dest.project.key, dest.issuetype.id
        meta = await create_fields(adapter, ctx, proj, type_id)
        args = parse_field_args(req.fields)
        try:
            given = resolve_field_args(args, meta)
        except UnknownOption:  # an option added in Jira since the cache was filled: refetch once
            meta = await create_fields(adapter, ctx, proj, type_id, refresh=True)
            given = resolve_field_args(args, meta)
        try:  # all validation happens here, before anything is asked, logged or sent
            supplied = {sp.field_id: serialize(sp, raw) for sp, raw in given}
        except ValueError as e:
            raise JbenchError(ExitCode.USAGE, "invalid_field", str(e)) from None
        specs, unsupported = classify_fields(meta)
        if unsupported:
            raise _unsupported(proj, [f.name for f in unsupported])
        specs = [sp for sp in specs if sp.field_id not in supplied]
        extra = {**supplied, **(await self._ask(ui, proj, type_id, specs) if specs else {})}
        field_ids = ",".join(sorted(supplied))

        mode = req.assignee
        marker = cfg.capabilities.get("create_properties") is not False
        warnings: list[str] = []
        extra_round = False  # Jira may name missing fields once more (§6.6); then we stop
        while True:
            fields = {"project": {"key": proj}, "issuetype": {"id": type_id},
                      "summary": req.summary, **extra}
            if dest.parent_key:
                fields["parent"] = {"key": dest.parent_key}
            if mode == "me":
                fields["assignee"] = {"accountId": cfg.account_id}
            elif mode == "none":
                fields["assignee"] = None
            op = new_op_id()
            try:
                issue_id, key = await self._send(op, gen, dest, req.summary, mode, fields, marker,
                                                 field_ids, report, rejections)
            except JbenchError as e:
                errs = e.extra.get("field_errors") or {}
                if e.code != ExitCode.REJECTED or not errs:
                    raise
                # step 6/8: fix everything Jira named in one pass, then send one new operation
                if "properties" in errs:
                    if not marker:
                        raise _verbatim(e, rejections) from None
                    marker = False
                    warnings.append(MARKER_WARNING)
                    await self._save_no_properties()
                if "assignee" in errs:
                    if mode != "me":
                        raise _verbatim(e, rejections) from None
                    mode = await _rejected_on_cancel(self._assignee_fallback(ui, e, rejections), cancels)
                named = [k for k in errs if k not in ("properties", "assignee")]
                if named:
                    supplied = set(extra) | {"summary", "project", "issuetype", "parent"}
                    if extra_round or any(k in supplied for k in named):  # loop guard
                        if "issuetype" in named:  # the type may have gone: refetch for next time
                            await issue_types(adapter, ctx, proj, refresh=True)
                            await create_fields(adapter, ctx, proj, type_id, refresh=True)
                        raise _verbatim(e, rejections) from None
                    known = {f.field_id: f for f in ctx.field_cache.get((proj, type_id), [])}
                    if any(k not in known for k in named):  # metadata may be stale: refetch once
                        known = {f.field_id: f for f in
                                 await create_fields(adapter, ctx, proj, type_id, refresh=True)}
                    more, _ = classify_fields([
                        known[k].model_copy(update={"required": True, "has_default": False})
                        for k in named if k in known])
                    ok = {sp.field_id for sp in more}  # anything else (incl. reporter) we can't fill
                    bad_names = [known[k].name if k in known else k for k in named if k not in ok]
                    if bad_names:
                        raise _unsupported(proj, bad_names) from None
                    extra.update(await _rejected_on_cancel(self._ask(ui, proj, type_id, more), cancels))
                    extra_round = True
                continue
            try:
                res = await confirm(ctx, op, issue_id, key, mode)
            except asyncio.CancelledError:
                raise _acked_error(op, key) from None
            res.warnings[:0] = [*dest.notes, *warnings]
            return res

    async def _duplicate_guard(self, log: ActionLog, req, dest: Destination, ui: Ui) -> None:
        summary, parent = sanitize(req.summary), dest.parent_key or "-"
        for r in await asyncio.to_thread(log.unresolved):
            f = r.fields
            if (r.action != "create" or f.get("project") != dest.project.key
                    or f.get("summary") != summary or f.get("parent", "-") != parent
                    or req.new_despite_unknown == r.op):
                continue
            if ui.interactive and await ui.confirm(
                    f"An earlier create of this task has an unknown outcome (op {r.op}). "
                    "Create another anyway?"):
                continue
            raise _unknown(r.op)

    async def _ask(self, ui: Ui, proj: str, type_id: str,
                   specs: list[FieldSpec]) -> dict[str, object]:
        values = self.ctx.field_values.setdefault((proj, type_id), {})
        raw = await ui.ask_fields(proj, specs, values)  # in place: a cancelled prompt keeps typed text
        values.update(raw)
        try:
            return {s.field_id: serialize(s, raw.get(s.field_id, "")) for s in specs}
        except ValueError as e:
            raise JbenchError(ExitCode.USAGE, "invalid_field", str(e)) from None

    async def _assignee_fallback(self, ui: Ui, e: JbenchError,
                                 rejections: list[BaseException]) -> str:
        why = sanitize(e.extra["field_errors"]["assignee"])
        if not ui.interactive:
            hint = JbenchError(ExitCode.REJECTED, "assignee_rejected",
                               f"{why} — retry with --assignee default or --assignee none")
            rejections.append(hint)  # still Jira's rejection of the sent attempt
            raise hint
        i = await ui.choose(f"Jira rejected assigning it to you: {why}", _ASSIGNEE_OPTIONS)
        if i == 2:
            raise _verbatim(e, rejections)
        return "default" if i == 0 else "none"

    async def _save_no_properties(self) -> None:
        cfg = self.ctx.require_config()

        def change(c: Config) -> Config:
            return c.model_copy(update={"capabilities": {**c.capabilities, "create_properties": False}})
        self.ctx.set_config(change(cfg))
        with contextlib.suppress(Exception):  # best-effort: re-learned on the next create
            await asyncio.to_thread(update_config, cfg, change)

    async def _send(self, op: str, gen: int, dest: Destination, summary: str, mode: str,
                    fields: dict, marker: bool, field_ids: str = "",
                    report: CreateReport | None = None,
                    rejections: list[BaseException] | None = None) -> tuple[str, str]:
        """Lock held only from `sent` to the outcome line; no prompts in here."""
        ctx = self.ctx
        report = report if report is not None else CreateReport()
        rejections = rejections if rejections is not None else []
        async with ctx.write_lock:
            if ctx.generation != gen:
                raise JbenchError(ExitCode.AUTH, "identity_changed",
                                  "the jbench account changed before sending; nothing was sent — "
                                  "check the account and try again")
            if ctx.identity_blocked:
                raise JbenchError(ExitCode.AUTH, "identity_mismatch", ctx.identity_blocked)
            adapter = await ctx.adapter()
            log = await asyncio.to_thread(ctx.actionlog)
            try:
                await _append(log, op, "sent", project=dest.project.key, type=dest.issuetype.name,
                              parent=dest.parent_key, assignee=mode, summary=summary,
                              **({"fields": field_ids} if field_ids else {}))
            except asyncio.CancelledError:  # the line landed, the POST never started
                try:  # nothing reached Jira: no attempt, unless the log cannot say so
                    await _append(log, op, "rejected", reason="not_sent")
                except BaseException:
                    report.sent(op)
                    raise
                raise
            report.sent(op)
            ctx.sent_ops.append(op)
            _pending(ctx, op, dest, summary, "sent")

            async def outcome(state: str, **f: object) -> None:
                try:
                    await _outcome(log, op, state, **f)
                except JbenchError:  # the log still says `sent`: so must the card
                    _pending(ctx, op, dest, summary, "unknown", message="outcome unknown")
                    raise
            try:
                result = await adapter.create_issue(
                    fields, [{"key": MARKER, "value": {"op": op}}] if marker else None)
            except BaseException as e:
                state, reason, _ = classify(e)
                if state == "rejected" and isinstance(e, JbenchError):
                    reason = _reject_reason(e) or reason
                if state == "unknown":
                    _pending(ctx, op, dest, summary, "unknown", message="outcome unknown")
                # Jira's answer is a fact even if the log line for it cannot be written
                (report.unknown if state == "unknown" else report.rejected)(op)
                await outcome(state, reason=reason)
                if state == "unknown":
                    raise _unknown(op) from None
                if ctx.store is not None:
                    ctx.store.drop_pending(op)
                rejections.append(e)
                raise
            issue_id, key = result
            report.created(op, key)  # before confirming or logging, which may still raise
            try:
                await outcome("acked", key=key)
            except asyncio.CancelledError:
                _pending(ctx, op, dest, summary, "acked", key=key)
                raise _acked_error(op, key) from None
            _pending(ctx, op, dest, summary, "acked", key=key)
        return issue_id, key


def _acked_error(op: str, key: str) -> JbenchError:
    """Cancelled after Jira acknowledged: exit 12, never 130 and never a resubmit."""
    return JbenchError(ExitCode.ACKED_DETAILS_UNAVAILABLE, "acked",
                       f"{key} was created; its details were not retrieved — do not create it again",
                       op=op)


async def _rejected_on_cancel(prompt, cancels: list[BaseException] | None = None):
    """A prompt after a rejected send: cancelling it is the "Cancel" choice (exit 8), not 130."""
    try:
        return await prompt
    except Cancelled:
        err = JbenchError(ExitCode.REJECTED, "rejected",
                          "cancelled — the earlier create was rejected; nothing was created")
        if cancels is not None:
            cancels.append(err)
        raise err from None


def _verbatim(e: JbenchError, rejections: list[BaseException] | None = None) -> JbenchError:
    out = JbenchError(e.code, e.category, sanitize(e.message))
    if rejections is not None and any(e is x for x in rejections):
        rejections.append(out)
    return out


def _unsupported(proj: str, names: list[str]) -> JbenchError:
    return JbenchError(ExitCode.NEEDS_INPUT, "unsupported_fields",
                       f"{proj} needs fields jbench can't fill ({', '.join(sanitize(n) for n in names)}); "
                       f"create it in Jira: jbench open {proj}")


async def list_fields(ctx: AppContext, req: FieldsRequest, ui: Ui) -> FieldList:
    """Read-only: what --field accepts for the destination, in createmeta order."""
    cfg = ctx.require_config()
    adapter = await ctx.adapter()
    dest = await resolve_destination(ctx=ctx, adapter=adapter, cfg=cfg, ui=ui,
                                     project=req.project, parent=req.parent,
                                     type_name=req.type, project_is_key=req.project_is_key)
    meta = await create_fields(adapter, ctx, dest.project.key, dest.issuetype.id)
    required, _unsupported = classify_fields(meta)
    by_id = {s.field_id: s for s in (*offerable(meta), *required)}
    return FieldList(project=dest.project.key, type=dest.issuetype.name,
                     type_id=dest.issuetype.id, parent=dest.parent_key,
                     fields=[by_id[f.field_id] for f in meta if f.field_id in by_id],
                     warnings=list(dest.notes))
