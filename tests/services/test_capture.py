import asyncio

import pytest

from jbench.actionlog import ActionLog
from jbench.cli.main import _exit_code
from jbench.config import ProjectPrefs, load_config, save_config
from jbench.context import AppContext
from jbench.errors import ExitCode, JbenchError
from jbench.executor import default_executor
from jbench.jira.fake import FakeJira
from jbench.models import AllowedValue, FieldMeta
from jbench.requests import AddRequest, SubRequest
from jbench.services import capture
from jbench.store import BoardStore
from tests.helpers import DEMO, ME, OTHER, ScriptedUi
from tests.services.test_destination import EPIC, OPS, STD, SUB, TASK, hier
from tests.test_config import make

OP_X = "0123456789ABC"


class W:
    def __init__(self, tmp_path, issues=(), fields=None, **kw):
        self.fake = FakeJira(list(issues), [DEMO, OPS], issue_types={"DEMO": list(STD), "OPS": list(STD)},
                             fields=fields or {}, **kw)
        self.cfg = make()
        save_config(self.cfg)  # capability saves merge into the file on disk
        tmp_path.mkdir(parents=True, exist_ok=True)
        self.log = ActionLog(tmp_path / "actions.log")
        self.ctx = AppContext.for_tests(self.fake, self.cfg, actionlog=self.log)
        self.ctx.working_context = None

    async def run(self, req, ui=None):
        return await default_executor(self.ctx).run(req, ui or ScriptedUi(interactive=False))

    async def fail(self, req, ui=None) -> JbenchError:
        with pytest.raises(JbenchError) as e:
            await self.run(req, ui)
        return e.value

    def lines(self):
        return [ActionLog.parse(ln) for ln in self.log.lines(1000)]

    def states(self):
        return [d["state"] for d in self.lines()]

    def creates(self):
        return [c for c in self.fake.calls if c[0] == "create_issue"]


@pytest.fixture
def w(tmp_path):
    return lambda **kw: W(tmp_path, **kw)


def add(summary="Draft rollback steps", project="DEMO", **kw):
    return AddRequest(summary=summary, project=project, **kw)


class FieldUi(ScriptedUi):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.specs = []

    async def ask_fields(self, title, specs, values):
        self.specs.append(([s.field_id for s in specs], dict(values)))
        return await super().ask_fields(title, specs, values)


def fm(fid, name, required=True, schema_type="string", **kw):
    return FieldMeta(field_id=fid, name=name, required=required, has_default=False,
                     schema_type=schema_type, **kw)


async def test_add_confirmed_logs_sent_acked_confirmed(w):
    w = w()
    seen = []
    orig = w.fake.create_issue

    async def create(fields, properties):
        seen.append(w.states())
        return await orig(fields, properties)

    w.fake.create_issue = create
    r = await w.run(add())
    assert seen == [["sent"]]
    assert w.states() == ["sent", "acked", "confirmed"]
    sent = w.lines()[0]
    assert (sent["action"], sent["project"], sent["type"], sent["parent"], sent["assignee"],
            sent["summary"]) == ("create", "DEMO", "Task", "-", "me", "Draft rollback steps")
    assert w.lines()[1]["key"] == w.lines()[2]["key"] == "DEMO-1"
    assert (r.state, r.key, r.project, r.project_name, r.assigned_to_me) == (
        "confirmed", "DEMO-1", "DEMO", "Demo", True)
    assert r.url == "https://example.atlassian.net/browse/DEMO-1"
    assert w.fake.properties[("DEMO-1", "jbench.op")] == {"op": r.op}
    assert _exit_code(r) == 0


@pytest.mark.parametrize("bad", ["", " ", "x" * 256, "a\nb", "a\tb", "a\x7fb", "a\x00b"])
def test_add_rejects_bad_summary_before_logging(bad):
    for make_req in (lambda: AddRequest(summary=bad), lambda: SubRequest(parent="DEMO-1", summary=bad)):
        with pytest.raises(JbenchError) as e:
            make_req()
        assert (e.value.code, e.value.category) == (ExitCode.USAGE, "invalid_summary")


