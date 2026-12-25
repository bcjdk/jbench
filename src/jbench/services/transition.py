"""Status transitions: target matching, labels and the single auto-run gate, and the service that
sends them (§4.5): journal before send, never resend, every sent op gets exactly one outcome line."""
import asyncio
import unicodedata
from typing import NamedTuple

from ..actionlog import ActionLog, OpRecord, new_op_id
from ..context import AppContext
from ..errors import Cancelled, ExitCode, JbenchError
from ..links import ISSUE_RE, issue_url, sanitize
from ..models import Issue, TransitionMeta
from ..requests import StatusRequest
from ..results import TransitionResult
from ..store import StatusMark
from ..ui import Ui
from .capture import REJECTED_EXIT, _append, _outcome, _unknown, classify
from .fields import FieldSpec, serialize
from .fields import classify as classify_fields

_ROUNDS = 3  # conflict rounds before giving up (T7)


def normalise_target(v: str) -> str:
    return unicodedata.normalize("NFC", v.strip()).casefold()


class Match(NamedTuple):
    cands: list[TransitionMeta]
    auto: bool


def same_status(a_id: str | None, a_name: str, b_id: str | None, b_name: str) -> tuple[bool, bool]:
    """The one rule for "same status": ids when both are known, else names. (same, certain)."""
    if a_id is not None and b_id is not None:
        return a_id == b_id, True
    return normalise_target(a_name) == normalise_target(b_name), False


def eligible(issue: Issue, ts: list[TransitionMeta]) -> tuple[list[TransitionMeta], bool]:
    """Transitions that leave the issue's current status, and whether any comparison was uncertain
    (a name-only comparison never permits an unattended send)."""
    out: list[TransitionMeta] = []
    uncertain = False
    for t in ts:
        same, certain = same_status(issue.status_id, issue.status, t.to_status_id, t.to_status)
        uncertain = uncertain or not certain
        if not same:
            out.append(t)
    return out, uncertain


def match(transitions: list[TransitionMeta], target: str | None, done: bool,
          veto: bool | None = None) -> Match:
    """`veto` (done only): an unknown-category transition exists on Jira's full list; by default it
    is computed from `transitions`."""
    if done:
        if target is not None:
            raise ValueError("target and done are mutually exclusive")
        if veto is None:
            veto = any(t.to_category == "unknown" for t in transitions)
        if veto:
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


def _line(t: TransitionMeta) -> str:
    """The destination alone when the transition is named after it, else `name → destination`."""
    if normalise_target(t.name) == normalise_target(t.to_status):
        return sanitize(t.to_status)
    return f"{sanitize(t.name)} → {sanitize(t.to_status)}"


def label(t: TransitionMeta, specs: list[FieldSpec]) -> str:
    out = _line(t)
    if specs:
        out += f" (needs: {', '.join(sanitize(s.name) for s in specs)})"
    return out


def available_text(transitions: list[TransitionMeta]) -> str:
    if not transitions:
        return "none"
    return ", ".join(_line(t) for t in transitions)


class _Last(NamedTuple):
    op: str
    state: str  # acked | rejected | unknown, as written to the log
    reason: str | None


class _Run:
    """What one `change` call knows; `last` is the latest outcome line it made durable."""

    def __init__(self, key: str):
        self.key, self.to = key, ""
        self.last: _Last | None = None
        self.notes: list[str] = []
        self.warnings: list[str] = []


def place(ctx: AppContext, token: float, issue: Issue) -> None:
    """The one way a transition path puts a read issue on the board (the rule of Syncer._reread):
    mine stays or is added, anyone else's leaves. Callers take `token` before the read."""
    store = ctx.store
    if store is None:
        return
    if issue.assignee_account_id == ctx.require_config().account_id:
        store.apply_issue(token, issue)
    else:
        store.remove(issue.id)


def _card_id(store, key: str) -> str | None:
    return next((i.id for i in store.issues() if i.key == key), None)


