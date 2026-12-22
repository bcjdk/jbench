import re
from datetime import timedelta

import pytest

from jbench.actionlog import ActionLog
from jbench.context import AppContext
from jbench.errors import ExitCode, JbenchError
from jbench.requests import LogPendingRequest, ReconcileRequest
from jbench.results import Message, PendingList
from jbench.services import reconcile as rec
from tests.helpers import DEMO, ME, ScriptedUi, mk
from tests.services.test_capture import OP_X, W, add

OP_B = "0123456789ABD"


class R(W):
    """W with an action log whose clock is FakeJira's, so the window lines up with `created`."""

    def __init__(self, tmp_path, **kw):
        super().__init__(tmp_path, **kw)
        self.log = ActionLog(tmp_path / "actions.log", clock=lambda: self.fake.now)
        self.ctx = AppContext.for_tests(self.fake, self.cfg, actionlog=self.log)
        self.ctx.working_context = None
        self.sleeps: list[float] = []

    async def sleep(self, d):
        self.sleeps.append(d)

    async def reconcile(self, op, ui=None, later=0):
        r = self.log.operations()[op]
        return await rec.reconcile(r, ctx=self.ctx, ui=ui or ScriptedUi(interactive=False),
                                   sleep=self.sleep, now=lambda: self.fake.now + timedelta(seconds=later))

    async def reconcile_fails(self, op, ui=None) -> JbenchError:
        with pytest.raises(JbenchError) as e:
            await self.reconcile(op, ui)
        return e.value

    async def lost(self, req=None) -> str:
        self.fake.create_outcome = "lost_after_create"
        e = await self.fail(req or add())
        assert e.code == ExitCode.UNKNOWN_OUTCOME
        return e.extra["op"]

    def sent(self, op=OP_X, summary="Investigate timeout", project="DEMO", parent="-", **kw):
        self.log.append(op, "create", "sent", project=project, type="Task", parent=parent,
                        assignee="me", summary=summary, **kw)

    def issue(self, n, summary, ago=0.0, project=DEMO):
        i = mk(n, summary, assignee=ME, creator=ME, project=project).model_copy(
            update={"created": self.fake.now - timedelta(seconds=ago)})
        self.fake.issues.append(i)
        return i

    def prop_calls(self):
        return [c[1] for c in self.fake.calls if c[0] == "get_issue_property"]


@pytest.fixture
def r(tmp_path):
    return lambda **kw: R(tmp_path, **kw)


async def test_marker_match_confirms_without_duplicate(r):  # AC9 (a)
    r = r()
    op = await r.lost()
    assert r.states() == ["sent", "unknown"] and len(r.fake.created) == 1
    res = await r.reconcile(op)
    assert (res.op, res.state, res.key) == (op, "confirmed", "DEMO-1")
    assert len(r.fake.created) == 1 and len(r.creates()) == 1
    assert r.states() == ["sent", "unknown", "acked", "confirmed"]
    assert r.lines()[2]["reason"] == "marker" and r.lines()[2]["key"] == "DEMO-1"
    assert r.log.unresolved() == []


async def test_preexisting_same_summary_not_confirmed(r):  # AC9 (b)
    r = r()
    r.issue(7, "Investigate timeout", ago=30)
    r.sent()
    e = await r.reconcile_fails(OP_X)
    assert e.code == ExitCode.UNKNOWN_OUTCOME and e.extra == {"op": OP_X, "candidates": ["DEMO-7"]}
    assert f"jbench reconcile {OP_X}" in e.message
    ui = ScriptedUi(choices=[2])  # decide later
    e = await r.reconcile_fails(OP_X, ui)
    assert e.code == ExitCode.UNKNOWN_OUTCOME
    assert ui.prompts[0].startswith("Is one of these the task you created? DEMO-7  Investigate timeout  (created ")
    assert "None of these — create it again" in ui.prompts[0] and "Decide later" in ui.prompts[0]
    assert r.states() == ["sent"] and r.creates() == []