def test_request_validation_normalises_keys():
    r = AddRequest(summary="  x  ", project=" demo ", new_despite_unknown=OP_X)
    assert (r.summary, r.project) == ("x", "DEMO")
    assert AddRequest(summary="y" * 255).summary == "y" * 255
    assert SubRequest(parent="demo-5", summary="x").parent == "DEMO-5"
    for kw in ({"project": "DEMO\x1b"}, {"new_despite_unknown": "nope"}):  # DEMO-1: see destination
        with pytest.raises(JbenchError) as e:
            AddRequest(summary="x", **kw)
        assert e.value.code == ExitCode.USAGE
    with pytest.raises(JbenchError):
        SubRequest(parent="DEMO", summary="x")


async def test_assignee_modes_payload(w):
    w = w()
    for mode in ("me", "default", "none"):
        await w.run(add(assignee=mode))
    f = [c[1] for c in w.creates()]
    assert f[0]["assignee"] == {"accountId": ME}
    assert "assignee" not in f[1]
    assert f[2]["assignee"] is None
    assert [c[1]["summary"] for c in w.creates()] == ["Draft rollback steps"] * 3


async def test_me_rejected_offers_default_or_none(w):
    w = w(reject_assignee_me={"DEMO"}, default_assignee={"DEMO": ME})
    ui = ScriptedUi(choices=[0])
    r = await w.run(add(), ui)
    assert r.state == "confirmed" and r.assignee == "default"
    assert "Jira rejected assigning it to you" in ui.prompts[0]
    ops = list(w.log.operations().values())
    assert [(o.state, o.fields.get("reason")) for o in ops] == [("rejected", "assignee"),
                                                                ("confirmed", None)]
    assert "assignee" not in w.creates()[1][1]
    # non-interactive: a hint, nothing resent
    w2 = W(w.log.path.parent / "b", reject_assignee_me={"DEMO"})
    e = await w2.fail(add())
    assert (e.code, e.category) == (ExitCode.REJECTED, "assignee_rejected")
    assert "--assignee default or --assignee none" in e.message
    assert w2.states() == ["sent", "rejected"] and w2.lines()[1]["reason"] == "assignee"
    assert len(w2.creates()) == 1


async def test_me_rejected_choose_none_and_cancel(w):
    w = w(reject_assignee_me={"DEMO"})
    await w.run(add(), ScriptedUi(choices=[1]))
    assert w.creates()[1][1]["assignee"] is None
    e = await w.fail(add(summary="other"), ScriptedUi(choices=[2]))
    assert e.code == ExitCode.REJECTED and len(w.creates()) == 3


async def test_default_assignee_elsewhere_not_on_board(w):
    w = w(default_assignee={"DEMO": OTHER}, names={OTHER: "Alex Example"})
    w.ctx.store = store = BoardStore()
    r = await w.run(add(assignee="default"))
    assert r.state == "confirmed" and r.assigned_to_me is False
    assert any("DEMO-1 was created assigned to Alex Example, so it is not on your board" in n
               for n in r.notes)
    assert store.issues() == [] and store.pending() == []
    r2 = await w.run(add(summary="mine"))
    assert [i.key for i in store.issues()] == ["DEMO-2"] and store.pending() == []
    r3 = await w.run(add(summary="nobody", assignee="none"))
    assert any("DEMO-3 was created unassigned, so it is not on your board" in n for n in r3.notes)
    assert r2.notes == []


async def test_not_on_board_without_display_name_says_someone_else(w):
    w = w(default_assignee={"DEMO": OTHER})  # only ME has a name
    r = await w.run(add(assignee="default"))
    assert any("DEMO-1 was created assigned to someone else, so it is not on your board" in n
               for n in r.notes)


async def test_not_on_board_assignee_name_is_sanitized(w):
    w = w(default_assignee={"DEMO": OTHER}, names={OTHER: "Alex\x1b[31m Example"})
    r = await w.run(add(assignee="default"))
    assert any("DEMO-1 was created assigned to Alex[31m Example, so it is not on your board" in n
               for n in r.notes)


