import asyncio
import json
from pathlib import Path

import pytest
import respx

from jbench.actionlog import ActionLog
from jbench.config import save_config
from jbench.context import AppContext
from jbench.errors import Cancelled, ExitCode, JbenchError
from jbench.jira.fake import FakeJira
from jbench.jira.rest import RestJira
from jbench.models import FieldMeta, Project, TransitionMeta
from jbench.requests import StatusRequest
from jbench.results import TransitionResult
from jbench.services import transition as tmod
from jbench.services.fields import classify
from jbench.services.transition import TransitionService, label
from jbench.store import BoardStore
from tests.helpers import DEFAULT_WORKFLOW, DEMO, ME, OTHER, ScriptedUi, mk
from tests.services.test_capture import ROWS
from tests.test_config import make

OP_X = "0123456789ABC"
OPS = Project(id="11", key="OPS", name="Operations")
CLOSE = DEFAULT_WORKFLOW["In Progress"][1]
KEY = "DEMO-123"


def issue_at(status="In Progress", cat="indeterminate", assignee=ME, n=123, project=DEMO):
    return mk(n, assignee=assignee, project=project).model_copy(
        update={"status": status, "status_category": cat})


class W:
    def __init__(self, tmp_path, status="In Progress", cat="indeterminate", assignee=ME,
                 workflow=None, store=False, extra=(), **kw):
        self.fake = FakeJira([issue_at(status, cat, assignee), *extra], [DEMO, OPS],
                             workflow=workflow if workflow is not None else DEFAULT_WORKFLOW, **kw)
        self.cfg = make()
        save_config(self.cfg)
        tmp_path.mkdir(parents=True, exist_ok=True)
        self.log = ActionLog(tmp_path / "actions.log")
        self.ctx = AppContext.for_tests(self.fake, self.cfg, actionlog=self.log)
        self.store = None
        if store:
            self.store = self.ctx.store = BoardStore()
            self.store.apply_issue(self.store.token(), self.fake.issues[0])

    async def change(self, target=None, done=False, ui=None, key=KEY):
        return await TransitionService(self.ctx).change(
            StatusRequest(key=key, target=target, done=done), ui or ScriptedUi(interactive=False))

    async def fail(self, *a, **kw) -> JbenchError:
        with pytest.raises(JbenchError) as e:
            await self.change(*a, **kw)
        return e.value

    def lines(self):
        return [ActionLog.parse(ln) for ln in self.log.lines(1000)]

    def states(self):
        return [d["state"] for d in self.lines()]

    def posts(self):
        return [c for c in self.fake.calls if c[0] == "transition_issue"]

    def after_post(self, fn):
        """Run fn(call number after the POST) for every get_issue made once the POST was recorded."""
        orig = self.fake.get_issue

        async def get_issue(key):
            assert not self.ctx.write_lock.locked()
            if self.posts():
                await fn()
            return await orig(key)

        self.fake.get_issue = get_issue

    def on_post(self, fn):
        orig = self.fake.transition_issue

        async def post(key, tid, fields):
            await fn()
            return await orig(key, tid, fields)

        self.fake.transition_issue = post


@pytest.fixture
def w(tmp_path):
    return lambda **kw: W(tmp_path, **kw)


class HookUi(ScriptedUi):
    def __init__(self, *a, on_ask=None, cancel_choose_at=None, **kw):
        super().__init__(*a, **kw)
        self.on_ask, self.cancel_choose_at, self.n_choose = on_ask, cancel_choose_at, 0

    async def ask_fields(self, title, specs, values):
        if self.on_ask:
            self.on_ask()
        return await super().ask_fields(title, specs, values)

    async def choose(self, title, options):
        self.n_choose += 1
        if self.cancel_choose_at == self.n_choose:
            raise Cancelled()
        return await super().choose(title, options)


def fm(fid, name, schema_type="string", **kw):
    return FieldMeta(field_id=fid, name=name, required=True, has_default=False,
                     schema_type=schema_type, **kw)


def conflict_on_post(w, new_status="Done", cat="done", code=ExitCode.CONFLICT, cat_name="conflict"):
    async def fn():
        w.fake.move(KEY, new_status, cat)
        w.fake.fail_next("transition_issue", JbenchError(code, cat_name, "stale"))
    w.on_post(fn)


# ---- request validation

