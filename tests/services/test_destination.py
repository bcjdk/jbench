import pytest

from jbench.config import CaptureSettings, load_config, save_config
from jbench.context import AppContext
from jbench.errors import ExitCode, JbenchError
from jbench.jira.fake import FakeJira
from jbench.models import Issue, IssueTypeMeta, Project
from jbench.services.destination import normalise_project, resolve
from tests.helpers import DEMO, ScriptedUi, mk
from tests.test_config import make

OPS = Project(id="11", key="OPS", name="Operations")
WEB = Project(id="12", key="WEB", name="Web Site")
TASK = IssueTypeMeta(id="10001", name="Task", subtask=False, hierarchy_level=0)
BUG = IssueTypeMeta(id="10002", name="Bug", subtask=False, hierarchy_level=0)
SUB = IssueTypeMeta(id="10003", name="Sub-task", subtask=True, hierarchy_level=-1)
EPIC = IssueTypeMeta(id="10004", name="Epic", subtask=False, hierarchy_level=1)
STD = [TASK, SUB, EPIC]


def hier(n, level, project=DEMO) -> Issue:
    return mk(n, project=project).model_copy(update={"hierarchy_level": level})


def world(types=None, issues=(), projects=(DEMO, OPS, WEB), **cfg):
    types = types if types is not None else {p.key: list(STD) for p in projects}
    fake = FakeJira(list(issues), list(projects), issue_types=types)
    conf = make(capture=CaptureSettings(**cfg.pop("capture", {})), **cfg)
    ctx = AppContext.for_tests(fake, conf)
    ctx.working_context = None
    return fake, conf, ctx


async def go(fake, conf, ctx, ui=None, project=None, parent=None, type_name=None, relevant=(),
             recent=(), pinned=()):
    return await resolve(adapter=fake, cfg=conf, ctx=ctx, ui=ui or ScriptedUi(), project=project,
                         parent=parent, type_name=type_name, relevant=list(relevant),
                         recent=recent, pinned=pinned)


async def test_precedence_explicit_over_context_over_inbox():
    fake, conf, ctx = world(capture={"inbox": "WEB"})
    ctx.working_context = "OPS"
    assert (await go(fake, conf, ctx, project="DEMO")).project.key == "DEMO"
    assert (await go(fake, conf, ctx)).project.key == "OPS"
    ctx.working_context = None
    ui = ScriptedUi()
    assert (await go(fake, conf, ctx, ui)).project.key == "WEB"
    assert ui.prompts == []


async def test_invalid_context_does_not_fall_through_to_inbox():
    fake, conf, ctx = world(projects=(OPS, WEB), capture={"inbox": "WEB"})
    ctx.working_context = "DEMO"
    ui = ScriptedUi()
    with pytest.raises(JbenchError) as e:
        await go(fake, conf, ctx, ui)
    assert "DEMO" in e.value.message and ui.prompts == []


async def test_stale_inbox_is_an_error_not_picker():
    fake, conf, ctx = world(projects=(OPS,), capture={"inbox": "WEB"})
    ui = ScriptedUi()
    with pytest.raises(JbenchError) as e:
        await go(fake, conf, ctx, ui)
    assert e.value.message.startswith("inbox WEB is not available") and ui.prompts == []


async def test_permission_error_names_candidate():
    fake, conf, ctx = world()
    fake.fail_next("get_project", JbenchError(ExitCode.PERMISSION, "permission", "no"))
    with pytest.raises(JbenchError) as e:
        await go(fake, conf, ctx, project="OPS")
    assert e.value.code == ExitCode.PERMISSION
    assert e.value.message == "project OPS: you cannot create issues there"


async def test_parent_project_conflict_names_both():
    fake, conf, ctx = world(issues=[hier(123, 0)])
    with pytest.raises(JbenchError) as e:
        await go(fake, conf, ctx, project="OPS", parent="DEMO-123")
    assert e.value.category == "conflict_destination"
    assert e.value.message == "parent DEMO-123 is in DEMO, but -p OPS was given"