async def test_no_marker_support_multiple_candidates_user_decides(r):  # AC9 (c)
    r = r(properties_supported=False)
    r.issue(7, "Something else", ago=5)
    r.issue(8, "Investigate timeout", ago=20)
    r.sent()
    e = await r.reconcile_fails(OP_X)
    assert e.extra["candidates"] == ["DEMO-8", "DEMO-7"]  # same summary ranked first
    res = await r.reconcile(OP_X, ScriptedUi(choices=[0]))
    assert (res.state, res.key) == ("confirmed", "DEMO-8")
    assert r.states() == ["sent", "acked", "confirmed"] and r.lines()[1]["reason"] == "user_confirmed"
    assert r.creates() == []


async def test_nothing_created_stays_unknown_and_create_again_is_explicit(r):  # AC9 (d)
    r = r()
    r.sent(summary="Draft rollback steps")
    e = await r.reconcile_fails(OP_X)
    assert e.code == ExitCode.UNKNOWN_OUTCOME and e.extra == {"op": OP_X, "candidates": []}
    assert "Nothing matching was found in DEMO" in e.message and f"jbench reconcile {OP_X}" in e.message
    e = await r.reconcile_fails(OP_X, ScriptedUi(choices=[1]))  # decide later
    assert e.code == ExitCode.UNKNOWN_OUTCOME
    assert r.creates() == [] and [o.op for o in r.log.unresolved()] == [OP_X]
    res = await r.reconcile(OP_X, ScriptedUi(choices=[0]))  # create it again
    assert res.state == "confirmed" and res.op != OP_X and len(r.creates()) == 1
    assert r.log.operations()[OP_X].state == "abandoned"
    c = r.creates()[0][1]
    assert c["summary"] == "Draft rollback steps" and c["project"] == {"key": "DEMO"}
    assert c["issuetype"] == {"id": "10001"} and c["assignee"] == {"accountId": ME}
    assert r.log.unresolved() == []
    assert not r.ctx.write_lock.locked()


async def test_create_again_with_fields_names_them_and_sends_without_fields(r):
    from jbench.models import IssueTypeMeta
    from tests.services.test_capture import fm
    r = r()
    r.ctx.type_cache["DEMO"] = [IssueTypeMeta(id="10001", name="Task", subtask=False,
                                              hierarchy_level=0)]
    r.ctx.field_cache[("DEMO", "10001")] = [
        fm("description", "Description", required=False),
        fm("priority", "Priority", required=False),
    ]
    r.sent(summary="Draft rollback steps", fields="description,priority")
    ui = ScriptedUi(choices=[0])
    res = await r.reconcile(OP_X, ui)
    assert ("Create again without Description, Priority? Add them in Jira afterwards"
            in ui.prompts[0])
    assert res.state == "confirmed" and len(r.creates()) == 1
    new_sent = next(ln for ln in r.lines() if ln.get("state") == "sent" and ln["op"] != OP_X)
    assert "fields" not in new_sent
    c = r.creates()[0][1]
    assert "description" not in c and "priority" not in c
    assert r.log.operations()[OP_X].state == "abandoned"


async def test_create_again_with_fields_without_cache_uses_ids(r):
    r = r()
    r.sent(summary="Draft rollback steps", fields="customfield_10010,description")
    ui = ScriptedUi(choices=[0])
    await r.reconcile(OP_X, ui)
    assert ("Create again without customfield_10010, description? Add them in Jira afterwards"
            in ui.prompts[0])


async def test_create_again_choice_with_fields_names_fields_in_candidate_list(r):
    r = r()
    r.issue(7, "Something else", ago=5)
    r.sent(fields="description,priority")
    ui = ScriptedUi(choices=[1, 0])  # not the candidate; create it again
    res = await r.reconcile(OP_X, ui)
    assert ("Create again without description, priority? Add them in Jira afterwards"
            in ui.prompts[0])
    assert res.state == "confirmed" and len(r.creates()) == 1