def test_status_request_validation():
    r = StatusRequest(key=" demo-1 ", target="  In Progress ")
    assert (r.key, r.target, r.done) == ("DEMO-1", "In Progress", False)
    assert StatusRequest(key="DEMO-1", done=True).target is None
    for kw in ({"key": "DEMO"}, {"key": "DEMO-ı1"}):
        with pytest.raises(JbenchError) as e:
            StatusRequest(**kw)
        assert e.value.code == ExitCode.USAGE
    for bad in ("", "  ", "x" * 256, "a\nb", "a\x1bb", "a\x7fb"):
        with pytest.raises(JbenchError) as e:
            StatusRequest(key="DEMO-1", target=bad)
        assert (e.value.code, e.value.category) == (ExitCode.USAGE, "invalid_target")
    with pytest.raises(JbenchError) as e:
        StatusRequest(key="DEMO-1", target="Done", done=True)
    assert e.value.code == ExitCode.USAGE
    assert StatusRequest.needs == "write"


# ---- main path

async def test_status_with_target_confirms_and_logs_in_order(w):
    w = w(store=True)
    seen = []
    w.on_post(lambda: _record(seen, w))
    r = await w.change("Close")
    assert seen == [["sent"]]
    assert w.states() == ["sent", "acked", "confirmed"]
    sent = w.lines()[0]
    assert (sent["action"], sent["key"], sent["from"], sent["transition"], sent["to"]) == (
        "transition", KEY, "In Progress", "41", "Done")
    assert w.lines()[2]["status"] == "Done"
    assert isinstance(r, TransitionResult)
    assert (r.state, r.key, r.project, r.from_status, r.to_status, r.status) == (
        "confirmed", KEY, "DEMO", "In Progress", "Done", "Done")
    assert r.url == "https://example.atlassian.net/browse/DEMO-123"
    assert w.fake.transitioned == [(KEY, "41", {})]
    assert w.store.get("123").status == "Done" and w.store.marks() == {}
    assert not w.ctx.write_lock.locked()


async def _record(seen, w):
    seen.append(w.states())


async def test_picker_lists_only_available_transitions(w):
    w = w()
    ui = ScriptedUi(choices=[1])
    r = await w.change(None, ui=ui)
    labels = [label(t, classify(t.fields, skip=frozenset())[0]) for t in DEFAULT_WORKFLOW["In Progress"]]
    assert ui.prompts == [f"{KEY} · In Progress → ? " + " ".join(labels)]
    assert "needs: Resolution" in labels[0]
    assert r.to_status == "Done" and w.posts()[0][2] == "41"


async def test_no_such_transition_lists_available_exit_6(w):
    w = w()
    e = await w.fail("Archived")
    assert (e.code, e.category) == (ExitCode.NOT_FOUND, "no_such_transition")
    assert "Resolve → Done" in e.message and "Back to To Do → To Do" in e.message
    assert w.lines() == [] and w.posts() == []


async def test_no_transitions_available_exit_6(w):
    # Design note 2026-12-24: TARGET Done / `done` on a Done issue is "already there" (exit 6,
    # its own message) before the empty list is considered; only the bare picker request says so.
    w = w(status="Done", cat="done")
    for kw in ({"target": "Done"}, {"done": True}, {}):
        e = await w.fail(**kw)
        assert (e.code, e.category) == (ExitCode.NOT_FOUND, "no_such_transition")
        assert ("permission" in e.message) == (kw == {})
        assert ("already" in e.message) == (kw != {})
    assert w.lines() == [] and w.posts() == []


async def test_ambiguous_non_interactive_exit_3_lists_both(w):
    w = w()
    e = await w.fail("Done")
    assert (e.code, e.category) == (ExitCode.NEEDS_INPUT, "ambiguous_transition")
    assert "Resolve → Done" in e.message and "Close → Done" in e.message
    assert e.extra["transitions"] == [{"id": "31", "name": "Resolve", "to": "Done"},
                                      {"id": "41", "name": "Close", "to": "Done"}]
    assert w.posts() == [] and w.lines() == []


async def test_done_with_one_done_transition_executes(w):
    w = w(workflow={"In Progress": [CLOSE]})
    r = await w.change(done=True)
    assert (r.state, r.status) == ("confirmed", "Done") and len(w.posts()) == 1


