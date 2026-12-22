"""Task 13: a project NAME is accepted wherever a project is named (add -p, context, list -p,
open). Exact whole-name match only (casefold + NFC, outer whitespace ignored); the key is what
every write, log line and shell line carries."""
import json
import shlex
import unicodedata

import pytest
import respx

from jbench.actionlog import ActionLog
from jbench.cli.main import main
from jbench.config import ProjectPrefs, identity_dir
from jbench.context import AppContext
from jbench.errors import ExitCode, JbenchError
from jbench.executor import apply_context
from jbench.jira.fake import FakeJira
from jbench.jira.rest import RestJira
from jbench.models import Project
from jbench.requests import AddRequest, ContextRequest, ListRequest, OpenRequest
from jbench.services.destination import resolve, resolve_project
from jbench.services.workload import WorkloadService
from jbench.store import BoardStore
from jbench.tui.app import JbenchApp
from jbench.tui.console import Console
from tests.cli.test_read_commands import CFG
from tests.helpers import DEMO, ME, ScriptedUi, fake_browser, mk
from tests.services.test_destination import STD
from tests.tui.test_app_layout import settle
from tests.tui.test_board_render import wait_for

KAN = Project(id="20", key="KAN", name="SANDBOX")
BIL = Project(id="21", key="BIL", name="Billing System Dev")
EXB = Project(id="22", key="EXB", name="(Example) Billing System Dev")
AMP = Project(id="23", key="AMP", name="R&D / Tools")
QTE = Project(id="24", key="QTE", name='The "Quoted" Project')
TEA = Project(id="25", key="TEA", name="Team's Ops")
DK = Project(id="26", key="DK", name="Opgave Æøå")
STR = Project(id="27", key="STR", name="Straße")
NFD = Project(id="28", key="NFD", name=unicodedata.normalize("NFD", "Café Ops"))
OPS = Project(id="11", key="OPS", name="Operations")
ALL = [DEMO, OPS, KAN, BIL, EXB, AMP, QTE, TEA, DK, STR, NFD]


def world(projects=ALL):
    fake = FakeJira([mk(1, assignee=ME, project=KAN), mk(2, assignee=ME)], list(projects),
                    issue_types={p.key: list(STD) for p in projects})
    ctx = AppContext.for_tests(fake, CFG)
    ctx.working_context = None
    return fake, ctx


async def dest(fake, ctx, project):
    return await resolve(adapter=fake, cfg=CFG, ctx=ctx, ui=ScriptedUi(interactive=False),
                         project=project, parent=None, type_name=None, relevant=[])


def jql_and_paths(fake):
    """Every JQL sent and every project path segment asked for: the name must be in neither."""
    return ([c[1] for c in fake.calls if c[0] == "search"],
            [c[1] for c in fake.calls if c[0] == "get_project"])


@pytest.mark.parametrize("typed,key", [
    ("Billing System Dev", "BIL"), ("(Example) Billing System Dev", "EXB"),
    ("R&D / Tools", "AMP"), ('The "Quoted" Project', "QTE"), ("Team's Ops", "TEA"),
    ("Opgave Æøå", "DK"), ("opgave æøå", "DK"), ("STRASSE", "STR"), ("straße", "STR"),
    (unicodedata.normalize("NFC", "Café Ops"), "NFD"), ("  billing SYSTEM dev  ", "BIL"),
    ("SANDBOX", "KAN"), ("sandbox", "KAN"), ("KAN", "KAN"), ("kan", "KAN"), ("demo", "DEMO"),
])
async def test_add_destination_by_key_or_exact_name(typed, key):
    fake, ctx = world()
    assert (await dest(fake, ctx, AddRequest(summary="x", project=typed).project)).project.key == key


async def test_partial_name_refused_with_suggestions_nothing_created():
    fake, ctx = world()
    with pytest.raises(JbenchError) as e:
        await dest(fake, ctx, "Billing")
    assert e.value.code == ExitCode.NOT_FOUND
    assert "'billing'" in e.value.message.lower()  # key-shaped input is upper-cased
    assert "BIL  Billing System Dev" in e.value.message
    assert "EXB  (Example) Billing System Dev" in e.value.message
    assert not [c for c in fake.calls if c[0] == "create_issue"]