async def confirm_transition(ctx: AppContext, op: str, key: str, from_status: str, to_status: str,
                             issue_id: str | None = None) -> TransitionResult:
    """Move an acknowledged transition to confirmed / acked-inaccessible. Never takes write_lock;
    a cancellation before the confirmed line is durable propagates (the caller knows the op was
    acknowledged); one during it still returns the confirmed result."""
    store = ctx.store
    cfg = ctx.require_config()
    adapter = await ctx.adapter()
    log = await asyncio.to_thread(ctx.actionlog)
    token = ack_at = 0.0
    on_board = False
    if store is not None:
        issue_id = issue_id or _card_id(store, key)
        on_board = issue_id is not None and store.get(issue_id) is not None
        ack_at = store.token()  # older than the read token, so place() accepts the read
        if issue_id:
            store.note_ack(issue_id, at=ack_at)
        token = store.token()
    res = TransitionResult(op=op, state="acked", key=key, url=issue_url(cfg.site_host, key),
                           project=key.rsplit("-", 1)[0], from_status=sanitize(from_status),
                           to_status=sanitize(to_status), status=None)
    try:
        issue = await adapter.get_issue(key)
    except JbenchError as e:
        if e.code in (ExitCode.PERMISSION, ExitCode.NOT_FOUND):
            res.notes.append(f"{key} was changed, but you cannot view it in Jira")
            try:
                durable = await _logged(log, op, "acked-inaccessible")
            except asyncio.CancelledError:  # the shielded append finished: the line is durable
                durable = True
            if durable:
                res.state = "acked-inaccessible"
                if store is not None:
                    store.drop_mark(key)  # final: nothing to recover
            else:
                res.warnings.append(f"{key} was changed; the action log could not be updated")
        else:
            res.warnings.append(f"{key} was changed, but its status could not be read: "
                                f"{sanitize(e.message)} — do not change it again")
        return res
    if store is not None and issue.id != issue_id:
        store.note_ack(issue.id, at=ack_at)
    logged = False
    try:
        logged = await _logged(log, op, "confirmed", status=issue.status)
    except asyncio.CancelledError:
        # The shielded append finished, so the confirmation is durable and nothing awaits below:
        # finish the result instead of reporting missing details.
        logged = True
    res.project, res.status = issue.project.key, sanitize(issue.status)
    if not logged:
        res.warnings.append(f"{key} was changed; the action log could not be updated")
        _settle_board(ctx, token, issue, key, confirmed=False)
        return res
    res.state = "confirmed"
    if issue.status != to_status:
        res.notes.append(f"Jira moved it on to {res.status}")
    if on_board and issue.assignee_account_id != cfg.account_id:
        res.notes.append(f"{key} is now unassigned" if issue.assignee_account_id is None else
                         f"{key} is now assigned to someone else, so it left your board")
    _settle_board(ctx, token, issue, key, confirmed=True)
    return res


def _settle_board(ctx: AppContext, token: float, issue: Issue, key: str, confirmed: bool) -> None:
    place(ctx, token, issue)
    if confirmed and ctx.store is not None:
        ctx.store.drop_mark(key)


def _cancel_error(st: _Run) -> JbenchError | None:
    """Cancellation rule: what a cancel means depends on the latest outcome this command logged."""
    last = st.last
    if last is None:
        return None
    if last.state == "acked":
        return JbenchError(
            ExitCode.ACKED_DETAILS_UNAVAILABLE, "acked",
            f"Jira accepted the change of {st.key} to {st.to}; its new status was not read — "
            f"don't change it again; check it with jbench show {st.key}", op=last.op)
    if last.state == "rejected":
        reason = last.reason or "rejected"
        return JbenchError(ExitCode(REJECTED_EXIT.get(reason, ExitCode.REJECTED)), "rejected",
                           f"Jira rejected the status change ({reason}); nothing changed")
    return _unknown(last.op)


def _warned(e: JbenchError, st: _Run) -> JbenchError:
    """Error rendering shows only the message, so warnings that cannot ride a result go there."""
    if st.warnings:
        e.message = f"{e.message} ({'; '.join(st.warnings)})"
        e.args = (e.message,)
    return e


