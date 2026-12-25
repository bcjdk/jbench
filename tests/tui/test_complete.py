"""Slice 2 / Task 12: console completion."""
from jbench.cli.commands import cli
from jbench.config import ProjectPrefs
from jbench.tui.complete import complete
from tests.cli.test_read_commands import CFG
from tests.helpers import ME, mk
from tests.tui.test_app_layout import log_text, settle
from tests.tui.test_scopes_echo import make

KEYS, PROJECTS = ["DEMO-1", "DEMO-12", "OPS-3"], ["DEMO", "OPS"]


def c(line, cursor=None):
    return complete(line, len(line) if cursor is None else cursor, KEYS, PROJECTS)


def test_complete_commands_flags_projects_keys():
    assert c("li") == ["list"]
    assert {"show", "list", "log", "mode"} <= set(c(""))
    assert c("list --cr") == ["--created"]
    assert {"--json", "--project", "-p"} <= set(c("list -"))
    assert c("list -p D") == ["DEMO"]
    assert c("list --project ") == ["DEMO", "OPS"]
    assert c("show DEMO-1") == ["DEMO-1", "DEMO-12"]
    assert c("open O") == ["OPS", "OPS-3"]
    assert c("log c") == ["clear"]
    assert c("cache ") == ["clear"]
    assert c("help sh") == ["show"]
    assert c("li", 1) == ["list", "log"]  # only text before the cursor counts


def test_complete_excludes_standalone_only():
    assert "init" not in c("") and c("in") == []
    assert "init" in cli.commands  # derived from click, so the exclusion is by scope
    assert c("init --") == []


async def test_tab_completes_unique_and_lists_ambiguous():
    app, _, store = make()
    store.apply_issue(store.token(), mk(1, assignee=ME))
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await app.run_action("focus_console")
        await settle(pilot)
        inp = app.query_one("#console-input")
        inp.value = "proj"
        inp.cursor_position = 4
        await pilot.press("tab")
        assert inp.value == "projects"
        inp.value = "l"
        inp.cursor_position = 1
        await pilot.press("tab")
        assert inp.value == "l"  # list / log: no common prefix beyond "l"
        assert "list" in log_text(app) and "log" in log_text(app)
        inp.value = "show "
        inp.cursor_position = 5
        await pilot.press("tab")
        assert inp.value == f"show {store.issues()[0].key}"


async def test_tab_without_candidates_moves_focus():
    app, _, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await app.run_action("focus_console")
        await settle(pilot)
        inp = app.query_one("#console-input")
        inp.value = "zzz"
        inp.cursor_position = 3
        await pilot.press("tab")
        assert app.focused is not inp and inp.value == "zzz"


async def test_completion_offers_alias_names():
    projects = ["DEMO", "OPS", "WEB", "front"]
    assert complete("add -p f", 8, KEYS, projects) == ["front"]
    assert complete("add -p W", 8, KEYS, projects) == ["WEB"]
    assert complete("open fr", 7, KEYS, projects) == ["front"]
    cfg = CFG.model_copy(update={"projects": ProjectPrefs(aliases={"front": "WEB"})})
    app, _, store = make(cfg=cfg)
    store.apply_issue(store.token(), mk(1, assignee=ME))
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await app.run_action("focus_console")
        await settle(pilot)
        inp = app.query_one("#console-input")
        inp.value = "add -p f"
        inp.cursor_position = 8
        await pilot.press("tab")
        assert inp.value == "add -p front"
        inp.value = "add -p D"
        inp.cursor_position = 8
        await pilot.press("tab")
        assert inp.value == "add -p DEMO"


def test_complete_choice_and_key_arguments():
    assert c("mode b") == ["board"]
    assert c("mode ") == ["board", "console", "split"]
    assert c("show --json ") == ["DEMO-1", "DEMO-12", "OPS-3"]
    assert c("show DEMO-1 ") == []  # first argument already given


def test_complete_rejects_malformed_keys():
    bad = complete("show ", 5, ["BAD KEY\x1b[31m", "OK-1"], ["x y", "OK"])
    assert bad == ["OK-1"]
    assert complete("list -p ", 8, [], ["x y", "OK"]) == ["OK"]
    assert complete("open ", 5, ["a-1"], ["x y", "OK"]) == ["OK"]


async def test_tab_midline_keeps_tail_and_hostile_keys_never_surface():
    app, _, store = make()
    store.apply_issue(store.token(), mk(1, assignee=ME))
    bad = mk(2, assignee=ME).model_copy(update={"key": "BAD KEY\x1b[31m"})
    store.apply_issue(store.token(), bad)
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await app.run_action("focus_console")
        await settle(pilot)
        inp = app.query_one("#console-input")
        inp.value = "proj --json"
        inp.cursor_position = 4
        await pilot.press("tab")
        assert inp.value == "projects --json" and inp.cursor_position == 8
        inp.value = "show "
        inp.cursor_position = 5
        await pilot.press("tab")
        assert "BAD" not in inp.value and "\x1b" not in log_text(app)
