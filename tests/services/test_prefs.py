"""Task 3: pin / unpin / alias preferences, stored through update_config."""
import pytest

from jbench.config import (
    ProjectPrefs,
    config_path,
    load_config,
    save_config,
    update_config,
)
from jbench.context import AppContext
from jbench.errors import ExitCode, JbenchError
from jbench.jira.fake import FakeJira
from jbench.requests import AliasRequest, PinRequest, UnpinRequest
from jbench.services.prefs import PrefsService
from tests.helpers import DEMO, ME, mk
from tests.services.test_destination import OPS, STD, WEB
from tests.test_config import make

SHADOW = ('project OPS now exists; alias "ops" (→ WEB) is ignored — '
          'remove it with jbench alias --remove ops')


def world(projects=(DEMO, OPS, WEB), **prefs):
    fake = FakeJira([mk(1, assignee=ME)], list(projects),
                    issue_types={p.key: list(STD) for p in projects})
    conf = make(projects=ProjectPrefs(**prefs))
    save_config(conf)
    ctx = AppContext.for_tests(fake, conf)
    svc = PrefsService(ctx)
    return fake, ctx, svc


def no_calls(fake):
    for name in ("get_project", "list_projects", "myself", "search"):
        fake.fail_next(name, AssertionError(f"unexpected Jira call: {name}"))
    return fake


async def test_pin_by_alias_and_name_stores_key():
    _fake, ctx, svc = world(aliases={"front": "WEB"})
    r = await svc.pin(PinRequest(project="front"))
    assert r.pins == ["WEB"] and r.aliases == {"front": "WEB"}
    assert r.confirmation == "Pinned WEB"
    assert load_config().projects.pins == ["WEB"]
    assert ctx.require_config().projects.pins == ["WEB"]

    r = await svc.pin(PinRequest(project="Operations"))
    assert r.pins == ["WEB", "OPS"] and r.confirmation == "Pinned OPS"
    assert load_config().projects.pins == ["WEB", "OPS"]


async def test_duplicate_pin_is_noted_and_not_duplicated():
    _fake, _ctx, svc = world(pins=["OPS"])
    r = await svc.pin(PinRequest(project="ops"))
    assert r.pins == ["OPS"]
    assert r.confirmation is None
    assert r.notes == ["OPS is already pinned"]
    assert load_config().projects.pins == ["OPS"]


async def test_pin_notes_shadowed_alias_as_warning():
    _fake, _ctx, svc = world(aliases={"ops": "WEB"})
    r = await svc.pin(PinRequest(project="ops"))
    assert r.pins == ["OPS"]
    assert r.warnings == [SHADOW]


async def test_pin_unknown_project_exit_6_nothing_saved():
    _fake, _ctx, svc = world()
    with pytest.raises(JbenchError) as e:
        await svc.pin(PinRequest(project="NOPE"))
    assert e.value.code == ExitCode.NOT_FOUND
    assert load_config().projects.pins == []


async def test_unpin_of_deleted_project_is_local_first():
    fake, _ctx, svc = world(projects=(DEMO, OPS), pins=["GONE"])
    no_calls(fake)
    r = await svc.unpin(UnpinRequest(project="gone"))
    assert r.pins == [] and r.confirmation == "Unpinned GONE"
    assert fake.calls == []
    assert load_config().projects.pins == []


async def test_unpin_by_name_resolves_then_removes():
    fake, _ctx, svc = world(pins=["OPS"])
    r = await svc.unpin(UnpinRequest(project="Operations"))
    assert r.pins == [] and r.confirmation == "Unpinned OPS"
    assert load_config().projects.pins == []
    assert [c[0] for c in fake.calls]


async def test_unpin_not_pinned_exit_0_nothing_saved():
    _fake, _ctx, svc = world(pins=["OPS"])
    before = config_path().read_bytes()
    r = await svc.unpin(UnpinRequest(project="WEB"))
    assert r.pins == ["OPS"]
    assert r.notes == ["WEB is not pinned"]
    assert config_path().read_bytes() == before

    r = await svc.unpin(UnpinRequest(project="NOPE"))
    assert r.notes == ["NOPE is not pinned"]
    assert config_path().read_bytes() == before


