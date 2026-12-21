import asyncio

import pytest

from jbench.errors import ExitCode, JbenchError
from jbench.results import IssueList, Message, TransitionResult
from jbench.services import reconcile as rec
from tests.helpers import ScriptedUi
from tests.services.test_transition import KEY, OP_X, W


@pytest.fixture
def w(tmp_path):
    return lambda **kw: W(tmp_path, **kw)


def sent(w, frm="In Progress", to="Done", op=OP_X, state=None, **extra):
    w.log.append(op, "transition", "sent", key=KEY, **{"from": frm}, transition="41", to=to)
    if state:
        w.log.append(op, "transition", state, **extra)


async def go(w, ui=None, op=OP_X):
    return await rec.reconcile_transition(w.log.operations()[op], ctx=w.ctx,
                                          ui=ui or ScriptedUi(interactive=False))


async def fails(w, ui=None) -> JbenchError:
    with pytest.raises(JbenchError) as e:
        await go(w, ui)
    return e.value


def status_lines(w):
    return [d for d in w.lines() if d["op"] == OP_X]


async def test_unknown_reached_target_is_observed_not_confirmed(w):
    w = w()
    sent(w, state="unknown", reason="timeout")
    w.fake.move(KEY, "Done", "done")
    res = await go(w)
    assert (res.state, res.status, res.to_status) == ("observed", "Done", "Done")
    last = status_lines(w)[-1]
    assert (last["state"], last["action"], last["status"]) == ("observed", "transition", "Done")
    assert w.log.unresolved() == [] and w.fake.transitioned == []


async def test_unknown_still_at_from_stays_unknown_non_interactive(w):
    w = w()
    sent(w, state="unknown", reason="timeout")
    e = await fails(w)
    assert e.code == ExitCode.UNKNOWN_OUTCOME
    assert e.message == f'still in "In Progress" — run jbench status {KEY} to choose again'
    assert w.fake.transitioned == [] and w.posts() == []
    assert [d["state"] for d in status_lines(w)] == ["sent", "unknown"]


async def test_unknown_still_at_from_decide_later_exit_10(w):
    w = w()
    sent(w)
    ui = ScriptedUi(interactive=True, choices=[1])
    e = await fails(w, ui)
    assert e.code == ExitCode.UNKNOWN_OUTCOME and "jbench status" in e.message
    assert w.fake.transitioned == []


async def test_unknown_still_at_from_user_resubmits_explicitly(w):
    w = w()
    sent(w, state="unknown", reason="timeout")
    # reconcile prompt: "Choose from the current transitions"; then the status picker: Close
    ui = ScriptedUi(interactive=True, choices=[0, 1])
    res = await go(w, ui)
    assert ui.prompts[0].startswith(f"{KEY} is still In Progress. Change its status now?")
    assert res.state == "confirmed" and res.status == "Done"
    assert len(w.fake.transitioned) == 1
    states = [(d["op"] == OP_X, d["state"]) for d in w.lines()]
    assert states.index((True, "abandoned")) > states.index((False, "acked"))
    assert w.log.operations()[OP_X].fields["reason"] == "superseded"
    assert w.log.unresolved() == []


async def test_unknown_elsewhere_is_observed_and_reoffers(w):
    w = w(status="To Do", cat="new")
    sent(w, frm="In Progress", to="Done")
    ui = ScriptedUi(interactive=True, choices=[1])
    res = await go(w, ui)
    assert (res.state, res.status) == ("observed", "To Do")
    assert ui.prompts[0].endswith("Choose a new status Leave it")
    assert w.log.operations()[OP_X].state == "observed" and w.fake.transitioned == []


async def test_unknown_elsewhere_user_chooses_new_status(w):
    w = w(status="To Do", cat="new")
    sent(w, frm="In Progress", to="Done")
    ui = ScriptedUi(interactive=True, choices=[0, 0])  # Choose a new status; Start
    res = await go(w, ui)
    assert res.state == "confirmed" and res.status == "In Progress"
    assert len(w.fake.transitioned) == 1
    assert w.log.operations()[OP_X].state == "observed"


async def test_unknown_elsewhere_non_interactive_is_observed(w):
    w = w(status="In Review", cat="indeterminate")
    sent(w)
    res = await go(w)
    assert res.state == "observed" and res.status == "In Review"
    assert w.fake.transitioned == []