async def test_hierarchy_levels():
    fake, conf, ctx = world(issues=[hier(1, 0), hier(2, 1), hier(3, -1), hier(4, None)])
    d = await go(fake, conf, ctx, parent="DEMO-1")
    assert (d.parent_kind, d.issuetype.id, d.label()) == (
        "subtask", "10003", "NEW · Sub-task of DEMO-1")
    d = await go(fake, conf, ctx, parent="demo-2")
    assert (d.parent_kind, d.issuetype.id, d.label()) == (
        "epic_child", "10001", "NEW · Task under epic DEMO-2")
    with pytest.raises(JbenchError) as e:
        await go(fake, conf, ctx, parent="DEMO-3")
    assert e.value.category == "parent_invalid"
    assert e.value.message == "DEMO-3 is a sub-task; sub-tasks cannot have children"
    with pytest.raises(JbenchError) as e:
        await go(fake, conf, ctx, parent="DEMO-4")
    assert e.value.code == ExitCode.REJECTED
    with pytest.raises(JbenchError) as e:
        await go(fake, conf, ctx, parent="DEMO")
    assert e.value.code == ExitCode.USAGE


async def test_plain_label():
    fake, conf, ctx = world()
    d = await go(fake, conf, ctx, project="OPS")
    assert d.label() == "NEW · Task in OPS Operations" and d.parent_kind == "none"


async def test_type_ambiguous_asks_once_and_remembers_id():
    types = {"DEMO": [BUG, IssueTypeMeta(id="10009", name="Story", subtask=False,
                                         hierarchy_level=0)]}
    fake, conf, ctx = world(types=types)
    save_config(conf)
    ui = ScriptedUi(choices=[1])
    d = await go(fake, conf, ctx, ui, project="DEMO")
    assert d.issuetype.id == "10009"
    assert load_config().capture.issue_types == {"DEMO": "10009"}
    ui2 = ScriptedUi()
    # same ctx, no reload: the running session's config must carry the remembered id
    assert (await go(fake, ctx.require_config(), ctx, ui2, project="DEMO")).issuetype.id == "10009"
    assert ui2.prompts == []
    # remembered id removed -> asks again
    fake.issue_type_meta["DEMO"] = [BUG, TASK.model_copy(update={"id": "10010", "name": "Chore"})]
    await ctx.reset()
    ctx.working_context = None
    ui3 = ScriptedUi(choices=[0])
    assert (await go(fake, load_config(), ctx, ui3, project="DEMO")).issuetype.id == "10002"
    assert len(ui3.prompts) == 1


async def test_type_name_case_insensitive_and_unknown():
    fake, conf, ctx = world(types={"DEMO": [BUG, TASK]})
    assert (await go(fake, conf, ctx, project="DEMO", type_name="BUG")).issuetype.id == "10002"
    with pytest.raises(JbenchError) as e:
        await go(fake, conf, ctx, project="DEMO", type_name="Epic")
    assert e.value.code == ExitCode.REJECTED and "Epic" in e.value.message


async def test_no_eligible_type():
    fake, conf, ctx = world(types={"DEMO": [EPIC]})
    with pytest.raises(JbenchError) as e:
        await go(fake, conf, ctx, project="DEMO")
    assert e.value.category == "no_issue_type" and e.value.code == ExitCode.REJECTED


async def test_save_failure_is_ignored(monkeypatch):
    fake, conf, ctx = world(types={"DEMO": [BUG, TASK.model_copy(update={"name": "Story"})]})
    save_config(conf)

    def boom(*a):
        raise OSError("disk")
    monkeypatch.setattr("jbench.services.destination.update_config", boom)
    d = await go(fake, conf, ctx, ScriptedUi(choices=[0]), project="DEMO")
    assert d.issuetype.id == "10002"


async def test_picker_order_and_dedup():
    fake, conf, ctx = world()
    ui = ScriptedUi(choices=[1])
    d = await go(fake, conf, ctx, ui, relevant=[DEMO, OPS], recent=["OPS", "WEB", "ZZZ"])
    assert d.project.key == "WEB"
    p = ui.prompts[0]
    assert p.startswith("Create in which project?")
    assert p.index("OPS") < p.index("WEB") < p.index("ZZZ") < p.index("DEMO")
    assert p.index("DEMO") < p.index("Search all projects")
    assert p.count("OPS") == 1 and "ZZZ" in p  # unknown recents are listed; picking validates


async def test_picker_pinned_then_recent_then_relevant():
    fake, conf, ctx = world()
    ui = ScriptedUi(choices=[0])
    d = await go(fake, conf, ctx, ui, pinned=["WEB"], recent=["OPS"],
                 relevant=[DEMO, OPS])
    assert d.project.key == "WEB"
    p = ui.prompts[0]
    assert p == ("Create in which project? WEB OPS  Operations DEMO  Demo "
                 "Search all projects…")
    assert p.count("OPS") == 1


async def test_picker_without_pins_recent_then_relevant():
    fake, conf, ctx = world()
    ui = ScriptedUi(choices=[1])
    d = await go(fake, conf, ctx, ui, relevant=[DEMO, OPS], recent=["WEB"])
    assert d.project.key == "DEMO"
    assert ui.prompts[0] == ("Create in which project? WEB DEMO  Demo OPS  Operations "
                             "Search all projects…")