def _already(msg: str) -> JbenchError:
    return JbenchError(ExitCode.NOT_FOUND, "no_such_transition", msg)


def _no_such(key: str, req: StatusRequest, ts: list[TransitionMeta]) -> JbenchError:
    if not ts:
        msg = (f"no transitions are available to you for {key} (it may be at the end of its "
               "workflow, or you lack permission)")
    elif req.done:
        msg = f"no available transition of {key} leads to a Done status; available: {available_text(ts)}"
    else:
        msg = (f"no transition of {key} leads to or is named {sanitize(req.target or '')!r}; "
               f"available: {available_text(ts)}")
    return JbenchError(ExitCode.NOT_FOUND, "no_such_transition", msg)


class TransitionService:
    def __init__(self, ctx: AppContext):
        self.ctx = ctx

    async def change(self, req: StatusRequest, ui: Ui) -> TransitionResult:
        st = _Run(req.key)
        try:
            return await self._change(req, ui, st)
        except (asyncio.CancelledError, Cancelled):
            err = _cancel_error(st)
            if err is None:
                raise
            raise _warned(err, st) from None
        except JbenchError as e:
            raise _warned(e, st) from None

    async def _change(self, req: StatusRequest, ui: Ui, st: _Run) -> TransitionResult:
        ctx = self.ctx
        gen = ctx.generation  # refuse to send across a reset
        ctx.require_config()
        adapter = await ctx.adapter()
        log = await asyncio.to_thread(ctx.actionlog)
        store = ctx.store
        force = moved_noted = False
        for rnd in range(1, _ROUNDS + 1):
            token = store.token() if store is not None else 0.0
            issue = await adapter.get_issue(req.key)
            ts = await adapter.transitions(issue.key)
            key = issue.key
            if key != req.key and not moved_noted:
                moved_noted = True
                st.notes.append(f"{sanitize(req.key)} is now {sanitize(key)}")
            card = store.get(issue.id) if store is not None else None
            if card is not None and card.status != issue.status:
                store.update_issue(token, issue)
                st.notes.append(f"{key} changed in Jira: now {sanitize(issue.status)}")
            superseded = await self._settle(st, log, issue, {req.key, key})

            now = sanitize(issue.status)
            if req.done and issue.status_category == "done":
                raise _already(f"{key} is already Done ({now}); nothing was changed")
            if req.target is not None and normalise_target(req.target) == normalise_target(issue.status):
                raise _already(f"{key} is already in {now}; nothing was changed")
            if not ts:
                raise _no_such(key, req, ts)
            veto = any(t.to_category == "unknown" for t in ts)  # on Jira's full list
            es, uncertain = eligible(issue, ts)
            if not es:
                raise _already(f"{key} is already in {now}; no other transition is available")
            if force:
                cands, auto = es, False
            else:
                cands, auto = match(es, req.target, req.done, veto if req.done else None)
            if not cands:
                raise _no_such(key, req, es)
            if auto and uncertain:  # a name-only comparison never decides an unattended send
                if not ui.interactive:
                    raise JbenchError(
                        ExitCode.NEEDS_INPUT, "ambiguous_transition",
                        f"jbench could not verify {key}'s status identity; choose the transition "
                        f"interactively or in Jira (jbench open {key})",
                        transitions=[{"id": c.id, "name": sanitize(c.name),
                                      "to": sanitize(c.to_status)} for c in cands])
                auto = False
            prompted = False
            if auto:
                t = cands[0]
            else:
                if not ui.interactive:
                    raise JbenchError(
                        ExitCode.NEEDS_INPUT, "ambiguous_transition",
                        f"{key} has several possible transitions: {available_text(cands)} — "
                        "name the status or transition to use",
                        transitions=[{"id": c.id, "name": sanitize(c.name),
                                      "to": sanitize(c.to_status)} for c in cands])
                opts = [label(c, classify_fields(c.fields, skip=frozenset())[0]) for c in cands]
                t = cands[await ui.choose(f"{key} · {sanitize(issue.status)} → ?", opts)]
                prompted = True
            st.to = sanitize(t.to_status)

            specs, unsupported = classify_fields(t.fields, skip=frozenset())
            if unsupported:
                raise JbenchError(
                    ExitCode.NEEDS_INPUT, "unsupported_fields",
                    f"the transition '{sanitize(t.name)}' of {key} needs fields jbench can't fill "
                    f"({', '.join(sanitize(f.name) for f in unsupported)}); "
                    f"change it in Jira: jbench open {key}")
            fields: dict[str, object] = {}
            if specs:
                values = ctx.field_values.setdefault((key, t.id), {})  # (issue key, transition id)
                raw = await ui.ask_fields(f"{key} → {sanitize(t.to_status)}", specs, values)
                values.update(raw)
                prompted = True
                try:
                    fields = {s.field_id: serialize(s, raw.get(s.field_id, "")) for s in specs}
                except ValueError as e:
                    raise JbenchError(ExitCode.USAGE, "invalid_field", str(e)) from None

            # Before every send (T7b, generalized): the issue and its transitions came from two
            # requests, and prompts take time. No operation exists yet, so a failure here is plain.
            tok = store.token() if store is not None else 0.0
            cur = await adapter.get_issue(key)
            same, certain = same_status(issue.status_id, issue.status, cur.status_id, cur.status)
            if not same or (not certain and not prompted):
                if store is not None:
                    store.update_issue(tok, cur)
                await self._changed(st, ui, adapter, key, cur, rnd)
                force = True
                continue

            op = new_op_id()
            st.op = op
            try:
                try:
                    await self._send(st, op, gen, key, issue.status, t, fields)
                finally:
                    await self._supersede(st, log, op, superseded)
            except JbenchError as e:
                last = st.last
                if not (e.code in (ExitCode.CONFLICT, ExitCode.REJECTED) and last is not None
                        and last.op == op and last.state == "rejected"):
                    raise
                await self._after_rejection(st, ui, adapter, log, e, issue, rnd)
                force = True
                continue
            res = await confirm_transition(ctx, op, key, issue.status, t.to_status, issue.id)
            res.notes[:0] = st.notes
            res.warnings[:0] = st.warnings
            return res
        raise AssertionError("unreachable")  # the last round always returns or raises

    async def _settle(self, st: _Run, log: ActionLog, issue: Issue, keys: set[str]) -> list[str]:
        """T5: resolve earlier unresolved transitions of this issue from the fresh read; return the
        ones still at their from-status (superseded once the new op is sent)."""
        ctx, now = self.ctx, sanitize(issue.status)
        superseded: list[str] = []
        for r in await asyncio.to_thread(log.unresolved):
            f = r.fields
            if r.action != "transition" or f.get("key") not in keys:
                continue
            if now != f.get("from") or now == f.get("to"):
                if not await _observe(ctx, log, r.op, issue.key, f.get("to", ""), now):
                    st.warnings.append(f"could not mark {r.op} as observed in the action log")
                    continue
                st.notes.append(f"earlier change {r.op}: now {now}")
            else:
                superseded.append(r.op)
        return superseded

    async def _supersede(self, st: _Run, log: ActionLog, op: str, old: list[str]) -> None:
        """7a: after the new op's outcome line, outside write_lock; only if it reached `sent`."""
        if not old or op not in self.ctx.sent_ops or st.last is None or st.last.op != op:
            return
        for o in old:
            try:
                await _append(log, o, "abandoned", action="transition", reason="superseded")
            except OSError:
                st.warnings.append(f"could not mark {o} as superseded in the action log")

    async def _changed(self, st: _Run, ui: Ui, adapter, key: str, cur: Issue, rnd: int) -> None:
        """Step 8: return to restart with the picker, or raise exit 7."""
        now = sanitize(cur.status)
        if ui.interactive and rnd < _ROUNDS:
            st.notes.append(f"{key} changed in Jira: now {now}")
            return
        avail = ""
        try:
            avail = f"; available: {available_text(eligible(cur, await adapter.transitions(key))[0])}"
        except JbenchError:
            pass
        raise JbenchError(ExitCode.CONFLICT, "changed_in_jira",
                          f"{key} changed in Jira (now {now}){avail}")

    async def _after_rejection(self, st: _Run, ui: Ui, adapter, log: ActionLog, e: JbenchError,
                               issue: Issue, rnd: int) -> None:
        """A 400/409 was logged. Re-read outside the lock: changed in Jira → conflict handling,
        otherwise Jira's message stands. Returns only to restart the flow."""
        store, key = self.ctx.store, issue.key
        token = store.token() if store is not None else 0.0
        try:
            cur = await adapter.get_issue(key)
        except JbenchError as re:
            raise JbenchError(
                e.code, e.category,
                f"{sanitize(e.message)} (could not re-read {key} to check whether it changed: "
                f"{sanitize(re.message)})") from None
        if same_status(issue.status_id, issue.status, cur.status_id, cur.status)[0]:
            raise JbenchError(e.code, e.category, sanitize(e.message)) from None
        op = st.last.op if st.last else ""
        try:
            await _append(log, op, "rejected", action="transition", reason="conflict",
                          status=cur.status)
            st.last = _Last(op, "rejected", "conflict")
        except asyncio.CancelledError:
            st.last = _Last(op, "rejected", "conflict")  # the line landed
            raise
        except OSError:
            pass  # the rejection is already durable; the last line stays `rejected`
        place(self.ctx, token, cur)
        await self._changed(st, ui, adapter, key, cur, rnd)

    def _mark(self, op: str, key: str, state: str, to: str) -> None:
        if self.ctx.store is not None:
            self.ctx.store.set_mark(StatusMark(op=op, key=key, state=state, to_status=to))

    async def _send(self, st: _Run, op: str, gen: int, key: str, from_status: str,
                    t: TransitionMeta, fields: dict) -> None:
        """Lock held only from `sent` to the outcome line; no prompts in here."""
        ctx, store, to = self.ctx, self.ctx.store, sanitize(t.to_status)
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
                await _append(log, op, "sent", action="transition", key=key,
                              **{"from": from_status}, transition=t.id, to=t.to_status)
            except asyncio.CancelledError:  # the line landed, the POST never started
                await _append(log, op, "rejected", action="transition", reason="not_sent")
                raise
            ctx.sent_ops.append(op)
            self._mark(op, key, "sent", to)

            async def outcome(state: str, **f: object) -> None:
                done = _Last(op, state, str(f["reason"]) if "reason" in f else None)
                try:
                    await _outcome(log, op, state, action="transition", **f)
                except asyncio.CancelledError:  # the line landed
                    st.last = done
                    if state == "acked":
                        self._mark(op, key, "acked", to)
                    raise
                except JbenchError:  # the log still says `sent`: so must the card
                    self._mark(op, key, "unknown", to)
                    raise
                st.last = done

            try:
                await adapter.transition_issue(key, t.id, fields)
            except BaseException as e:
                state, reason, _ = classify(e)
                if state == "unknown":
                    self._mark(op, key, "unknown", to)
                elif store is not None:
                    store.drop_mark(key)
                await outcome(state, reason=reason)
                if state == "unknown":
                    raise _unknown(op) from None
                raise
            await outcome("acked")
            self._mark(op, key, "acked", to)