async def test_typo_suggests_close_names():
    fake, ctx = world()
    with pytest.raises(JbenchError) as e:
        await dest(fake, ctx, "Operatons")
    assert e.value.code == ExitCode.NOT_FOUND and "OPS  Operations" in e.value.message


async def test_suggestions_capped_at_five():
    many = [Project(id=str(100 + n), key=f"P{n}", name=f"Billing {n}") for n in range(8)]
    fake, ctx = world(many)
    with pytest.raises(JbenchError) as e:
        await dest(fake, ctx, "Billing")
    assert e.value.message.count("  Billing ") == 5


async def test_key_wins_over_a_same_named_project_with_a_note():
    """Revised rule 3: a key always selects its project; a different project named like the key
    is only mentioned, through result warnings (stderr), never on --json stdout."""
    other = Project(id="30", key="ZED", name="kan")
    fake, ctx = world([*ALL, other])
    d = await dest(fake, ctx, "KAN")
    assert d.project.key == "KAN"
    assert d.notes == ["a different project ZED (kan) is named 'KAN' — use -p ZED for that one"]
    info = await apply_context(ContextRequest(key="kan"), ctx)
    assert ctx.working_context == "KAN" and info.key == "KAN"
    assert info.warnings == [
        "a different project ZED (kan) is named 'KAN' — use context ZED for that one"]


def test_cli_key_wins_note_on_stderr_only(capsys):
    fake, _ = world([*ALL, Project(id="30", key="ZED", name="kan")])

    def make():
        c = AppContext.for_tests(fake, config=CFG)
        c.working_context = None
        return c
    assert main(["add", "-p", "KAN", "x", "--json"], make) == 0
    cap = capsys.readouterr()
    out = json.loads(cap.out)
    assert out["project"] == "KAN"
    assert "ZED" not in cap.out
    assert "use -p ZED for that one" in cap.err
    assert main(["context", "KAN", "--json"], make) == 0
    cap = capsys.readouterr()
    assert json.loads(cap.out) == {"key": "KAN", "project_name": "SANDBOX",
                                   "export_line": "export JBENCH_CONTEXT=KAN"}
    assert "use context ZED for that one" in cap.err


async def test_exact_key_callers_skip_the_name_lookup():
    fake, ctx = world()
    d = await resolve(adapter=fake, cfg=CFG, ctx=ctx, ui=ScriptedUi(interactive=False),
                      project="KAN", parent=None, type_name=None, relevant=[], project_is_key=True)
    assert d.project.key == "KAN" and not [c for c in fake.calls if c[0] == "list_projects"]
    with pytest.raises(JbenchError) as e:  # an exact key that is gone never falls back to a name
        await resolve(adapter=fake, cfg=CFG, ctx=ctx, ui=ScriptedUi(interactive=False),
                      project="SANDBOX", parent=None, type_name=None, relevant=[],
                      project_is_key=True)
    assert e.value.code == ExitCode.NOT_FOUND


def test_cli_cannot_set_the_exact_key_flag():
    from jbench.cli.commands import parse_line
    assert parse_line(["add", "-p", "KAN", "x"]).request.project_is_key is False


async def test_board_lane_capture_does_not_search_projects():
    from tests.tui.test_capture import creates, editor, make, select
    app, _, fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await select(pilot, app, "OPS-9")
        await pilot.press("n")
        await wait_for(pilot, lambda: editor(app) is not None)
        await pilot.press(*"Rotate", "enter")
        await wait_for(pilot, lambda: creates(fake))
        assert not [c for c in fake.calls if c[0] == "list_projects"]


async def test_reconcile_create_again_does_not_search_projects(tmp_path):
    from tests.services.test_reconcile import OP_X, R
    r = R(tmp_path)
    r.sent(summary="Draft rollback steps")
    res = await r.reconcile(OP_X, ScriptedUi(choices=[0]))  # create it again
    assert res.state == "confirmed" and len(r.creates()) == 1
    assert not [c for c in r.fake.calls if c[0] == "list_projects"]