async def test_properties_unsupported_resends_without_marker_once(w):
    w = w(properties_supported=False)
    r = await w.run(add())
    c = w.creates()
    assert len(c) == 2 and c[0][2] and c[1][2] is None
    ops = list(w.log.operations().values())
    assert [(o.state, o.fields.get("reason")) for o in ops] == [
        ("rejected", "properties_unsupported"), ("confirmed", None)]
    assert ops[0].op != ops[1].op == r.op
    assert any("duplicate-protection marker" in x for x in r.warnings)
    assert w.ctx.require_config().capabilities["create_properties"] is False
    assert load_config().capabilities["create_properties"] is False
    await w.run(add(summary="second"))
    assert len(w.creates()) == 3 and w.creates()[2][2] is None


async def test_required_fields_one_dialog_then_create(w):
    pri = fm("priority", "Priority", schema_type="priority",
             allowed_values=[AllowedValue(id="1", name="High"), AllowedValue(id="2", name="Low")])
    w = w(fields={("DEMO", TASK.id): [fm("customfield_10010", "Team name"), pri,
                                      fm("summary", "Summary")]})
    ui = FieldUi(fields=[{"customfield_10010": "Core", "priority": "2"}])
    r = await w.run(add(), ui)
    assert r.state == "confirmed"
    assert ui.specs == [(["customfield_10010", "priority"], {})]
    assert ui.prompts == ["DEMO"]
    f = w.creates()[0][1]
    assert f["customfield_10010"] == "Core" and f["priority"] == {"id": "2"}
    # a later capture in the same session pre-fills the values
    ui2 = FieldUi(fields=[{"customfield_10010": "Core", "priority": "2"}])
    await w.run(add(summary="again"), ui2)
    assert ui2.specs[0][1] == {"customfield_10010": "Core", "priority": "2"}


async def test_required_fields_non_interactive_exit3(w):
    w = w(fields={("DEMO", TASK.id): [fm("customfield_10010", "Team name")]})
    e = await w.fail(add())
    assert e.code == ExitCode.NEEDS_INPUT and w.states() == []


async def test_server_names_more_fields_one_more_round_then_loop_guard(w):
    w = w(required_server_fields={"DEMO": ["customfield_2"]})
    orig = w.fake.create_issue

    async def create(fields, properties):  # metadata learns the field only on refetch
        w.fake.field_meta[("DEMO", TASK.id)] = [fm("customfield_2", "Approver note", required=False)]
        return await orig(fields, properties)

    w.fake.create_issue = create
    ui = FieldUi(fields=[{"customfield_2": "ok"}])
    r = await w.run(add(), ui)
    assert r.state == "confirmed" and ui.specs == [(["customfield_2"], {})]
    assert [c for c in w.fake.calls if c[0] == "create_fields"] == [("create_fields", "DEMO", TASK.id)] * 2
    assert w.creates()[1][1]["customfield_2"] == "ok"
    assert [o.state for o in w.log.operations().values()] == ["rejected", "confirmed"]

    # loop guard: Jira names a field we already supplied -> stop with its message
    w2 = W(w.log.path.parent / "g", fields={("DEMO", TASK.id): [fm("customfield_2", "Approver note", required=False)]})

    async def always(fields, properties):
        w2.fake.calls.append(("create_issue", fields, properties))
        raise JbenchError(ExitCode.REJECTED, "rejected", "Jira rejected the request: Approver note\x1b[2J is invalid",
                          field_errors={"customfield_2": "Approver note is invalid"})

    w2.fake.create_issue = always
    ui2 = FieldUi(fields=[{"customfield_2": "x"}])
    e = await w2.fail(add(), ui2)
    assert e.code == ExitCode.REJECTED and len(w2.creates()) == 2 and len(ui2.specs) == 1
    assert e.message == "Jira rejected the request: Approver note[2J is invalid"
    assert [o.state for o in w2.log.operations().values()] == ["rejected", "rejected"]


