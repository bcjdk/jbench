"""Design note 2026-12-24: transitions to the issue's current status are never offered or sent;
one comparison rule (status ids, else names = uncertain); re-read before every send."""
import asyncio

import pytest

from jbench.errors import ExitCode, JbenchError
from jbench.models import TransitionMeta
from jbench.services.transition import label
from tests.helpers import ScriptedUi
from tests.services.test_transition import (
    KEY,
    OP_X,
    HookUi,
    W,
    conflict_on_post,
    old_op,
)

CAT = {"To Do": "new", "In Progress": "indeterminate", "Done": "done", "Closed": "done"}


def tm(statuses=("To Do", "In Progress", "Done")):
    """Team-managed style: every status can go to every status, itself included; each
    transition is named after its destination."""
    return {s: [TransitionMeta(id=f"{n}{m}", name=d, to_status=d, to_category=CAT[d])
                for m, d in enumerate(statuses, 1)]
            for n, s in enumerate(statuses, 1)}


@pytest.fixture
def w(tmp_path):
    return lambda **kw: W(tmp_path, **kw)


def reads(w):
    return [c for c in w.fake.calls if c[0] == "get_issue"]


async def picker_options(w, status, cat):
    w = w(status=status, cat=cat, workflow=tm())
    ui = ScriptedUi(choices=[0])
    await w.change(None, ui=ui)
    return w, ui


# ---- picker, labels

async def test_picker_excludes_current_status_and_uses_destination_only_labels(w):
    w, ui = await picker_options(w, "In Progress", "indeterminate")
    assert ui.prompts == [f"{KEY} · In Progress → ? To Do Done"]
    assert w.fake.transitioned[0][1] == "21"  # the first option: To Do


def test_label_destination_only_when_name_equals_destination():
    same = TransitionMeta(id="1", name=" in progress ", to_status="In Progress",
                          to_category="indeterminate")
    other = TransitionMeta(id="2", name="Start progress", to_status="In Progress",
                           to_category="indeterminate")
    assert label(same, []) == "In Progress"
    assert label(other, []) == "Start progress → In Progress"


async def test_needs_suffix_kept_with_destination_only_label(w):
    from tests.helpers import DEFAULT_WORKFLOW
    resolution = DEFAULT_WORKFLOW["In Progress"][0].fields
    wf = tm()
    wf["In Progress"][2] = wf["In Progress"][2].model_copy(update={"fields": resolution})
    w = w(workflow=wf)
    ui = HookUi(choices=[1], fields=[{"resolution": "1"}])
    await w.change(None, ui=ui)
    assert ui.prompts[0].endswith("To Do Done (needs: Resolution)")


async def test_available_list_uses_same_label_rule(w):
    w = w(workflow={"In Progress": [
        TransitionMeta(id="1", name="Resolve", to_status="Done", to_category="done"),
        TransitionMeta(id="2", name="To Do", to_status="To Do", to_category="new")]})
    e = await w.fail("Archived")
    assert e.message.endswith("available: Resolve → Done, To Do")


# ---- already there

async def test_done_on_done_issue_exit_6_nothing_sent(w):
    for wf in (tm(), {"Done": [TransitionMeta(id="1", name="Close", to_status="Closed",
                                              to_category="done")]}):
        w1 = w(status="Done", cat="done", workflow=wf)
        e = await w1.fail(done=True)
        assert (e.code, e.category) == (ExitCode.NOT_FOUND, "no_such_transition")
        assert e.message == f"{KEY} is already Done (Done); nothing was changed"
        assert w1.posts() == [] and w1.lines() == []


async def test_status_target_equal_current_exit_6(w):
    w = w(workflow=tm())
    e = await w.fail("in progress")
    assert (e.code, e.category) == (ExitCode.NOT_FOUND, "no_such_transition")
    assert e.message == f"{KEY} is already in In Progress; nothing was changed"
    assert w.posts() == [] and w.lines() == []