async def test_done_single_unknown_transition_needs_choice(w):
    wf = {"In Progress": [TransitionMeta(id="51", name="Finish", to_status="Done",
                                         to_category="unknown")]}
    w = w(workflow=wf)
    e = await w.fail(done=True)
    assert e.code == ExitCode.NEEDS_INPUT and w.posts() == []
    ui = ScriptedUi(choices=[0])
    r = await w.change(done=True, ui=ui)
    assert len(ui.prompts) == 1 and r.state == "confirmed" and len(w.posts()) == 1


async def test_malformed_metadata_never_turns_ambiguous_into_write(tmp_path):
    base = "https://api.atlassian.com/ex/jira/00000000-0000-0000-0000-000000000001"
    fx = Path(__file__).parent.parent / "fixtures"
    done = {"name": "Done", "statusCategory": {"key": "done"}}
    body = {"transitions": [{"id": "31", "name": "Resolve", "to": done},
                            {"name": "Close", "to": done}]}
    tmp_path.mkdir(parents=True, exist_ok=True)
    cfg = make()
    ctx = AppContext.for_tests(RestJira(base, "user@example.com", "tok"), cfg,
                               actionlog=ActionLog(tmp_path / "actions.log"))
    with respx.mock(assert_all_mocked=True) as r:
        r.get(f"{base}/rest/api/3/issue/DEMO-1").respond(
            200, json=json.loads((fx / "issue_full.json").read_text()))
        r.get(f"{base}/rest/api/3/issue/DEMO-1/transitions").respond(200, json=body)
        with pytest.raises(JbenchError) as e:
            await TransitionService(ctx).change(StatusRequest(key="DEMO-1", target="Done"),
                                                ScriptedUi(interactive=False))
        assert not any(c.request.method == "POST" for c in r.calls)
    assert e.value.code == ExitCode.NETWORK
    assert ctx.actionlog().lines(10) == []


# ---- fields

async def test_required_resolution_asked_once_then_sent(w):
    w = w()
    ui = HookUi(fields=[{"resolution": "1"}])
    r = await w.change("Resolve", ui=ui)
    assert ui.prompts == ["DEMO-123 → Done"]
    assert w.fake.transitioned == [(KEY, "31", {"resolution": {"id": "1"}})]
    assert r.state == "confirmed"
    assert w.ctx.field_values[(KEY, "31")] == {"resolution": "1"}


async def test_unsupported_transition_field_nothing_sent(w):
    t = TransitionMeta(id="61", name="Approve", to_status="Done", to_category="done",
                       fields=[fm("customfield_9", "Approver", "user")])
    w = w(workflow={"In Progress": [t]})
    e = await w.fail("Approve")
    assert (e.code, e.category) == (ExitCode.NEEDS_INPUT, "unsupported_fields")
    assert "jbench open DEMO-123" in e.message and "Approver" in e.message and "'Approve'" in e.message
    assert w.lines() == [] and w.posts() == []


# ---- conflicts

async def test_stale_card_updated_before_picker(w):
    w = w(store=True)
    w.fake.move(KEY, "In Review", "indeterminate")
    ui = ScriptedUi(choices=[1])
    r = await w.change(None, ui=ui)
    assert ui.prompts[0].startswith("DEMO-123 · In Review → ?")
    assert "DEMO-123 changed in Jira: now In Review" in r.notes
    assert r.from_status == "In Review" and r.to_status == "To Do"


async def test_changed_between_prompt_and_send_reoffers(w):
    w = w()
    ui = HookUi(choices=[0, 0], fields=[{"resolution": "1"}, {"resolution": "1"}],
                on_ask=lambda: _once_move(w))
    r = await w.change(None, ui=ui)
    assert ui.prompts[0].startswith("DEMO-123 · In Progress → ?")
    assert [p.split(" ")[0] for p in ui.prompts] == [KEY] * 4
    assert ui.prompts[2].startswith("DEMO-123 · In Review → ?")
    assert len(w.posts()) == 1 and w.states() == ["sent", "acked", "confirmed"]
    assert "DEMO-123 changed in Jira: now In Review" in r.notes
    assert r.from_status == "In Review"


def _once_move(w):
    if not w.fake.transitioned and not getattr(w, "moved", False):
        w.moved = True
        w.fake.move(KEY, "In Review", "indeterminate")