async def test_unsupported_required_field_nothing_sent(w):
    w = w(fields={("DEMO", TASK.id): [fm("customfield_1", "Team", schema_type="team"),
                                      fm("customfield_3", "Approver", schema_type="user")]})
    e = await w.fail(add(), ScriptedUi())
    assert (e.code, e.category) == (ExitCode.NEEDS_INPUT, "unsupported_fields")
    assert e.message == "DEMO needs fields jbench can't fill (Team, Approver); create it in Jira: jbench open DEMO"
    assert w.states() == [] and w.creates() == []


async def test_cancel_after_send_is_unknown(w):
    w = w()
    w.ctx.store = store = BoardStore()
    started = asyncio.Event()

    async def slow(fields, properties):
        w.fake.calls.append(("create_issue", fields, properties))
        started.set()
        await asyncio.sleep(30)

    w.fake.create_issue = slow
    task = asyncio.create_task(w.run(add()))
    await started.wait()
    task.cancel()
    with pytest.raises(JbenchError) as e:
        await task
    assert e.value.code == ExitCode.UNKNOWN_OUTCOME and "jbench reconcile" in e.value.message
    assert w.states() == ["sent", "unknown"] and w.lines()[1]["reason"] == "CancelledError"
    assert e.value.extra["op"] == w.lines()[0]["op"]
    assert [p.state for p in store.pending()] == ["unknown"]
    assert not w.ctx.write_lock.locked()


async def test_ack_then_failed_retrieval_is_acked_no_resubmit(w):
    w = w()
    w.ctx.store = store = BoardStore()
    w.fake.fail_next("get_issue", JbenchError(ExitCode.NETWORK, "network", "could not connect"))
    r = await w.run(add())
    assert (r.state, r.key) == ("acked", "DEMO-1") and _exit_code(r) == 12
    assert len(w.creates()) == 1 and w.states() == ["sent", "acked"]
    assert [(p.state, p.key) for p in store.pending()] == [("acked", "DEMO-1")]
    w.fake.fail_next("get_issue", JbenchError(ExitCode.PERMISSION, "permission_denied", "no"))
    r = await w.run(add(summary="hidden"))
    assert r.state == "acked-inaccessible" and _exit_code(r) == 12
    assert w.states()[-2:] == ["acked", "acked-inaccessible"] and w.lines()[-1]["key"] == "DEMO-2"


def _unknown_line(log, summary="Draft rollback steps", parent="-", project="DEMO"):
    log.append(OP_X, "create", "sent", project=project, type="Task", parent=parent,
               assignee="me", summary=summary)


async def test_duplicate_guard_requires_confirmation(w):
    w = w()
    _unknown_line(w.log)
    e = await w.fail(add())
    assert e.code == ExitCode.UNKNOWN_OUTCOME and OP_X in e.message and e.extra["op"] == OP_X
    assert w.creates() == []
    ui = ScriptedUi(confirms=[False])
    e = await w.fail(add(), ui)
    assert e.code == ExitCode.UNKNOWN_OUTCOME and f"(op {OP_X})" in ui.prompts[0]
    assert w.creates() == []
    assert (await w.run(add(), ScriptedUi(confirms=[True]))).state == "confirmed"
    assert (await w.run(add(new_despite_unknown=OP_X))).state == "confirmed"
    await w.run(add(summary="different"))  # other summaries are not guarded
    assert len(w.creates()) == 3


async def test_sub_creates_subtask_and_epic_child(w):
    w = w(issues=[hier(5, 0), hier(6, 1)])
    r = await w.run(SubRequest(parent="demo-5", summary="Verify return path"))
    f = w.creates()[0][1]
    assert f["parent"] == {"key": "DEMO-5"} and f["issuetype"] == {"id": SUB.id}
    assert w.lines()[0]["parent"] == "DEMO-5" and w.lines()[0]["type"] == "Sub-task"
    assert r.state == "confirmed"
    await w.run(SubRequest(parent="DEMO-6", summary="Child"))
    f = w.creates()[1][1]
    assert f["parent"] == {"key": "DEMO-6"} and f["issuetype"] == {"id": TASK.id}
    assert EPIC.id != TASK.id