async def test_alias_list_and_pin_list_need_no_jira():
    fake, _ctx, svc = world(pins=["OPS"], aliases={"front": "WEB"})
    no_calls(fake)
    r = await svc.alias(AliasRequest())
    assert (r.pins, r.aliases) == (["OPS"], {"front": "WEB"})
    r = await svc.pin(PinRequest())
    assert (r.pins, r.aliases) == (["OPS"], {"front": "WEB"})
    assert fake.calls == []


async def test_blocked_identity_refuses_pin_and_alias_before_any_call():
    fake, ctx, svc = world()
    ctx.identity_blocked = "the token belongs to another account"
    before = config_path().read_bytes()
    with pytest.raises(JbenchError) as e:
        await svc.pin(PinRequest(project="OPS"))
    assert (e.value.code, e.value.category) == (ExitCode.AUTH, "identity_mismatch")
    assert e.value.message == "the token belongs to another account"
    with pytest.raises(JbenchError) as e:
        await svc.alias(AliasRequest(name="front", project="WEB"))
    assert (e.value.code, e.value.category) == (ExitCode.AUTH, "identity_mismatch")
    assert fake.calls == []
    assert config_path().read_bytes() == before


async def test_blocked_identity_refuses_unpin_that_needs_jira():
    fake, ctx, svc = world(pins=["OPS"])
    ctx.identity_blocked = "the token belongs to another account"
    before = config_path().read_bytes()
    with pytest.raises(JbenchError) as e:
        await svc.unpin(UnpinRequest(project="WEB"))
    assert e.value.code == ExitCode.AUTH
    assert fake.calls == []
    assert config_path().read_bytes() == before


async def test_blocked_identity_allows_local_list_and_removal():
    fake, ctx, svc = world(pins=["OPS"], aliases={"front": "WEB"})
    ctx.identity_blocked = "the token belongs to another account"
    no_calls(fake)
    assert (await svc.pin(PinRequest())).pins == ["OPS"]
    assert (await svc.alias(AliasRequest())).aliases == {"front": "WEB"}
    assert (await svc.unpin(UnpinRequest(project="ops"))).pins == []
    assert (await svc.alias(AliasRequest(name="front", remove=True))).aliases == {}
    assert fake.calls == []
    assert load_config().projects == ProjectPrefs()


async def test_alias_issue_key_shaped_name_exit_2():
    _fake, _ctx, svc = world()
    with pytest.raises(JbenchError) as e:
        await svc.alias(AliasRequest(name="demo-1", project="OPS"))
    assert e.value.code == ExitCode.USAGE and "issue key" in e.value.message
    assert load_config().projects.aliases == {}


@pytest.mark.parametrize("name", ["ops", "web"])
async def test_alias_cannot_shadow_existing_project_key(name):
    _fake, _ctx, svc = world()
    with pytest.raises(JbenchError) as e:
        await svc.alias(AliasRequest(name=name, project=("WEB" if name == "ops" else "OPS")))
    assert e.value.code == ExitCode.USAGE
    assert e.value.message == f'"{name}" is a project key; aliases cannot shadow project keys'
    assert load_config().projects.aliases == {}


async def test_alias_permission_on_project_key_name_is_refused_exit_2():
    fake, _ctx, svc = world()
    real = fake.get_project

    async def get(key):
        if key == "OPS":
            raise JbenchError(ExitCode.PERMISSION, "permission", "no")
        return await real(key)
    fake.get_project = get
    with pytest.raises(JbenchError) as e:
        await svc.alias(AliasRequest(name="ops", project="WEB"))
    assert (e.value.code, e.value.category) == (ExitCode.USAGE, "usage")
    assert e.value.message == '"ops" is a project key; aliases cannot shadow project keys'
    assert load_config().projects.aliases == {}


async def test_alias_set_resolves_name_and_alias_target():
    _fake, _ctx, svc = world(aliases={"back": "OPS"})
    r = await svc.alias(AliasRequest(name="front", project="Web Site"))
    assert r.aliases == {"back": "OPS", "front": "WEB"}
    assert load_config().projects.aliases == {"back": "OPS", "front": "WEB"}

    r = await svc.alias(AliasRequest(name="front", project="back"))
    assert r.aliases["front"] == "OPS"
    assert load_config().projects.aliases["front"] == "OPS"