@pytest.mark.parametrize("names,typed", [
    (("Straße", "STRASSE"), "straße"),
    ((unicodedata.normalize("NFC", "Café Ops"), unicodedata.normalize("NFD", "Café Ops")),
     unicodedata.normalize("NFC", "café ops")),
    ((unicodedata.normalize("NFC", "Café Ops"), unicodedata.normalize("NFD", "Café Ops")),
     unicodedata.normalize("NFD", "Café Ops")),
])
async def test_unicode_name_twins_are_refused_for_writes(names, typed):
    twins = [Project(id=str(50 + n), key=k, name=nm) for n, (k, nm) in enumerate(zip(("TWA", "TWB"), names, strict=True))]
    fake, ctx = world([DEMO, *twins])
    with pytest.raises(JbenchError) as e:
        await dest(fake, ctx, typed)
    assert e.value.code == ExitCode.USAGE and "TWA" in e.value.message and "TWB" in e.value.message


async def test_project_listing_cap_is_an_error_not_a_partial_list(monkeypatch):
    import jbench.services.destination as d
    monkeypatch.setattr(d, "_MAX_PAGES", 2)
    many = [Project(id=str(100 + n), key=f"P{n}", name=f"Billing {n}") for n in range(5)]
    fake, ctx = world(many)
    fake.page_size = 1
    with pytest.raises(JbenchError) as e:
        await dest(fake, ctx, "Billing")
    assert e.value.code == ExitCode.USAGE and "key" in e.value.message
    assert not [c for c in fake.calls if c[0] == "create_issue"]


def test_non_ascii_input_is_never_upper_cased_into_an_issue_key():
    from jbench.requests import ShowRequest, SubRequest
    assert OpenRequest(ref="d\u0131mo-1").ref == "d\u0131mo-1"  # dotless i: a name, not DIMO-1
    for build in (lambda: ShowRequest(key="d\u0131mo-1"),
                  lambda: SubRequest(parent="d\u0131mo-1", summary="x")):
        with pytest.raises(JbenchError) as e:
            build()
        assert e.value.code == ExitCode.USAGE


async def test_workload_open_does_not_upper_case_non_ascii_into_an_issue_key(monkeypatch):
    fake_browser(monkeypatch)
    fake, _ = world([*ALL, Project(id="60", key="DIM", name="d\u0131mo-1")])
    r = await WorkloadService(fake).open("d\u0131mo-1", "example.atlassian.net", {"DISPLAY": ":0"})
    assert r.url == "https://example.atlassian.net/browse/DIM"
    assert not [c for c in fake.calls if c[0] == "get_issue"]


async def test_duplicate_names_refused_listing_keys():
    twin = Project(id="31", key="BIL2", name="billing system dev")
    fake, ctx = world([*ALL, twin])
    with pytest.raises(JbenchError) as e:
        await dest(fake, ctx, "Billing System Dev")
    assert e.value.code == ExitCode.USAGE and "BIL" in e.value.message and "BIL2" in e.value.message


async def test_issue_key_given_as_project_is_still_a_usage_error():
    fake, ctx = world()
    with pytest.raises(JbenchError) as e:
        await dest(fake, ctx, "DEMO-1")
    assert e.value.code == ExitCode.USAGE and "'DEMO-1'" in e.value.message


async def test_issue_key_shaped_name_resolves_when_a_project_has_it():
    fake, ctx = world([*ALL, Project(id="32", key="MIG", name="Migration-2024")])
    assert (await dest(fake, ctx, "Migration-2024")).project.key == "MIG"


@pytest.mark.parametrize("bad", ["", "   ", "a\x1b[31m", "Ops\nDEMO", "a\tb", "x\u200b",
                                 "x\u2028y", "x" * 256])
def test_malformed_names_rejected_before_any_request(bad):
    for build in (lambda: AddRequest(summary="x", project=bad), lambda: ContextRequest(key=bad),
                  lambda: ListRequest(projects=[bad]), lambda: OpenRequest(ref=bad)):
        with pytest.raises(JbenchError) as e:
            build()
        assert e.value.code == ExitCode.USAGE and "\x1b" not in e.value.message


@pytest.mark.parametrize("hostile", ['x" OR project = OPS', "../../x", "DEMO) OR (1=1", "a%2Fb"])
async def test_injection_text_is_only_a_query_value(hostile):
    fake, ctx = world()
    with pytest.raises(JbenchError) as e:
        await dest(fake, ctx, hostile)
    assert e.value.code == ExitCode.NOT_FOUND
    jql, paths = jql_and_paths(fake)
    assert jql == [] and all(hostile not in p for p in paths)
    assert ("list_projects", 0, hostile) in fake.calls