def E(code, cat, **kw):
    return JbenchError(code, cat, "m", **kw)


ROWS = [
    (E(ExitCode.NETWORK, "network"), "rejected", "not_sent", 11),
    (E(ExitCode.NETWORK, "rate_limited"), "rejected", "rate_limited", 11),
    (E(ExitCode.AUTH, "auth_failed"), "rejected", "auth", 4),
    (E(ExitCode.AUTH, "redirect_refused"), "rejected", "redirect", 4),
    (E(ExitCode.PERMISSION, "permission_denied"), "rejected", "permission_denied", 5),
    (E(ExitCode.NOT_FOUND, "not_found"), "rejected", "not_found", 6),
    (E(ExitCode.CONFLICT, "conflict"), "rejected", "conflict", 7),
    (E(ExitCode.REJECTED, "rejected"), "rejected", "rejected", 8),
    (E(ExitCode.ACKED_DETAILS_UNAVAILABLE, "ack_unreadable"), "unknown", "ack_unreadable", 10),
    (E(ExitCode.UNKNOWN_OUTCOME, "unknown_outcome"), "unknown", "unknown_outcome", 10),
    (E(ExitCode.NETWORK, "server_error"), "unknown", "server_error", 10),
    (asyncio.CancelledError(), "unknown", "CancelledError", 10),
    (KeyboardInterrupt(), "unknown", "KeyboardInterrupt", 10),
    (RuntimeError("boom"), "unknown", "RuntimeError", 10),
]


@pytest.mark.parametrize("exc,state,reason,code", ROWS, ids=[r[2] for r in ROWS])
async def test_outcome_table(w, exc, state, reason, code):
    assert capture.classify(exc) == (state, reason, code)
    w = w()
    w.ctx.store = store = BoardStore()
    w.fake.fail_next("create_issue", exc)
    e = await w.fail(add())
    assert int(e.code) == code
    assert w.states() == ["sent", state] and w.lines()[1]["reason"] == reason
    assert len(w.creates()) == 1 and not w.ctx.write_lock.locked()
    assert [p.state for p in store.pending()] == (["unknown"] if state == "unknown" else [])


async def test_identity_changed_between_resolve_and_send(w):
    w = w()
    orig = w.fake.create_fields

    async def bump(*a):
        w.ctx.generation += 1
        return await orig(*a)

    w.fake.create_fields = bump
    e = await w.fail(add())
    assert (e.code, e.category) == (ExitCode.AUTH, "identity_changed")
    assert w.states() == [] and w.creates() == []


async def test_combined_400_one_resend(w):
    w = w(properties_supported=False, reject_assignee_me={"DEMO"}, required_server_fields={"DEMO": ["customfield_2"]},
          fields={("DEMO", TASK.id): [fm("customfield_2", "Approver note", required=False)]})
    ui = FieldUi(choices=[0], fields=[{"customfield_2": "v"}])
    r = await w.run(add(), ui)
    c = w.creates()
    assert len(c) == 2 and r.state == "confirmed"
    assert c[1][2] is None and "assignee" not in c[1][1] and c[1][1]["customfield_2"] == "v"
    ops = list(w.log.operations().values())
    assert [o.state for o in ops] == ["rejected", "confirmed"]
    assert "properties_unsupported" in ops[0].fields["reason"]


async def test_recent_and_relevant_feed_the_picker(w):
    w = w()
    w.ctx.store = store = BoardStore()
    from tests.helpers import mk
    store.apply_issue(store.token(), mk(1, project=OPS))
    _unknown_line(w.log, project="DEMO")
    w.log.append(OP_X, "create", "confirmed", key="DEMO-9")
    ui = ScriptedUi(choices=[0])
    r = await w.run(AddRequest(summary="pick"), ui)
    assert r.project == "DEMO"
    assert "DEMO OPS  Operations Search all projects" in ui.prompts[0]