async def test_target_current_beats_transition_named_like_it_that_leads_elsewhere(w):
    wf = {"To Do": [TransitionMeta(id="1", name="To Do", to_status="In Progress",
                                   to_category="indeterminate")]}
    w = w(status="To Do", cat="new", workflow=wf)
    e = await w.fail("To Do")
    assert e.code == ExitCode.NOT_FOUND and "already in To Do" in e.message
    assert w.posts() == [] and w.lines() == []


async def test_unknown_category_self_transition_does_not_hide_the_veto(w):
    wf = {"In Progress": [
        TransitionMeta(id="1", name="In Progress", to_status="In Progress", to_category="unknown"),
        TransitionMeta(id="2", name="Finish", to_status="Done", to_category="done")]}
    w = w(workflow=wf)
    e = await w.fail(done=True)
    assert (e.code, e.category) == (ExitCode.NEEDS_INPUT, "ambiguous_transition")
    assert w.posts() == [] and w.lines() == []


async def test_already_done_beats_unknown_category_transitions(w):
    wf = {"Done": [TransitionMeta(id="1", name="Odd", to_status="Odd", to_category="unknown")]}
    w = w(status="Done", cat="done", workflow=wf)
    e = await w.fail(done=True)
    assert e.code == ExitCode.NOT_FOUND and "already Done" in e.message
    assert w.posts() == []


async def test_r_empty_and_e_empty_messages(w):
    w1 = w(status="To Do", cat="new", workflow={"To Do": []})
    e = await w1.fail("Done")
    assert e.code == ExitCode.NOT_FOUND and "permission" in e.message
    only_self = {"In Progress": [TransitionMeta(id="1", name="In Progress",
                                                to_status="In Progress",
                                                to_category="indeterminate")]}
    w2 = w(workflow=only_self)
    for kw in ({"target": "Done"}, {}):
        e = await w2.fail(**kw)
        assert (e.code, e.category) == (ExitCode.NOT_FOUND, "no_such_transition")
        assert e.message == f"{KEY} is already in In Progress; no other transition is available"
    assert w2.posts() == []


async def test_earlier_unknown_op_settled_before_already_there_exit(w):
    w = w(status="Done", cat="done", workflow=tm())
    old_op(w, frm="In Progress", to="Done")
    e = await w.fail("Done")
    assert e.code == ExitCode.NOT_FOUND
    assert w.log.operations()[OP_X].state == "observed"
    assert w.states() == ["sent", "observed"] and w.posts() == []


# ---- identity: ids, renames, missing ids

async def test_renamed_status_filtered_by_id_not_name(w):
    issue_status = {"status": "In Progress", "status_id": "3"}
    wf = {"In Progress": [
        TransitionMeta(id="1", name="Doing", to_status="Doing", to_status_id="3",
                       to_category="indeterminate"),
        TransitionMeta(id="2", name="Done", to_status="Done", to_status_id="5",
                       to_category="done")]}
    w = w(workflow=wf)
    w.fake.issues[0] = w.fake.issues[0].model_copy(update=issue_status)
    ui = ScriptedUi(choices=[0])
    r = await w.change(None, ui=ui)
    assert ui.prompts == [f"{KEY} · In Progress → ? Done"] and r.to_status == "Done"


async def test_missing_ids_fall_back_to_names_and_never_send_unattended(w):
    wf = tm()
    w1 = w(workflow=wf, status_ids=False)
    e = await w1.fail("Done")
    assert (e.code, e.category) == (ExitCode.NEEDS_INPUT, "ambiguous_transition")
    assert e.message == (f"jbench could not verify {KEY}'s status identity; choose the transition "
                         f"interactively or in Jira (jbench open {KEY})")
    assert "several possible" not in e.message
    assert w1.posts() == [] and w1.lines() == []
    # names still filter, and the interactive picker still works
    w2 = w(workflow=wf, status_ids=False)
    ui = ScriptedUi(choices=[0])
    r = await w2.change("Done", ui=ui)
    assert ui.prompts == [f"{KEY} · In Progress → ? Done"] and r.state == "confirmed"


# ---- freshness (comparison rule) and the pre-send re-read