async def test_rejected_by_jira_after_change_is_conflict_exit_7(w):
    w = w(store=True)
    conflict_on_post(w)
    e = await w.fail("Close")
    assert (e.code, e.category) == (ExitCode.CONFLICT, "changed_in_jira")
    assert "changed in Jira (now Done)" in e.message
    assert w.states() == ["sent", "rejected", "rejected"]
    assert w.lines()[1]["reason"] == "conflict" and "status" not in w.lines()[1]
    assert (w.lines()[2]["reason"], w.lines()[2]["status"]) == ("conflict", "Done")
    assert w.store.marks() == {} and w.store.get("123").status == "Done"


async def test_plain_400_is_verbatim_exit_8(w):
    w = w(store=True)
    w.fake.fail_next("transition_issue", JbenchError(
        ExitCode.REJECTED, "rejected", "Jira rejected the request: bad \x1b[31mthing"))
    e = await w.fail("Close")
    assert e.code == ExitCode.REJECTED and "\x1b" not in e.message and "bad [31mthing" in e.message
    assert w.states() == ["sent", "rejected"] and w.lines()[1]["reason"] == "rejected"
    assert w.store.marks() == {}


@pytest.mark.parametrize("code,cat,exit_code", [(ExitCode.CONFLICT, "conflict", 7),
                                                (ExitCode.REJECTED, "rejected", 8)])
@pytest.mark.parametrize("read_err", [JbenchError(ExitCode.NETWORK, "network", "timed out"),
                                      JbenchError(ExitCode.PERMISSION, "permission_denied", "no")])
async def test_conflict_read_fails_keeps_rejection(w, code, cat, exit_code, read_err):
    w = w(store=True)
    w.fake.fail_next("transition_issue", JbenchError(code, cat, "stale"))

    async def fail():
        raise read_err
    w.after_post(fail)
    e = await w.fail("Close")
    assert int(e.code) == exit_code and "could not re-read DEMO-123" in e.message
    assert w.states() == ["sent", "rejected"] and w.store.marks() == {}


@pytest.mark.parametrize("code,cat,exit_code", [(ExitCode.CONFLICT, "conflict", 7),
                                                (ExitCode.REJECTED, "rejected", 8)])
async def test_conflict_read_cancelled_keeps_rejection(w, code, cat, exit_code):
    w = w(store=True)
    w.fake.fail_next("transition_issue", JbenchError(code, cat, "stale"))

    async def cancel():
        raise asyncio.CancelledError()
    w.after_post(cancel)
    e = await w.fail("Close")
    assert int(e.code) == exit_code and "rejected the status change" in e.message
    assert w.states() == ["sent", "rejected"] and w.store.marks() == {}


async def test_lock_released_before_followup_reads(w, tmp_path):
    seen = []
    for n, scenario in enumerate(("conflict", "confirm", "supersede")):
        w1 = W(tmp_path / str(n))
        orig = w1.fake.get_issue

        async def get_issue(key, orig=orig, w1=w1):
            seen.append(w1.ctx.write_lock.locked())
            return await orig(key)
        w1.fake.get_issue = get_issue
        if scenario == "conflict":
            conflict_on_post(w1)
            await w1.fail("Close")
        else:
            if scenario == "supersede":
                w1.log.append(OP_X, "transition", "sent", key=KEY, **{"from": "In Progress"},
                              transition="41", to="Done")
            await w1.change("Close")
    assert seen and not any(seen)


# ---- post-functions

async def test_post_function_assigns_to_me_adds_card(w):
    w = w(status="To Do", cat="new", assignee=None, store=True)
    w.fake.post_functions["11"] = {"assignee_account_id": ME}
    assert w.store.issues() == [w.fake.issues[0]]  # present but stale; drop it to model "off the board"
    w.store.remove("123")
    r = await w.change("In Progress")
    assert r.state == "confirmed" and w.store.get("123").status == "In Progress"
    assert not any("board" in n for n in r.notes)


async def test_post_function_reassigns_elsewhere_removes_card(w):
    w = w(store=True)
    w.fake.post_functions["41"] = {"assignee_account_id": OTHER}
    r = await w.change("Close")
    assert w.store.get("123") is None and w.store.marks() == {}
    assert any("assigned to someone else" in n and "left your board" in n for n in r.notes)