async def test_pins_feed_the_picker(w):
    w = w()
    w.cfg = w.cfg.model_copy(update={"projects": ProjectPrefs(pins=["OPS"])})
    w.ctx.set_config(w.cfg)
    w.ctx.store = store = BoardStore()
    from tests.helpers import mk
    store.apply_issue(store.token(), mk(1, project=DEMO))
    ui = ScriptedUi(choices=[0])
    r = await w.run(AddRequest(summary="pick"), ui)
    assert r.project == "OPS"
    assert "OPS DEMO  Demo Search all projects" in ui.prompts[0]


async def test_confirm_helper_order(w):
    from tests.helpers import mk
    w = w(issues=[mk(7, assignee=ME)])
    w.ctx.store = store = BoardStore()
    calls = []

    def spy(obj, name):
        orig = getattr(obj, name)

        def f(*a, **kw):
            calls.append(name if name != "append" else a[2])
            return orig(*a, **kw)
        setattr(obj, name, f)

    for obj, name in ((store, "note_ack"), (store, "token"), (store, "apply_issue"), (w.log, "append")):
        spy(obj, name)
    orig_get = w.fake.get_issue

    async def get_issue(key):
        calls.append("get_issue")
        return await orig_get(key)

    w.fake.get_issue = get_issue
    r = await capture.confirm(w.ctx, OP_X, "7", "DEMO-7")
    assert calls == ["token", "note_ack", "token", "get_issue", "confirmed", "apply_issue"]
    assert r.state == "confirmed" and [i.key for i in store.issues()] == ["DEMO-7"]


@pytest.mark.parametrize("failing", ["acked", "rejected", "unknown"])
async def test_outcome_line_write_failure_is_unknown(w, failing):
    w = w()
    if failing == "rejected":
        w.fake.fail_next("create_issue", E(ExitCode.PERMISSION, "permission_denied"))
    elif failing == "unknown":
        w.fake.fail_next("create_issue", RuntimeError("boom"))
    orig = w.log.append

    def append(op, action, state, **kw):
        if state == failing:
            raise OSError("disk full")
        orig(op, action, state, **kw)

    w.log.append = append
    w.ctx.store = store = BoardStore()
    e = await w.fail(add())
    assert e.code == ExitCode.UNKNOWN_OUTCOME and e.extra["op"] == w.lines()[0]["op"]
    assert w.states() == ["sent"] and not w.ctx.write_lock.locked()
    assert [(p.op, p.state) for p in store.pending()] == [(e.extra["op"], "unknown")]  # never left "sent"


async def test_cancel_during_retrieval_is_acked_not_interrupted(w):
    w = w()
    started = asyncio.Event()

    async def slow_get(key):
        started.set()
        await asyncio.sleep(30)

    w.fake.get_issue = slow_get
    task = asyncio.create_task(w.run(add()))
    await started.wait()
    task.cancel()
    with pytest.raises(JbenchError) as e:
        await task
    assert e.value.code == ExitCode.ACKED_DETAILS_UNAVAILABLE and "DEMO-1" in e.value.message
    assert w.states() == ["sent", "acked"] and len(w.creates()) == 1


async def test_cancel_while_journaling_sent_logs_not_sent(w):
    import threading
    w = w()
    gate, entered = threading.Event(), asyncio.Event()
    loop = asyncio.get_running_loop()
    orig = w.log.append

    def slow_append(op, action, state, **kw):
        if state == "sent":
            loop.call_soon_threadsafe(entered.set)
            gate.wait(5)
        orig(op, action, state, **kw)

    w.log.append = slow_append
    task = asyncio.create_task(w.run(add()))
    await entered.wait()
    task.cancel()
    await asyncio.sleep(0.01)
    gate.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert w.states() == ["sent", "rejected"] and w.lines()[1]["reason"] == "not_sent"
    assert w.creates() == [] and not w.ctx.write_lock.locked()