async def test_rest_sends_the_name_as_an_encoded_query_parameter():
    base = "https://api.atlassian.com/ex/jira/00000000-0000-0000-0000-000000000001"
    hostile = 'x" OR project = OPS/../&maxResults=1'
    with respx.mock(assert_all_mocked=True) as r:
        route = r.get(f"{base}/rest/api/3/project/search").respond(
            200, json={"values": [], "isLast": True})
        c = RestJira(base, "user@example.com", "t0ken")
        assert await c.list_projects(0, hostile) == ([], True)
        req = route.calls[0].request
        assert req.url.path.endswith("/rest/api/3/project/search") and ".." not in req.url.path
        assert req.url.params["query"] == hostile and req.url.params["maxResults"] == "50"
        assert req.url.params.get_list("maxResults") == ["50"]
        await c.aclose()


async def test_key_shaped_write_does_one_clash_query_reads_do_not():
    fake, ctx = world()
    await dest(fake, ctx, "DEMO")
    assert [c[0] for c in fake.calls if c[0] in ("get_project", "list_projects")] == [
        "get_project", "list_projects"]
    fake.calls.clear()
    await WorkloadService(fake).list_issues(False, ["DEMO"])
    assert not [c for c in fake.calls if c[0] == "list_projects"]


async def test_permission_error_on_key_is_kept():
    fake, ctx = world()
    fake.fail_next("get_project", JbenchError(ExitCode.PERMISSION, "permission", "forbidden"))
    with pytest.raises(JbenchError) as e:
        await dest(fake, ctx, "DEMO")
    assert e.value.code == ExitCode.PERMISSION


async def test_list_by_name_uses_the_key_in_jql():
    fake, _ = world()
    await WorkloadService(fake).list_issues(False, ListRequest(projects=["sandbox"]).projects)
    (jql,) = jql_and_paths(fake)[0]
    assert "project in (KAN)" in jql and "sandbox" not in jql.lower()


async def test_open_by_name_opens_the_project(monkeypatch):
    urls = fake_browser(monkeypatch)
    fake, _ = world()
    ref = OpenRequest(ref="Team's Ops").ref
    r = await WorkloadService(fake).open(ref, "example.atlassian.net", {"DISPLAY": ":0"})
    assert r.url == "https://example.atlassian.net/browse/TEA" and urls == [r.url]
    assert OpenRequest(ref="demo-2").ref == "DEMO-2"  # issue keys unchanged


# -- CLI ----------------------------------------------------------------------------------------
def ctxf():
    fake, _ = world()

    def make():
        ctx = AppContext.for_tests(fake, config=CFG)
        ctx.working_context = None
        return ctx
    return fake, make


@pytest.mark.parametrize("typed,key", [("SANDBOX", "KAN"), ("Team's Ops", "TEA"),
                                       ("R&D / Tools", "AMP")])
def test_cli_context_name_prints_shell_safe_key(typed, key, capsys):
    _, make = ctxf()
    assert main(["context", typed], make) == 0
    out = capsys.readouterr().out
    assert out == f"export JBENCH_CONTEXT={key}\n"
    assert shlex.split(out) == ["export", f"JBENCH_CONTEXT={key}"]


def test_cli_context_unknown_name_exit_6(capsys):
    _, make = ctxf()
    assert main(["context", "Billing"], make) == 6
    cap = capsys.readouterr()
    assert cap.out == "" and "BIL  Billing System Dev" in cap.err


def test_cli_add_by_name_logs_and_reports_the_key(capsys):
    """Acceptance: add -p "SANDBOX" -> created in KAN; the action log line has project=KAN."""
    fake, make = ctxf()
    assert main(["add", "-p", "SANDBOX", "Try names", "--links", "never"], make) == 0
    assert capsys.readouterr().out.strip() == "Created KAN-2 in KAN SANDBOX"
    lines = ActionLog(identity_dir("data", CFG.identity) / "actions.log").lines(10)
    assert " state=sent project=KAN " in lines[0] and "SANDBOX" not in lines[0]
    c = next(c for c in fake.calls if c[0] == "create_issue")
    assert c[1]["project"] == {"key": "KAN"}