async def test_create_again_keeps_parent_and_assignee_mode(r):
    r = r()
    r.issue(5, "Parent")
    r.log.append(OP_X, "create", "sent", project="DEMO", type="Sub-task", parent="DEMO-5",
                 assignee="none", summary="Verify return path")
    r.fake.issues = [i.model_copy(update={"hierarchy_level": 0}) for i in r.fake.issues]
    res = await r.reconcile(OP_X, ScriptedUi(choices=[1, 0]))  # DEMO-5 offered; none of these
    assert res.state == "confirmed"
    c = r.creates()[0][1]
    assert c["parent"] == {"key": "DEMO-5"} and c["assignee"] is None and c["issuetype"] == {"id": "10003"}


async def test_sent_without_followup_is_unknown_on_next_start(r):  # AC9 (e)
    r = r()
    r.sent()
    assert [(o.op, o.state) for o in r.log.unresolved()] == [(OP_X, "unknown")]
    res = await r.run(LogPendingRequest())
    assert isinstance(res, PendingList) and [(o.op, o.state) for o in res.ops] == [(OP_X, "unknown")]


async def test_candidates_exclude_keys_of_other_ops(r):
    r = r()
    r.issue(1, "Investigate timeout", ago=10)
    r.log.append(OP_B, "create", "sent", project="DEMO", summary="Investigate timeout")
    r.log.append(OP_B, "create", "acked", key="DEMO-1")
    r.log.append(OP_B, "create", "confirmed", key="DEMO-1")
    r.sent()
    e = await r.reconcile_fails(OP_X)
    assert e.extra["candidates"] == [] and "Nothing matching" in e.message
    assert r.prop_calls() == []


async def test_search_lag_polls_then_finds(r):
    r = r(search_lag=2)
    op = await r.lost()
    res = await r.reconcile(op)
    assert res.key == "DEMO-1" and r.sleeps == [0, 10, 10] and len(r.fake.created) == 1


async def test_marked_issue_found_even_if_summary_changed(r):
    r = r()
    op = await r.lost(add(summary="Investigate timeout"))
    r.fake.issues = [i.model_copy(update={"summary": "Renamed in Jira"}) for i in r.fake.issues]
    r.issue(2, "Investigate timeout", ago=-5)  # same summary, newer, unmarked: checked first
    res = await r.reconcile(op)
    assert (res.state, res.key) == ("confirmed", "DEMO-1")
    assert set(r.prop_calls()) == {"DEMO-1", "DEMO-2"}


async def test_property_permission_error_skips_candidate(r):
    r = r()
    op = await r.lost()
    r.issue(9, "Other", ago=-5)  # newest first: checked before DEMO-1
    r.fake.fail_next("get_issue_property", JbenchError(ExitCode.PERMISSION, "permission_denied", "no"))
    res = await r.reconcile(op)
    assert res.key == "DEMO-1" and r.prop_calls()[:2] == ["DEMO-9", "DEMO-1"]


async def test_zero_candidates_offers_create_again(r):
    r = r()
    r.sent(project="OPS", summary="Rotate certs")
    ui = ScriptedUi(choices=[0])
    res = await r.reconcile(OP_X, ui)
    assert ui.prompts[0] == ("Nothing matching was found in OPS. Jira search can lag; create it again? "
                             "Create it again Decide later")
    assert res.state == "confirmed" and res.key == "OPS-1" and r.sleeps == [0, 10, 10, 10]
    assert r.log.operations()[OP_X].state == "abandoned"