async def test_server_named_field_jbench_cannot_fill_stops_after_one_post(w):
    w = w(required_server_fields={"DEMO": ["reporter"]},
          fields={("DEMO", TASK.id): [fm("reporter", "Reporter", required=False, schema_type="user")]})
    e = await w.fail(add(), ScriptedUi())
    assert (e.code, e.category) == (ExitCode.NEEDS_INPUT, "unsupported_fields") and "Reporter" in e.message
    assert len(w.creates()) == 1 and w.states() == ["sent", "rejected"]


def _fail_append_on(log: ActionLog, *states):
    orig = log.append

    def append(op, action, state, **kw):
        if state in states:
            raise OSError(28, "No space left on device")
        orig(op, action, state, **kw)
    log.append = append


@pytest.mark.parametrize("inaccessible", [False, True])
async def test_log_failure_after_create_keeps_key_as_acked(w, inaccessible):
    w = w()
    w.ctx.store = store = BoardStore()
    if inaccessible:
        w.fake.fail_next("get_issue", JbenchError(ExitCode.PERMISSION, "permission_denied", "no"))
    _fail_append_on(w.log, "confirmed", "acked-inaccessible")
    r = await w.run(add())
    assert (r.state, r.key, _exit_code(r)) == ("acked", "DEMO-1", 12)
    assert "created DEMO-1; the action log could not be updated" in r.warnings
    assert w.states() == ["sent", "acked"] and len(w.creates()) == 1
    assert [(p.state, p.key) for p in store.pending()] == [("acked", "DEMO-1")]


async def test_identity_blocked_between_resolve_and_send(w):
    w = w()
    orig = w.fake.create_fields

    async def block(*a):
        w.ctx.identity_blocked = "the token belongs to another account"
        return await orig(*a)

    w.fake.create_fields = block
    e = await w.fail(add())
    assert (e.code, e.category) == (ExitCode.AUTH, "identity_mismatch")
    assert w.states() == [] and w.creates() == []


@pytest.mark.parametrize("at", ["assignee", "fields"])
async def test_cancelling_prompt_after_rejected_send_exits_rejected(w, at):
    from jbench.errors import Cancelled
    if at == "assignee":
        w = w(reject_assignee_me={"DEMO"})
    else:
        w = w(required_server_fields={"DEMO": ["customfield_2"]},
              fields={("DEMO", TASK.id): [fm("customfield_2", "Approver note", required=False)]})

    class Ui(ScriptedUi):
        async def choose(self, title, options):
            raise Cancelled()

        async def ask_fields(self, title, specs, values):
            raise Cancelled()

    e = await w.fail(add(), Ui())
    assert (e.code, e.category) == (ExitCode.REJECTED, "rejected")
    assert e.message == "cancelled — the earlier create was rejected; nothing was created"
    assert w.states() == ["sent", "rejected"] and len(w.creates()) == 1


# ---- --field NAME=VALUE (slice 4b task 5) ----

def _opt_meta(*, with_low=True):
    vals = [AllowedValue(id="1", name="High"), AllowedValue(id="2", name="Medium")]
    if with_low:
        vals.append(AllowedValue(id="3", name="Low"))
    return [fm("description", "Description", required=False),
            fm("priority", "Priority", required=False, schema_type="priority", allowed_values=vals),
            fm("duedate", "Due date", required=True, schema_type="date")]


async def test_field_answers_required_prompt(w):
    w = w(fields={("DEMO", TASK.id): [fm("duedate", "Due date", schema_type="date")]})
    ui = FieldUi()
    r = await w.run(add(fields=["duedate=2026-01-31"]), ui)
    assert r.state == "confirmed" and ui.specs == [] and ui.prompts == []
    assert w.creates()[0][1]["duedate"] == "2026-01-31"