async def test_post_function_moves_on_reports_real_status(w):
    w = w(store=True)
    w.fake.post_functions["41"] = {"status": "Closed", "status_category": "done"}
    r = await w.change("Close")
    assert (r.state, r.to_status, r.status) == ("confirmed", "Done", "Closed")
    assert "Jira moved it on to Closed" in r.notes
    assert w.lines()[-1]["status"] == "Closed" and w.store.get("123").status == "Closed"


# ---- outcomes

async def test_cancel_after_send_is_unknown(w):
    w = w(store=True)
    started = asyncio.Event()

    async def slow(key, tid, fields):
        w.fake.calls.append(("transition_issue", key, tid, fields))
        started.set()
        await asyncio.sleep(30)
    w.fake.transition_issue = slow
    task = asyncio.create_task(w.change("Close"))
    await started.wait()
    task.cancel()
    with pytest.raises(JbenchError) as e:
        await task
    assert e.value.code == ExitCode.UNKNOWN_OUTCOME and "jbench reconcile" in e.value.message
    assert w.states() == ["sent", "unknown"] and w.lines()[1]["reason"] == "CancelledError"
    assert e.value.extra["op"] == w.lines()[0]["op"]
    assert w.store.marks()[KEY].state == "unknown" and not w.ctx.write_lock.locked()


async def test_lost_after_is_unknown_never_resent(w):
    w = w(store=True)
    w.fake.transition_outcome = "lost_after"
    e = await w.fail("Close")
    assert e.code == ExitCode.UNKNOWN_OUTCOME and e.extra["op"]
    assert len(w.posts()) == 1 and w.states() == ["sent", "unknown"]
    assert w.store.marks()[KEY].state == "unknown"


async def test_ack_then_failed_read_is_acked_exit_12(w):
    w = w(store=True)

    async def fail():
        raise JbenchError(ExitCode.NETWORK, "network", "could not connect")
    w.after_post(fail)
    r = await w.change("Close")
    assert r.state == "acked" and r.status is None and r.warnings
    assert len(w.posts()) == 1 and w.states() == ["sent", "acked"]
    assert w.store.marks()[KEY].state == "acked"


async def test_ack_then_inaccessible_is_acked_inaccessible(w):
    w = w()

    async def fail():
        raise JbenchError(ExitCode.PERMISSION, "permission_denied", "no")
    w.after_post(fail)
    r = await w.change("Close")
    assert r.state == "acked-inaccessible" and w.states() == ["sent", "acked", "acked-inaccessible"]


@pytest.mark.parametrize("row", ROWS, ids=[r[2] for r in ROWS])
async def test_outcome_rows(w, row):
    exc, state, reason, code = row
    w = w(store=True)
    w.fake.fail_next("transition_issue", exc)
    e = await w.fail("Close")
    assert int(e.code) == code
    assert w.states() == ["sent", state] and w.lines()[1]["reason"] == reason
    assert len(w.posts()) == 1 and not w.ctx.write_lock.locked()
    assert {m.state for m in w.store.marks().values()} == ({"unknown"} if state == "unknown" else set())


async def test_identity_changed_before_send(w):
    w = w()
    orig = w.fake.transitions

    async def bump(key):
        w.ctx.generation += 1
        return await orig(key)
    w.fake.transitions = bump
    e = await w.fail("Close")
    assert (e.code, e.category) == (ExitCode.AUTH, "identity_changed")
    assert w.lines() == [] and w.posts() == []


# ---- supersede / settle

def old_op(w, frm="In Progress", to="Done", tid="41"):
    w.log.append(OP_X, "transition", "sent", key=KEY, **{"from": frm}, transition=tid, to=to)


async def test_earlier_unknown_transition_superseded_after_new_sent(w):
    w = w()
    old_op(w)
    r = await w.change("Close")
    rows = w.lines()
    assert [(d["op"] == OP_X, d["state"]) for d in rows] == [
        (True, "sent"), (False, "sent"), (False, "acked"), (True, "abandoned"), (False, "confirmed")]
    assert rows[3]["reason"] == "superseded" and r.state == "confirmed"
    assert w.log.unresolved() == []


async def test_cancel_while_marking_superseded_keeps_new_outcome(w, monkeypatch):
    w = w(store=True)
    old_op(w)
    real = tmod._append

    async def append(log, op, state, **kw):
        await real(log, op, state, **kw)
        if state == "abandoned":
            raise asyncio.CancelledError()
    monkeypatch.setattr(tmod, "_append", append)
    e = await w.fail("Close")
    new_op = w.lines()[1]["op"]
    assert e.code == ExitCode.ACKED_DETAILS_UNAVAILABLE and e.extra["op"] == new_op
    assert w.log.operations()[new_op].state == "acked"
    assert w.store.marks()[KEY].state == "acked" and len(w.posts()) == 1