def move_on_ask(w, **update):
    def fn():
        if not getattr(w, "moved", False):
            w.moved = True
            w.fake.issues[0] = w.fake.issues[0].model_copy(update=update)
    return fn


async def test_status_id_changed_with_same_name_counts_as_changed(w):
    w = w(workflow=tm())
    ui = HookUi(choices=[0, 0], on_ask=None)
    orig = w.fake.transitions

    async def transitions(key):
        ts = await orig(key)
        if not getattr(w, "moved", False):
            w.moved = True
            w.fake.issues[0] = w.fake.issues[0].model_copy(update={"status_id": "99"})
        return ts
    w.fake.transitions = transitions
    r = await w.change(None, ui=ui)
    assert ui.n_choose == 2 and len(w.posts()) == 1 and r.state == "confirmed"
    assert f"{KEY} changed in Jira: now In Progress" in r.notes


async def test_prompted_path_without_ids_still_notices_name_change(w):
    from tests.helpers import DEFAULT_WORKFLOW
    w = w(workflow=DEFAULT_WORKFLOW, status_ids=False)
    ui = HookUi(choices=[0, 0], fields=[{"resolution": "1"}, {"resolution": "1"}],
                on_ask=lambda: _move(w))
    r = await w.change(None, ui=ui)
    assert ui.n_choose == 2 and len(w.posts()) == 1
    assert f"{KEY} changed in Jira: now In Review" in r.notes


def _move(w):
    if not getattr(w, "moved", False):
        w.moved = True
        w.fake.move(KEY, "In Review", "indeterminate")


def move_after_transitions(w, status="Done", cat="done"):
    orig = w.fake.transitions

    async def transitions(key):
        ts = await orig(key)
        if not getattr(w, "moved", False):
            w.moved = True
            w.fake.move(key, status, cat)
        return ts
    w.fake.transitions = transitions


CLOSE_ONLY = {"In Progress": [TransitionMeta(id="41", name="Close", to_status="Done",
                                             to_category="done")],
              "Done": [TransitionMeta(id="1", name="Reopen", to_status="To Do", to_category="new")]}


async def test_moved_between_transitions_and_send_non_interactive_exit_7(w):
    w = w(workflow=CLOSE_ONLY)
    move_after_transitions(w)
    e = await w.fail("Close")
    assert (e.code, e.category) == (ExitCode.CONFLICT, "changed_in_jira")
    assert w.posts() == [] and w.lines() == []


async def test_moved_to_target_interactive_new_round_exit_6(w):
    w = w(workflow=CLOSE_ONLY)
    move_after_transitions(w)
    e = await w.fail("Done", ui=ScriptedUi(interactive=True))
    assert (e.code, e.category) == (ExitCode.NOT_FOUND, "no_such_transition")
    assert "already in Done" in e.message and w.posts() == []


async def test_forced_reoffer_where_target_is_now_current_exit_6(w):
    w = w(workflow=CLOSE_ONLY)
    conflict_on_post(w)
    e = await w.fail("Done", ui=ScriptedUi(interactive=True))
    assert (e.code, e.category) == (ExitCode.NOT_FOUND, "no_such_transition")
    assert "already in Done" in e.message
    assert len(w.posts()) == 1 and w.states() == ["sent", "rejected", "rejected"]


async def test_pre_send_reread_network_failure_exit_11_no_op(w):
    w = w(store=True, workflow=CLOSE_ONLY)
    orig, n = w.fake.get_issue, []

    async def get_issue(key):
        n.append(1)
        if len(n) == 2:
            raise JbenchError(ExitCode.NETWORK, "network", "timed out")
        return await orig(key)
    w.fake.get_issue = get_issue
    e = await w.fail("Close")
    assert e.code == ExitCode.NETWORK
    assert w.lines() == [] and w.posts() == [] and w.store.marks() == {}


async def test_pre_send_reread_cancel_propagates_no_op(w):
    w = w(store=True, workflow=CLOSE_ONLY)
    orig, n = w.fake.get_issue, []

    async def get_issue(key):
        n.append(1)
        if len(n) == 2:
            raise asyncio.CancelledError()
        return await orig(key)
    w.fake.get_issue = get_issue
    with pytest.raises(asyncio.CancelledError):
        await w.change("Close")
    assert w.lines() == [] and w.posts() == [] and w.store.marks() == {}