async def _logged(log: ActionLog, op: str, state: str, **fields: object) -> bool:
    try:
        await _append(log, op, state, action="transition", **fields)
        return True
    except OSError:
        return False


def _mark_observed(ctx: AppContext, op: str, key: str, to: str, now: str, *,
                   force: bool = False) -> None:
    """T8 `≈ now`. Also a decision for the key, so a delayed startup recovery cannot install an
    older `?` mark after this. Another op's newer mark is left alone unless `force`."""
    store = ctx.store
    if store is None:
        return
    cur = store.marks().get(key)
    if force or cur is None or cur.op == op:
        store.set_mark(StatusMark(op=op, key=key, state="observed", to_status=to, status=now))


async def _observe(ctx: AppContext, log: ActionLog, op: str, key: str, to: str, now: str) -> bool:
    """Log `observed`, then settle the board mark; a cancel after the line is durable still
    settles the board before propagating. False: the line could not be written."""
    try:
        ok = await _logged(log, op, "observed", status=now)
    except asyncio.CancelledError:
        _mark_observed(ctx, op, key, to, now)
        raise
    if ok:
        _mark_observed(ctx, op, key, to, now)
    return ok


def _still_at_from(op: str, key: str, now: str) -> JbenchError:
    return JbenchError(ExitCode.UNKNOWN_OUTCOME, "unknown_outcome",
                       f'still in "{now}" — run jbench status {key} to choose again', op=op)