async def test_acked_op_retry_retrieval_confirms(r):
    r = r()
    r.fake.fail_next("get_issue", JbenchError(ExitCode.NETWORK, "network", "could not connect"))
    acked = await r.run(add())
    assert acked.state == "acked"
    res = await r.run(ReconcileRequest(op=acked.op))
    assert (res.state, res.key) == ("confirmed", "DEMO-1")
    assert len(r.creates()) == 1 and r.states() == ["sent", "acked", "confirmed"]
    assert not [c for c in r.fake.calls if c[0] == "search"]


async def test_window_is_relative_not_absolute(r):
    r = r()
    r.sent()
    with pytest.raises(JbenchError):
        await rec.reconcile(r.log.operations()[OP_X], ctx=r.ctx, ui=ScriptedUi(interactive=False),
                            sleep=r.sleep, delays=(0,), now=lambda: r.fake.now + timedelta(seconds=150))
    jql = next(c[1] for c in r.fake.calls if c[0] == "search")
    assert jql == ("project = DEMO AND creator = currentUser() AND created >= -5m "
                   "ORDER BY created DESC")
    assert "created >= -" in jql and not re.search(r"\d{4}[-/]\d\d", jql) and "timeout" not in jql


async def test_search_reads_at_most_two_pages(r):
    r = r(page_size=1)
    for n in range(1, 5):
        r.issue(n, f"x{n}", ago=n)
    r.sent()
    with pytest.raises(JbenchError) as e:
        await rec.reconcile(r.log.operations()[OP_X], ctx=r.ctx, ui=ScriptedUi(interactive=False),
                            sleep=r.sleep, delays=(0,), now=lambda: r.fake.now)
    assert e.value.extra["candidates"] == ["DEMO-1", "DEMO-2"]
    assert len([c for c in r.fake.calls if c[0] == "search"]) == 2


async def test_reconcile_request_lookup(r, monkeypatch):
    r = r()
    e = await r.fail(ReconcileRequest(op=OP_X))
    assert (e.code, e.message) == (ExitCode.NOT_FOUND, f"no operation {OP_X} in the action log")
    r.log.append(OP_X, "create", "sent", project="DEMO", summary="X")
    r.log.append(OP_X, "create", "confirmed", key="DEMO-4")
    res = await r.run(ReconcileRequest(op=OP_X.lower()))
    assert res == Message(text=f"operation {OP_X} is already confirmed (DEMO-4)")
    with pytest.raises(JbenchError) as e:
        ReconcileRequest(op="nope")
    assert e.value.code == ExitCode.USAGE


async def test_reconcile_never_holds_write_lock_across_prompt(r):
    r = r()
    r.sent()
    locked = []

    class Ui(ScriptedUi):
        async def choose(self, title, options):
            locked.append(r.ctx.write_lock.locked())
            return await super().choose(title, options)

    await r.reconcile(OP_X, Ui(choices=[0]))
    assert locked == [False]


@pytest.mark.parametrize("how", ["unknown_type", "field_prompt_cancelled"])
async def test_create_again_failing_before_send_keeps_old_op(r, how):
    from jbench.errors import Cancelled
    from tests.services.test_capture import fm
    r = r(fields={("DEMO", "10001"): [fm("customfield_1", "Team")]})
    r.log.append(OP_X, "create", "sent", project="DEMO", parent="-", assignee="me",
                 summary="Draft rollback steps", type="Gone" if how == "unknown_type" else "Task")

    class Ui(ScriptedUi):
        async def ask_fields(self, title, specs, values):
            raise Cancelled()

    with pytest.raises(JbenchError):
        await r.reconcile(OP_X, Ui(choices=[0, 0]))
    assert r.creates() == [] and [o.op for o in r.log.unresolved()] == [OP_X]
    assert "abandoned" not in r.states()


async def test_create_again_rejected_after_send_still_abandons(r):
    r = r(required_server_fields={"DEMO": ["customfield_9"]})
    r.sent(summary="Draft rollback steps")
    with pytest.raises(JbenchError):
        await r.reconcile(OP_X, ScriptedUi(choices=[0]))
    assert len(r.creates()) == 1 and r.log.operations()[OP_X].state == "abandoned"