async def test_cancel_during_confirm_read_is_acked_exit_12(w):
    w = w(store=True)

    async def cancel():
        raise asyncio.CancelledError()
    w.after_post(cancel)
    e = await w.fail("Close")
    assert e.code == ExitCode.ACKED_DETAILS_UNAVAILABLE and e.extra["op"] == w.lines()[0]["op"]
    assert "don't change it again" in e.message and "jbench show DEMO-123" in e.message
    assert w.states() == ["sent", "acked"] and len(w.posts()) == 1
    assert w.store.marks()[KEY].state == "acked"


async def test_cancelled_conflict_picker_keeps_rejection_exit_7(w):
    w = w(store=True)
    conflict_on_post(w, "In Review", "indeterminate")
    ui = HookUi(cancel_choose_at=1)
    e = await w.fail("Close", ui=ui)
    assert e.code == ExitCode.CONFLICT and "rejected the status change" in e.message
    assert not isinstance(e, Cancelled)
    assert w.states() == ["sent", "rejected", "rejected"] and len(w.posts()) == 1
    assert w.store.marks() == {}


async def test_cancel_before_send_propagates_unchanged(w):
    w = w()
    with pytest.raises(Cancelled):
        await w.change(None, ui=HookUi(cancel_choose_at=1))
    assert w.lines() == []

    class Boom(ScriptedUi):
        async def choose(self, title, options):
            raise asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await w.change(None, ui=Boom())
    assert w.lines() == [] and w.posts() == []


async def test_superseded_log_failure_is_warning_only(w, monkeypatch):
    w = w()
    old_op(w)
    real = tmod._append

    async def append(log, op, state, **kw):
        if state == "abandoned":
            raise OSError("disk full")
        await real(log, op, state, **kw)
    monkeypatch.setattr(tmod, "_append", append)
    r = await w.change("Close")
    assert r.state == "confirmed"
    assert any(f"could not mark {OP_X} as superseded in the action log" in x for x in r.warnings)
    assert [o.op for o in w.log.unresolved()] == [OP_X]


async def test_earlier_unknown_transition_observed_when_target_reached(w):
    w = w()
    old_op(w, frm="To Do", to="In Progress", tid="11")
    r = await w.change("Close")
    old = w.log.operations()[OP_X]
    assert (old.state, old.fields["status"]) == ("observed", "In Progress")
    assert f"earlier change {OP_X}: now In Progress" in r.notes
    assert w.log.unresolved() == []


async def test_moved_issue_uses_new_key_with_note(w):
    w = w(extra=[issue_at(n=7, project=OPS)])
    orig = w.fake.get_issue

    async def get_issue(key):
        return await orig("OPS-7" if key == "DEMO-1" else key)
    w.fake.get_issue = get_issue
    r = await w.change("Close", key="DEMO-1")
    assert r.key == "OPS-7" and r.project == "OPS" and "DEMO-1 is now OPS-7" in r.notes
    assert w.lines()[0]["key"] == "OPS-7" and w.fake.transitioned[0][0] == "OPS-7"


async def test_old_op_kept_when_new_outcome_line_cannot_be_written(w, monkeypatch):
    from jbench.services import capture
    w = w(store=True)
    old_op(w)
    real = capture._append

    async def append(log, op, state, **kw):
        if state == "acked":
            raise OSError("disk full")
        await real(log, op, state, **kw)
    monkeypatch.setattr(capture, "_append", append)
    e = await w.fail("Close")
    assert e.code == ExitCode.UNKNOWN_OUTCOME
    assert "abandoned" not in w.states() and w.store.marks()[KEY].state == "unknown"


# ---- fix round 1

async def test_confirm_helper_without_card_places_issue_assigned_to_me(w):
    w = w(store=True)
    w.store.remove("123")
    w.fake.move(KEY, "Done", "done")
    r = await tmod.confirm_transition(w.ctx, OP_X, KEY, "In Progress", "Done")
    assert r.state == "confirmed" and w.store.get("123").status == "Done"
    assert w.store.marks() == {}