async def test_unattended_success_makes_three_issue_reads(w):
    w = w(workflow=CLOSE_ONLY)
    r = await w.change("Close")
    assert r.state == "confirmed" and len(reads(w)) == 3


async def test_lost_after_has_pre_send_read_but_no_confirmation_read(w):
    w = w(store=True, workflow=CLOSE_ONLY)
    w.fake.transition_outcome = "lost_after"
    e = await w.fail("Close")
    assert e.code == ExitCode.UNKNOWN_OUTCOME
    assert len(w.posts()) == 1 and w.states() == ["sent", "unknown"]
    assert len(reads(w)) == 2


async def test_pre_send_read_does_not_trigger_post_keyed_hooks(w):
    w = w(workflow=CLOSE_ONLY)
    seen = []

    async def hook():
        seen.append(1)
    w.after_post(hook)
    await w.change("Close")
    assert seen == [1]  # only the confirmation read follows the POST


# ---- _changed(): eligible transitions only

async def test_conflict_error_lists_only_eligible_transitions(w):
    w = w(store=True, workflow=tm())
    conflict_on_post(w, "Done", "done")
    e = await w.fail("To Do")
    assert (e.code, e.category) == (ExitCode.CONFLICT, "changed_in_jira")
    assert e.message.endswith("(now Done); available: To Do, In Progress")  # no "Done" self entry


# ---- the already-there exit is not an operation

async def test_already_there_creates_no_operation(w):
    w = w(status="Done", cat="done", workflow=tm())
    await w.fail(done=True)
    await w.fail("Done")
    assert w.lines() == []


# ---- malformed ids are unknown (never trusted), and uncertainty found at the pre-send re-read

def bad_id(model, value, **kw):
    """Built through validation: model_copy would skip it."""
    return type(model).model_validate({**model.model_dump(), "status_id" if hasattr(
        model, "status_id") else "to_status_id": value, **kw})


@pytest.mark.parametrize("bad", ["3\n", "3 ", "  ", "3\x1b", 3])
async def test_malformed_issue_id_never_sends_unattended(w, bad):
    wf = {"In Progress": [TransitionMeta(id="41", name="Close", to_status="Done",
                                         to_status_id="5", to_category="done")]}
    w = w(workflow=wf, status_ids=False)
    w.fake.issues[0] = bad_id(w.fake.issues[0], bad)
    e = await w.fail("Close")
    assert (e.code, e.category) == (ExitCode.NEEDS_INPUT, "ambiguous_transition")
    assert "could not verify" in e.message
    assert w.posts() == [] and w.lines() == []


@pytest.mark.parametrize("bad", ["3\n", "3 ", "  ", 5])
async def test_malformed_transition_id_never_sends_unattended(w, bad):
    t = TransitionMeta.model_validate({"id": "41", "name": "Close", "to_status": "Done",
                                       "to_category": "done", "to_status_id": bad})
    w = w(workflow={"In Progress": [t]}, status_ids=False)
    w.fake.issues[0] = w.fake.issues[0].model_copy(update={"status_id": "3"})
    e = await w.fail("Close")
    assert (e.code, e.category) == (ExitCode.NEEDS_INPUT, "ambiguous_transition")
    assert w.posts() == [] and w.lines() == []


@pytest.mark.parametrize("lose", [None, "3\n"])
async def test_id_lost_or_malformed_at_pre_send_reread_is_a_conflict_exit_7(w, lose):
    w = w(workflow=CLOSE_ONLY)
    orig, n = w.fake.get_issue, []

    async def get_issue(key):
        i = await orig(key)
        n.append(1)
        if len(n) == 2:
            i = bad_id(i, lose)
        return i
    w.fake.get_issue = get_issue
    e = await w.fail("Close")
    assert (e.code, e.category) == (ExitCode.CONFLICT, "changed_in_jira")
    assert w.posts() == [] and w.lines() == []