async def test_acked_retry_retrieval_confirms(w):
    w = w(status="Done", cat="done")
    sent(w, state="acked")
    res = await go(w)
    assert (res.state, res.status) == ("confirmed", "Done")
    assert w.log.operations()[OP_X].state == "confirmed" and w.fake.transitioned == []
    assert w.posts() == []


async def test_read_failure_leaves_card_untouched_exit_10(w):
    w = w(store=True)
    sent(w, state="unknown", reason="timeout")
    w.fake.fail_next("get_issue", JbenchError(ExitCode.NOT_FOUND, "not_found", "gone"))
    e = await fails(w)
    assert e.code == ExitCode.UNKNOWN_OUTCOME and "gone" in e.message
    assert w.log.operations()[OP_X].state == "unknown"
    assert w.store.get("123").status == "In Progress"


async def test_never_auto_retried(w, tmp_path):
    for n, (status, cat, ui) in enumerate([("Done", "done", None), ("In Progress", "indeterminate", None),
                            ("To Do", "new", None),
                            ("In Progress", "indeterminate", ScriptedUi(interactive=True, choices=[1])),
                            ("To Do", "new", ScriptedUi(interactive=True, choices=[1]))]):
        w = W(tmp_path / str(n), status=status, cat=cat)
        sent(w, state="unknown", reason="timeout")
        try:
            await go(w, ui)
        except JbenchError:
            pass
        assert w.fake.transitioned == [], status
    w = W(tmp_path / "acked", status="Done", cat="done")
    sent(w, state="acked")
    await go(w)
    assert w.fake.transitioned == []


async def test_reconcile_dispatches_by_action(w):
    w = w(status="Done", cat="done")
    sent(w, state="unknown", reason="timeout")
    res = await rec.run(OP_X, w.ctx, ScriptedUi(interactive=False))
    assert isinstance(res, TransitionResult) and res.state == "observed"
    res = await rec.run(OP_X, w.ctx, ScriptedUi(interactive=False))
    assert isinstance(res, Message) and "already observed" in res.text
    w.log.append("0123456789ABD", "other", "sent", key=KEY)
    with pytest.raises(JbenchError) as e:
        await rec.run("0123456789ABD", w.ctx, ScriptedUi(interactive=False))
    assert e.value.code == ExitCode.USAGE


async def test_observed_updates_card_status_and_column(w):
    w = w(store=True)
    sent(w, state="unknown", reason="timeout")
    w.fake.move(KEY, "Done", "done")
    res = await go(w)
    card = w.store.get("123")
    assert (card.status, card.status_category) == ("Done", "done")
    m = w.store.marks()[KEY]
    assert (m.state, m.op, m.status, m.to_status) == ("observed", OP_X, "Done", "Done")
    assert res.state == "observed"


async def test_reconcile_read_beats_older_refresh(w):
    w = w(store=True)
    sent(w, state="unknown", reason="timeout")
    started = w.store.begin_collection()
    stale = [w.fake.issues[0]]  # still In Progress
    w.fake.move(KEY, "Done", "done")
    await go(w)
    w.store.apply_collection(started, IssueList(issues=stale, complete=True, title="t"))
    assert w.store.get("123").status == "Done"


async def test_still_at_from_refreshes_card(w):
    w = w(store=True)
    sent(w, state="unknown", reason="timeout")
    w.fake.issues[0] = w.fake.issues[0].model_copy(update={"summary": "fresh"})
    await fails(w)
    assert w.store.get("123").summary == "fresh"
    assert w.store.marks() == {} or w.store.marks()[KEY].state == "unknown"


async def test_cancel_after_durable_observed_settles_mark(w, monkeypatch):
    from jbench.services import transition as tmod
    w = w(store=True)
    sent(w, state="unknown", reason="timeout")
    w.fake.move(KEY, "Done", "done")
    w.store.set_mark(tmod.StatusMark(op=OP_X, key=KEY, state="unknown", to_status="Done"))
    real = tmod._append

    async def append(log, op, state, **kw):
        await real(log, op, state, **kw)
        if state == "observed":
            raise asyncio.CancelledError()
    monkeypatch.setattr(tmod, "_append", append)
    with pytest.raises(asyncio.CancelledError):
        await go(w)
    assert w.log.operations()[OP_X].state == "observed"
    assert w.store.marks()[KEY].state == "observed"