async def test_alias_overwrite_is_noted():
    _fake, _ctx, svc = world(aliases={"front": "OPS"})
    r = await svc.alias(AliasRequest(name="front", project="WEB"))
    assert r.notes == ["front now points to WEB (was OPS)"]
    assert load_config().projects.aliases == {"front": "WEB"}


async def test_alias_set_notes_shadowed_target_as_warning():
    _fake, _ctx, svc = world(aliases={"ops": "WEB"})
    r = await svc.alias(AliasRequest(name="front", project="OPS"))
    assert r.aliases["front"] == "OPS"
    assert r.warnings == [SHADOW]


async def test_pin_inaccessible_project_exit_6():
    fake, _ctx, svc = world()
    fake.fail_next("get_project", JbenchError(ExitCode.PERMISSION, "permission", "no"))
    with pytest.raises(JbenchError) as e:
        await svc.pin(PinRequest(project="OPS"))
    assert e.value.code == ExitCode.NOT_FOUND
    assert load_config().projects.pins == []


async def test_alias_inaccessible_target_exit_6():
    fake, _ctx, svc = world()
    real = fake.get_project

    async def get(key):
        if key == "FRONT":
            raise JbenchError(ExitCode.NOT_FOUND, "not_found", "no")
        if key == "WEB":
            raise JbenchError(ExitCode.PERMISSION, "permission", "no")
        return await real(key)
    fake.get_project = get
    with pytest.raises(JbenchError) as e:
        await svc.alias(AliasRequest(name="front", project="WEB"))
    assert e.value.code == ExitCode.NOT_FOUND
    assert load_config().projects.aliases == {}


async def test_alias_unknown_target_exit_6_nothing_saved():
    _fake, _ctx, svc = world()
    with pytest.raises(JbenchError) as e:
        await svc.alias(AliasRequest(name="front", project="NOPE"))
    assert e.value.code == ExitCode.NOT_FOUND
    assert load_config().projects.aliases == {}


async def test_alias_remove_is_local_first_case_insensitive():
    fake, _ctx, svc = world(aliases={"front": "WEB"})
    no_calls(fake)
    r = await svc.alias(AliasRequest(name="FRONT", remove=True))
    assert r.aliases == {} and r.confirmation == "Removed alias front"
    assert fake.calls == []
    assert load_config().projects.aliases == {}


async def test_alias_remove_unknown_notes_and_saves_nothing():
    fake, _ctx, svc = world(aliases={"front": "WEB"})
    no_calls(fake)
    before = config_path().read_bytes()
    r = await svc.alias(AliasRequest(name="x", remove=True))
    assert r.aliases == {"front": "WEB"}
    assert r.confirmation is None
    assert r.notes == ['no alias "x"']
    assert fake.calls == []
    assert config_path().read_bytes() == before


@pytest.mark.parametrize("kw", [
    {"name": "front"},
    {"project": "WEB"},
    {"name": "front", "project": "WEB", "remove": True},
    {"remove": True},
])
def test_alias_bad_combinations_are_usage(kw):
    with pytest.raises(JbenchError) as e:
        AliasRequest(**kw)
    assert e.value.code == ExitCode.USAGE


async def test_config_changed_on_disk_is_exit_2():
    _fake, _ctx, svc = world()
    config_path().unlink()
    with pytest.raises(JbenchError) as e:
        await svc.pin(PinRequest(project="OPS"))
    assert e.value.code == ExitCode.USAGE and e.value.category == "config_changed"
    assert e.value.message == ("the configuration changed on disk; nothing saved — "
                               "run the command again")


# -- decisions use the preferences on disk now, not the context's cached copy (final review F2) --
def out_of_band(ctx, **changes):
    """Another process edits the preferences after this context loaded them."""
    def change(current):
        return current.model_copy(update={"projects": current.projects.model_copy(update=changes)})
    assert update_config(ctx.require_config(), change) is not None


async def test_alias_remove_sees_an_alias_added_since_the_context_loaded():
    fake, ctx, svc = world()
    out_of_band(ctx, aliases={"front": "WEB"})
    assert ctx.require_config().projects.aliases == {}  # the stale copy
    no_calls(fake)
    r = await svc.alias(AliasRequest(name="front", remove=True))
    assert r.aliases == {} and r.notes == []
    assert load_config().projects.aliases == {}
    assert ctx.require_config().projects.aliases == {}