async def test_acked_retry_protects_real_issue_id_in_store(r):
    from jbench.store import BoardStore
    r = r()
    r.ctx.store = store = BoardStore()
    r.fake.fail_next("get_issue", JbenchError(ExitCode.NETWORK, "network", "could not connect"))
    acked = await r.run(add())
    store.clear("empty", None)  # a fresh process: the original ack is gone
    await r.run(ReconcileRequest(op=acked.op))
    assert [i.key for i in store.issues()] == ["DEMO-1"]
    from jbench.results import IssueList
    store.apply_collection(store.begin_collection(), IssueList(issues=[], complete=True, title="t"))
    assert [i.key for i in store.issues()] == ["DEMO-1"]  # ack retention applies to the real id
    assert store.take_rereads() == ["DEMO-1"]


async def test_truncated_search_never_offers_create_again(r):
    r = r(page_size=1)
    for n in (1, 2, 3):
        r.issue(n, f"x{n}", ago=n)
    for n in (1, 2):
        r.log.append(f"0123456789AB{n}", "create", "acked", key=f"DEMO-{n}")
    r.sent()
    e = await r.reconcile_fails(OP_X)
    assert e.code == ExitCode.UNKNOWN_OUTCOME and e.extra["candidates"] == []
    assert "Nothing matching" not in e.message and "truncated" in e.message
    ui = ScriptedUi(choices=[0])
    e = await r.reconcile_fails(OP_X, ui)
    assert e.code == ExitCode.UNKNOWN_OUTCOME and "create it again" not in ui.prompts[0].lower()
    assert r.creates() == []


async def test_acked_retry_log_failure_keeps_key(r):
    from tests.services.test_capture import _fail_append_on
    r = r()
    r.fake.fail_next("get_issue", JbenchError(ExitCode.NETWORK, "network", "could not connect"))
    acked = await r.run(add())
    _fail_append_on(r.log, "confirmed")
    res = await r.run(ReconcileRequest(op=acked.op))
    assert (res.state, res.key) == ("acked", "DEMO-1")
    assert "created DEMO-1; the action log could not be updated" in res.warnings
    assert len(r.creates()) == 1 and r.states() == ["sent", "acked"]


async def test_create_again_keeps_new_result_when_abandon_cannot_be_logged(r):
    from tests.services.test_capture import _fail_append_on
    r = r()
    r.sent(summary="Draft rollback steps")
    _fail_append_on(r.log, "abandoned")
    res = await r.reconcile(OP_X, ScriptedUi(choices=[0]))
    assert (res.state, res.key) == ("confirmed", "DEMO-1") and len(r.creates()) == 1
    assert f"could not mark {OP_X} as abandoned in the action log" in res.warnings
    assert [o.op for o in r.log.unresolved()] == [OP_X]


async def test_reconcile_marker_match_log_failure_keeps_key(r):
    from jbench.cli.main import _exit_code
    from tests.services.test_capture import _fail_append_on
    r = r()
    op = await r.lost()
    _fail_append_on(r.log, "acked")
    res = await r.reconcile(op)
    assert (res.state, res.key) == ("confirmed", "DEMO-1")
    assert "DEMO-1 found; the action log could not be updated" in res.warnings
    assert _exit_code(res) == 0 and len(r.creates()) == 1


async def test_reconcile_user_pick_log_failure_keeps_key(r):
    from tests.services.test_capture import _fail_append_on
    r = r(properties_supported=False)
    r.issue(8, "Investigate timeout", ago=20)
    r.sent()
    _fail_append_on(r.log, "acked")
    res = await r.reconcile(OP_X, ScriptedUi(choices=[0]))
    assert (res.state, res.key) == ("confirmed", "DEMO-8")
    assert "DEMO-8 found; the action log could not be updated" in res.warnings