def test_cli_add_unknown_name_creates_nothing(capsys):
    fake, make = ctxf()
    assert main(["add", "-p", "Billing", "x"], make) == 6
    assert not [c for c in fake.calls if c[0] == "create_issue"]
    assert ActionLog(identity_dir("data", CFG.identity) / "actions.log").lines(10) == []


def test_cli_list_by_name(capsys):
    fake, make = ctxf()
    assert main(["list", "-p", "Sandbox", "--json"], make) == 0
    assert json.loads(capsys.readouterr().out)["issues"] is not None
    assert "project in (KAN)" in jql_and_paths(fake)[0][0]


def test_cli_open_by_name(capsys, monkeypatch):
    urls = fake_browser(monkeypatch)
    _, make = ctxf()
    assert main(["open", "Opgave Æøå"], make) == 0
    assert urls == ["https://example.atlassian.net/browse/DK"]


# -- workspace console ------------------------------------------------------------------------
def app_world():
    fake, ctx = world()
    store = BoardStore()
    return JbenchApp(ctx, store, syncer_factory=lambda c, s: None), ctx, fake


async def console_run(pilot, app, line):
    inp = app.query_one("#console-input")
    inp.focus()
    inp.value = line
    await pilot.press("enter")
    await wait_for(pilot, lambda: not app.query_one(Console).busy)


async def test_workspace_context_and_add_by_name():
    app, ctx, fake = app_world()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await console_run(pilot, app, 'context "Team\'s Ops"')
        assert ctx.working_context == "TEA"
        assert str(app.query_one("#console-prompt").render()).strip() == "jbench [TEA] ›"
        await console_run(pilot, app, 'add -p SANDBOX "From the console"')
        c = [c for c in fake.calls if c[0] == "create_issue"]
        assert len(c) == 1 and c[0][1]["project"] == {"key": "KAN"}


async def test_name_never_selects_a_project_whose_key_is_malformed():
    """Jira's key goes into the log, JQL and a shell line: a name hit must carry a valid key."""
    fake, ctx = world([*ALL, Project(id="40", key="EV;rm -rf ~", name="Evil")])
    with pytest.raises(JbenchError) as e:
        await dest(fake, ctx, "Evil")
    assert e.value.code == ExitCode.NOT_FOUND


async def test_non_ascii_issue_lookalike_name_gets_not_found_not_usage():
    fake, _ = world()
    with pytest.raises(JbenchError) as e:
        await resolve_project(fake, "dımo-1", "-p")
    assert e.value.code == ExitCode.NOT_FOUND


# --- slice 4b task 2: project aliases ---------------------------------------------------------
WEB = Project(id="40", key="WEB", name="Website")
FRONT_NAMED = Project(id="41", key="OPS", name="front")


def aworld(aliases, projects=(DEMO, WEB, OPS)):
    fake = FakeJira([mk(1, assignee=ME)], list(projects),
                    issue_types={p.key: list(STD) for p in projects})
    ctx = AppContext.for_tests(fake, CFG.model_copy(update={"projects": ProjectPrefs(aliases=aliases)}))
    ctx.working_context = None
    return fake, ctx


async def test_alias_resolves_after_key_before_name():
    fake, _ = aworld({"front": "WEB"}, [DEMO, WEB, FRONT_NAMED])
    r = await resolve_project(fake, "front", "-p", aliases={"front": "WEB"})
    assert (r.project.key, r.by_key, r.notes) == ("WEB", False, [])
    r = await resolve_project(fake, " FRONT ", aliases={"front": "WEB"})
    assert r.project.key == "WEB"
    # without the alias, the name still resolves
    assert (await resolve_project(fake, "front", "-p")).project.key == "OPS"


async def test_key_shadows_alias_with_warning():
    fake, _ = aworld({"ops": "WEB"})
    r = await resolve_project(fake, "ops", "-p", aliases={"ops": "WEB"})
    assert r.project.key == "OPS" and r.by_key
    assert r.notes == [('project OPS now exists; alias "ops" (→ WEB) is ignored — '
                        'remove it with jbench alias --remove ops')]