async def test_picker_search_all_projects():
    fake, conf, ctx = world()
    fake.page_size = 1
    ui = ScriptedUi(choices=[1, 0], texts=["wbs"])  # [DEMO, Search] -> Search -> first match
    d = await go(fake, conf, ctx, ui, relevant=[DEMO])
    assert d.project.key == "WEB"
    assert ui.prompts[1] == "Project search"


async def test_picker_search_no_match():
    fake, conf, ctx = world()
    ui = ScriptedUi(choices=[0], texts=["qqq"])
    with pytest.raises(JbenchError) as e:
        await go(fake, conf, ctx, ui)
    assert e.value.code == ExitCode.NOT_FOUND


async def test_picker_non_interactive_needs_input():
    fake, conf, ctx = world()
    with pytest.raises(JbenchError) as e:
        await go(fake, conf, ctx, ScriptedUi(interactive=False))
    assert e.value.code == ExitCode.NEEDS_INPUT
    assert e.value.message == ("no destination: use -p KEY, set a context "
                               "(jbench context KEY) or configure capture.inbox")


async def test_project_argument_normalised_and_validated():
    assert normalise_project(" demo ") == "DEMO"
    fake, conf, ctx = world()
    assert (await go(fake, conf, ctx, project="demo ")).project.key == "DEMO"
    with pytest.raises(JbenchError) as e:
        await go(fake, conf, ctx, project="DEMO-1")
    assert e.value.code == ExitCode.USAGE and "'DEMO-1'" in e.value.message


async def test_invalid_env_context_is_an_error_not_inbox():
    fake, conf, ctx = world(capture={"inbox": "WEB"})
    ctx.context_error = "JBENCH_CONTEXT='DEMO-1' is not a project key"
    ui = ScriptedUi()
    with pytest.raises(JbenchError) as e:
        await go(fake, conf, ctx, ui)
    assert e.value.code == ExitCode.USAGE and "JBENCH_CONTEXT" in e.value.message
    assert ui.prompts == []
    assert (await go(fake, conf, ctx, project="OPS")).project.key == "OPS"  # explicit wins


def test_env_context_normalised():
    c = AppContext(env={"JBENCH_CONTEXT": " demo "})
    assert (c.working_context, c.context_error) == ("DEMO", None)
    c = AppContext(env={"JBENCH_CONTEXT": "demo-1"})
    assert c.working_context is None and "'demo-1' is not a project key" in c.context_error
    c = AppContext(env={"JBENCH_CONTEXT": "  "})
    assert (c.working_context, c.context_error) == (None, None)


def test_capture_inbox_validated():
    with pytest.raises(ValueError):
        CaptureSettings(inbox="web-1")


async def test_metadata_cached_and_cleared_on_reset():
    fake, conf, ctx = world()
    await go(fake, conf, ctx, project="DEMO")
    await go(fake, conf, ctx, project="DEMO")
    assert [c for c in fake.calls if c[0] == "issue_types"] == [("issue_types", "DEMO")]
    await ctx.reset()
    ctx.working_context = None
    await go(fake, conf, ctx, project="DEMO")
    assert len([c for c in fake.calls if c[0] == "issue_types"]) == 2


async def test_type_name_missing_refetches_once():
    fake, conf, ctx = world(types={"DEMO": [TASK]})
    await go(fake, conf, ctx, project="DEMO")
    fake.issue_type_meta["DEMO"] = [TASK, BUG]  # a type was added since
    d = await go(fake, conf, ctx, project="DEMO", type_name="bug")
    assert d.issuetype.id == "10002"
    n = len([c for c in fake.calls if c[0] == "issue_types"])
    with pytest.raises(JbenchError):
        await go(fake, conf, ctx, project="DEMO", type_name="nope")
    assert len([c for c in fake.calls if c[0] == "issue_types"]) == n + 1  # once, not looping


async def test_create_fields_cached_and_refreshable():
    from jbench.services.destination import create_fields
    fake, _, ctx = world()
    await create_fields(fake, ctx, "DEMO", "10001")
    await create_fields(fake, ctx, "DEMO", "10001")
    await create_fields(fake, ctx, "DEMO", "10001", refresh=True)
    assert len([c for c in fake.calls if c[0] == "create_fields"]) == 2
    await ctx.reset()
    await create_fields(fake, ctx, "DEMO", "10001")
    assert len([c for c in fake.calls if c[0] == "create_fields"]) == 3