async def test_acked_inaccessible_drops_the_mark(w):
    w = w(store=True)

    async def fail():
        raise JbenchError(ExitCode.PERMISSION, "permission_denied", "no")
    w.after_post(fail)
    r = await w.change("Close")
    assert r.state == "acked-inaccessible" and w.store.marks() == {}


@pytest.mark.parametrize("who", [None, OTHER])
async def test_never_on_board_gets_no_ownership_note(w, who):
    w = w(store=True)
    w.store.remove("123")
    w.fake.post_functions["41"] = {"assignee_account_id": who}
    r = await w.change("Close")
    assert r.state == "confirmed" and w.store.get("123") is None
    assert not any("board" in n or "unassigned" in n for n in r.notes)


async def test_unassigned_card_leaving_board_is_noted(w):
    w = w(store=True)
    w.fake.post_functions["41"] = {"assignee_account_id": None}
    r = await w.change("Close")
    assert "DEMO-123 is now unassigned" in r.notes and w.store.get("123") is None


async def test_cancel_during_confirmed_append_returns_confirmed(w, monkeypatch):
    w = w(store=True)
    real = tmod._append

    async def append(log, op, state, **kw):
        await real(log, op, state, **kw)
        if state == "confirmed":
            raise asyncio.CancelledError()
    monkeypatch.setattr(tmod, "_append", append)
    r = await w.change("Close")
    assert r.state == "confirmed" and r.status == "Done"
    assert w.states() == ["sent", "acked", "confirmed"]
    assert w.store.get("123").status == "Done" and w.store.marks() == {}


async def test_superseded_failure_visible_when_replacement_is_unknown(w, monkeypatch):
    w = w()
    old_op(w)
    w.fake.transition_outcome = "lost_after"
    real = tmod._append

    async def append(log, op, state, **kw):
        if state == "abandoned":
            raise OSError("disk full")
        await real(log, op, state, **kw)
    monkeypatch.setattr(tmod, "_append", append)
    e = await w.fail("Close")
    assert e.code == ExitCode.UNKNOWN_OUTCOME and "jbench reconcile" in e.message
    assert f"could not mark {OP_X} as superseded in the action log" in e.message
    assert e.extra["op"] and [o.op for o in w.log.unresolved() if o.op == OP_X] == [OP_X]


# ---- fix round 2

async def test_cancel_during_acked_inaccessible_append_drops_mark(w, monkeypatch):
    w = w(store=True)

    async def fail():
        raise JbenchError(ExitCode.PERMISSION, "permission_denied", "no")
    w.after_post(fail)
    real = tmod._append

    async def append(log, op, state, **kw):
        await real(log, op, state, **kw)
        if state == "acked-inaccessible":
            raise asyncio.CancelledError()
    monkeypatch.setattr(tmod, "_append", append)
    r = await w.change("Close")
    assert r.state == "acked-inaccessible"
    assert w.states() == ["sent", "acked", "acked-inaccessible"] and w.store.marks() == {}


# ---- final fix wave

async def test_settle_cancel_after_durable_observed_settles_mark(w, monkeypatch):
    w = w(store=True)
    old_op(w, frm="To Do", to="In Progress", tid="11")
    w.store.set_mark(tmod.StatusMark(op=OP_X, key=KEY, state="unknown", to_status="In Progress"))
    real = tmod._append

    async def append(log, op, state, **kw):
        await real(log, op, state, **kw)
        if state == "observed":
            raise asyncio.CancelledError()
    monkeypatch.setattr(tmod, "_append", append)
    with pytest.raises(asyncio.CancelledError):
        await w.change("Close")
    assert w.log.operations()[OP_X].state == "observed"
    assert w.store.marks()[KEY].state == "observed" and w.posts() == []


async def test_settle_observed_without_mark_blocks_older_recovery(w):
    w = w(status="Done", cat="done", store=True)
    old_op(w, frm="In Progress", to="Done")
    token = w.store.token()  # a delayed startup recovery took its token before this
    e = await w.fail("Close")  # no transitions left: exit 6, nothing sent
    assert e.code == ExitCode.NOT_FOUND and w.log.operations()[OP_X].state == "observed"
    assert w.store.recover_mark(token, tmod.StatusMark(
        op=OP_X, key=KEY, state="unknown", to_status="Done")) is False
    assert w.store.marks()[KEY].state == "observed"