async def reconcile_transition(op: OpRecord, *, ctx: AppContext, ui: Ui) -> TransitionResult:
    """§6.5: settle a transition of unknown outcome by READING the issue; never resend. A new
    status change happens only when the user picks one, through `TransitionService.change`
    (which supersedes this op itself) and with no lock held here."""
    f = op.fields
    key, frm, to = f.get("key", ""), f.get("from", ""), f.get("to", "")
    if not ISSUE_RE.fullmatch(key):
        raise JbenchError(ExitCode.INTERNAL, "internal",
                          f"operation {op.op} has no valid issue key in the action log")
    if op.state == "acked":  # retrieval only
        return await confirm_transition(ctx, op.op, key, frm, to, issue_id=None)
    store, cfg = ctx.store, ctx.require_config()
    adapter = await ctx.adapter()
    log = await asyncio.to_thread(ctx.actionlog)
    token = store.token() if store is not None else 0.0  # before the read
    try:
        issue = await adapter.get_issue(key)
    except JbenchError as e:
        if e.code in (ExitCode.PERMISSION, ExitCode.NOT_FOUND):
            raise JbenchError(
                ExitCode.UNKNOWN_OUTCOME, "unknown_outcome",
                f"could not read {key}: {sanitize(e.message)}; the outcome of operation {op.op} "
                f"stays unknown — run `jbench reconcile {op.op}` when you can view it",
                op=op.op) from None
        raise
    place(ctx, token, issue)
    now = sanitize(issue.status)
    if now == frm and now != to:  # still where it was: nothing is known to have happened
        if store is not None and op.op not in {m.op for m in store.marks().values()}:
            store.set_mark(StatusMark(op=op.op, key=issue.key, state="unknown", to_status=to))
        if ui.interactive and await ui.choose(
                f"{issue.key} is still {now}. Change its status now?",
                ["Choose from the current transitions", "Decide later"]) == 0:
            return await TransitionService(ctx).change(StatusRequest(key=issue.key), ui)
        raise _still_at_from(op.op, issue.key, now)
    warnings: list[str] = []
    try:
        logged = await _logged(log, op.op, "observed", status=now)
    except asyncio.CancelledError:  # the line is durable: settle the board, then let go
        _mark_observed(ctx, op.op, issue.key, to, now, force=True)
        raise
    if not logged:
        warnings.append(f"could not mark {op.op} as observed in the action log")
    _mark_observed(ctx, op.op, issue.key, to, now, force=True)
    res = TransitionResult(op=op.op, state="observed", key=issue.key,
                           url=issue_url(cfg.site_host, issue.key), project=issue.project.key,
                           from_status=sanitize(frm), to_status=sanitize(to), status=now,
                           warnings=warnings)
    if now != to and ui.interactive and await ui.choose(
            f"{issue.key} is now {now}, not {sanitize(to)}. Change its status?",
            ["Choose a new status", "Leave it"]) == 0:
        return await TransitionService(ctx).change(StatusRequest(key=issue.key), ui)
    return res