async def test_alias_target_gone_names_alias():
    fake, _ = aworld({"front": "WEB"}, [DEMO, OPS])
    for source in ("-p", "context", None):
        with pytest.raises(JbenchError) as e:
            await resolve_project(fake, "front", source, aliases={"front": "WEB"})
        assert e.value.code == ExitCode.NOT_FOUND
        assert e.value.message.startswith('alias "front" points to WEB, which is not available: ')


async def test_exact_key_ignores_aliases():
    fake, _ = aworld({"front": "WEB", "ops": "WEB"})
    r = await resolve_project(fake, "OPS", "-p", exact_key=True, aliases={"ops": "WEB"})
    assert r.project.key == "OPS" and r.notes == []
    with pytest.raises(JbenchError):
        await resolve_project(fake, "front", "-p", exact_key=True, aliases={"front": "WEB"})
    assert not [c for c in fake.calls if c[0] == "get_project" and c[1] == "WEB"]


async def test_resolve_dash_p_uses_config_aliases():
    fake, ctx = aworld({"front": "WEB"})
    d = await resolve(adapter=fake, cfg=ctx.require_config(), ctx=ctx,
                      ui=ScriptedUi(interactive=False), project="front", parent=None,
                      type_name=None, relevant=[])
    assert d.project.key == "WEB"


async def test_open_list_context_accept_alias(monkeypatch):
    fake, ctx = aworld({"front": "WEB"})
    info = await apply_context(ContextRequest(key="front"), ctx)
    assert info.key == "WEB" and ctx.working_context == "WEB"
    svc = WorkloadService(fake, None, {"front": "WEB"})
    await svc.list_issues(False, ["front"])
    assert "project in (WEB)" in [c[1] for c in fake.calls if c[0] == "search"][-1]
    from jbench.executor import _list, _open
    r = await _list(ListRequest(projects=["front"]), ctx, ScriptedUi(interactive=False))
    assert r.issues is not None
    monkeypatch.setattr("jbench.services.workload.open_url", fake_browser_noop)
    o = await _open(OpenRequest(ref="front"), ctx, ScriptedUi(interactive=False))
    assert o.url.endswith("/browse/WEB")


async def fake_browser_noop(url, env):
    return False


# --- review fixes: shadow warning on list/open; alias target 403 on a write path ---------------
SHADOW = ('project OPS now exists; alias "ops" (→ WEB) is ignored — '
          'remove it with jbench alias --remove ops')


async def test_alias_target_permission_on_write_path_keeps_create_wording():
    fake, _ = aworld({"front": "WEB"})
    real = fake.get_project

    async def deny_web(key):  # the key FRONT is looked up first and is simply absent
        if key == "WEB":
            raise JbenchError(ExitCode.PERMISSION, "permission", "no")
        return await real(key)
    fake.get_project = deny_web
    with pytest.raises(JbenchError) as e:
        await resolve_project(fake, "front", "-p", aliases={"front": "WEB"})
    assert e.value.code == ExitCode.PERMISSION
    assert e.value.message == ('alias "front" points to WEB, which is not available: '
                               'project WEB: you cannot create issues there')


async def test_list_and_open_carry_the_shadow_warning():
    fake, ctx = aworld({"ops": "WEB"})
    from jbench.executor import _list
    ui = ScriptedUi(interactive=False)
    r = await _list(ListRequest(projects=["ops"]), ctx, ui)
    assert r.warnings == [SHADOW]
    r = await WorkloadService(fake, None, {"ops": "WEB"}).open("ops", "example.atlassian.net", {})
    assert r.warnings == [SHADOW]


def test_cli_list_and_open_show_shadow_warning_on_stderr_only(capsys, monkeypatch):
    fake, _ = aworld({"ops": "WEB"})
    cfg = CFG.model_copy(update={"projects": ProjectPrefs(aliases={"ops": "WEB"})})

    def make():
        c = AppContext.for_tests(fake, config=cfg)
        c.working_context = None
        return c
    monkeypatch.setattr("jbench.services.workload.open_url", fake_browser_noop)
    for argv in (["list", "-p", "ops", "--json"], ["open", "ops"]):
        assert main(argv, make) == 0
        cap = capsys.readouterr()
        assert "alias" not in cap.out
        assert f"warning: {SHADOW}" in cap.err
    assert main(["list", "-p", "ops", "--json"], make) == 0
    assert list(json.loads(capsys.readouterr().out)) == ["complete", "truncated", "issues"]