async def test_new_option_refetches_once_then_exit_2(w):
    w = w(fields={("DEMO", TASK.id): _opt_meta(with_low=False)})
    orig = w.fake.create_fields
    n = []

    async def fresh(project, type_id):
        n.append(1)
        if len(n) > 1:
            w.fake.field_meta[(project, type_id)] = _opt_meta()
        return await orig(project, type_id)

    w.fake.create_fields = fresh
    ui = ScriptedUi(interactive=False)
    r = await w.run(add(fields=["priority=Low", "duedate=2026-01-31"]), ui)
    assert r.state == "confirmed" and len(n) == 2
    assert w.creates()[0][1]["priority"] == {"id": "3"}

    w2 = W(w.log.path.parent / "g", fields={("DEMO", TASK.id): _opt_meta(with_low=False)})
    e = await w2.fail(add(fields=["priority=id:3", "duedate=2026-01-31"]))
    assert e.code == ExitCode.USAGE and "High (id:1)" in e.message
    assert [c for c in w2.fake.calls if c[0] == "create_fields"] == [("create_fields", "DEMO", TASK.id)] * 2
    assert w2.lines() == [] and w2.creates() == []


async def test_removed_option_rejected_by_jira_not_resent(w):
    w = w(fields={("DEMO", TASK.id): _opt_meta()})

    async def reject(fields, properties):
        w.fake.calls.append(("create_issue", fields, properties))
        raise JbenchError(ExitCode.REJECTED, "rejected", "Jira rejected the request: priority is invalid",
                          field_errors={"priority": "Priority is invalid"})

    w.fake.create_issue = reject
    e = await w.fail(add(fields=["priority=id:3", "duedate=2026-01-31"]))
    assert e.code == ExitCode.REJECTED
    assert len(w.creates()) == 1 and w.states() == ["sent", "rejected"]


async def test_invalid_value_nothing_logged_or_sent(w):
    w = w(fields={("DEMO", TASK.id): _opt_meta()})
    e = await w.fail(add(fields=["duedate=tomorrow"]))
    assert (e.code, e.category) == (ExitCode.USAGE, "invalid_field")
    assert w.lines() == [] and w.creates() == []
    e = await w.fail(add(fields=["Nope=1", "duedate=2026-01-31"]))
    assert e.code == ExitCode.USAGE and w.lines() == [] and w.creates() == []


async def test_unsupported_supplied_kind_exit_3_nothing_sent(w):
    w = w(fields={("DEMO", TASK.id): [fm("customfield_3", "Approver", required=False, schema_type="user")]})
    e = await w.fail(add(fields=["Approver=x"]))
    assert (e.code, e.category) == (ExitCode.NEEDS_INPUT, "unsupported_fields")
    assert w.lines() == [] and w.creates() == []


async def test_unsupported_required_still_stops_with_supplied(w):
    w = w(fields={("DEMO", TASK.id): [fm("customfield_3", "Approver", schema_type="user"),
                                      fm("description", "Description", required=False)]})
    e = await w.fail(add(fields=["Description=x"]))
    assert (e.code, e.category) == (ExitCode.NEEDS_INPUT, "unsupported_fields")
    assert w.lines() == [] and w.creates() == []


async def test_sent_line_records_field_ids_not_values(w):
    w = w(fields={("DEMO", TASK.id): _opt_meta()})
    r = await w.run(add(fields=["priority=High", "description=secret words\n\nmore", "duedate=2026-01-31"]))
    assert r.state == "confirmed"
    assert w.lines()[0]["fields"] == "description,duedate,priority"
    assert "secret words" not in w.log.path.read_text()
    f = w.creates()[0][1]
    assert f["priority"] == {"id": "1"} and len(f["description"]["content"]) == 2
    # no fields -> no fields= key
    await w.run(add(summary="plain", fields=["duedate=2026-01-31"]))
    w2 = W(w.log.path.parent / "n", fields={("DEMO", TASK.id): []})
    await w2.run(add())
    assert "fields" not in w2.lines()[0]


async def test_c1_control_in_field_value_nothing_logged_or_sent(w):
    w = w(fields={("DEMO", TASK.id): _opt_meta()})
    with pytest.raises(JbenchError) as e:
        add(fields=["description=a\u009bb", "duedate=2026-01-31"])
    assert (e.value.code, e.value.category) == (ExitCode.USAGE, "invalid_field_arg")
    assert not w.log.path.exists() and w.creates() == []