async def test_alias_remove_reports_the_aliases_actually_left():
    fake, ctx, svc = world(aliases={"front": "WEB"})
    out_of_band(ctx, aliases={"front": "WEB", "ops2": "OPS"})
    no_calls(fake)
    r = await svc.alias(AliasRequest(name="front", remove=True))
    assert r.aliases == {"ops2": "OPS"} and load_config().projects.aliases == {"ops2": "OPS"}


async def test_alias_remove_of_an_alias_deleted_since_is_not_present():
    fake, ctx, svc = world(aliases={"front": "WEB"})
    out_of_band(ctx, aliases={})
    no_calls(fake)
    r = await svc.alias(AliasRequest(name="front", remove=True))
    assert r.aliases == {} and r.notes == ['no alias "front"']


async def test_unpin_removes_a_pin_stored_since_the_context_loaded_without_jira():
    fake, ctx, svc = world()
    out_of_band(ctx, pins=["OPS"])
    no_calls(fake)
    r = await svc.unpin(UnpinRequest(project="ops"))
    assert r.pins == [] and r.notes == [] and fake.calls == []
    assert load_config().projects.pins == []
    assert ctx.require_config().projects.pins == []


async def test_unpin_by_name_removes_a_pin_stored_since_the_context_loaded():
    fake, ctx, svc = world()
    out_of_band(ctx, pins=["OPS", "WEB"])
    r = await svc.unpin(UnpinRequest(project="Operations"))
    assert r.pins == ["WEB"] and load_config().projects.pins == ["WEB"]
    assert [c[0] for c in fake.calls]


async def test_unpin_of_a_pin_removed_since_is_not_pinned():
    _fake, ctx, svc = world(pins=["OPS"])
    out_of_band(ctx, pins=[])
    r = await svc.unpin(UnpinRequest(project="OPS"))
    assert r.pins == [] and r.notes == ["OPS is not pinned"]


async def test_unpin_decides_again_under_the_lock(monkeypatch):
    """The pin vanishes between the first read and the locked update: still a clean no-op."""
    _fake, ctx, svc = world(pins=["OPS"])
    real = svc._on_disk

    async def read_then_lose_the_pin():
        cfg = await real()
        out_of_band(ctx, pins=[])
        return cfg
    monkeypatch.setattr(svc, "_on_disk", read_then_lose_the_pin)
    r = await svc.unpin(UnpinRequest(project="OPS"))
    assert r.pins == [] and r.notes == ["OPS is not pinned"]
    assert load_config().projects.pins == []


async def test_unpin_reports_current_pins_when_nothing_matches():
    _fake, ctx, svc = world()
    out_of_band(ctx, pins=["OPS"])
    r = await svc.unpin(UnpinRequest(project="WEB"))
    assert r.pins == ["OPS"] and r.notes == ["WEB is not pinned"]


# -- every "is not pinned" is decided under the lock (residual round F2) ------------------
async def test_unpin_removes_a_pin_written_during_jira_resolution(monkeypatch):
    fake, ctx, svc = world()
    real = fake.get_project

    async def get_project(key):
        out = await real(key)
        out_of_band(ctx, pins=["WEB"])  # another process pins WEB while Jira is being asked
        return out
    monkeypatch.setattr(fake, "get_project", get_project)
    r = await svc.unpin(UnpinRequest(project="WEB"))
    assert r.pins == [] and r.notes == []
    assert load_config().projects.pins == [] and ctx.require_config().projects.pins == []


async def test_unpin_with_a_missing_config_is_config_changed():
    _fake, _ctx, svc = world()
    config_path().unlink()
    with pytest.raises(JbenchError) as e:
        await svc.unpin(UnpinRequest(project="WEB"))
    assert e.value.code == ExitCode.USAGE and e.value.category == "config_changed"


async def test_unpin_of_an_unknown_project_with_nothing_pinned_is_a_note():
    _fake, _ctx, svc = world()
    before = config_path().read_bytes()
    r = await svc.unpin(UnpinRequest(project="NOPE"))
    assert r.pins == [] and r.notes == ["NOPE is not pinned"]
    assert config_path().read_bytes() == before
