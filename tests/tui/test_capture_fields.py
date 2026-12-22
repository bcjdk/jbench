"""Slice 4b / Task 8: `tab` in the capture card adds optional fields, through the console."""
import pytest
from textual.widgets import Input, OptionList, Select, SelectionList

from jbench.config import ProjectPrefs
from jbench.context import AppContext
from jbench.errors import ExitCode, JbenchError
from jbench.jira.fake import FakeJira
from jbench.models import Project
from jbench.store import BoardStore
from jbench.tui.app import JbenchApp
from jbench.tui.board import Board
from jbench.tui.board_model import reselect
from jbench.tui.capture import HINT, CaptureEditor
from jbench.tui.tui_ui import FieldsScreen, PromptScreen
from tests.cli.test_fields_command import (
    OPS_FIELDS,
    SUB_FIELDS,
    TASK_FIELDS,
    av,
)
from tests.cli.test_read_commands import CFG
from tests.helpers import DEMO, ME
from tests.services.test_destination import OPS, STD, hier
from tests.tui.test_app_layout import log_text as _log_text
from tests.tui.test_app_layout import settle
from tests.tui.test_board_render import wait_for, wait_for_screen

BUSY_NOTE = "console busy — try again when the current command finishes"
LOW = {"PRIORITY": None}


def log_text(app) -> str:
    """Console text with soft wraps joined (the echo of a long line wraps at a space)."""
    return _log_text(app).replace(" \n", " ")


def mine(i):
    return i.model_copy(update={"assignee_account_id": ME})


def make(fields=None, extra=(), cfg=CFG):
    issues = [mine(hier(1, 0)), mine(hier(2, 1)), mine(hier(9, 0, OPS)), *extra]
    store = BoardStore()
    for i in issues:
        store.apply_issue(store.token(), i)
    from tests.services.test_destination import SUB, TASK
    meta = fields or {("DEMO", TASK.id): TASK_FIELDS, ("DEMO", SUB.id): SUB_FIELDS,
                      ("OPS", TASK.id): OPS_FIELDS, ("OPS", SUB.id): SUB_FIELDS}
    # copies: a test that edits the metadata must not leak into the shared module lists
    fake = FakeJira(issues, [DEMO, OPS], issue_types={"DEMO": list(STD), "OPS": list(STD)},
                    fields={k: list(v) for k, v in meta.items()})
    ctx = AppContext.for_tests(fake, config=cfg)
    ctx.working_context = None
    return JbenchApp(ctx, store, syncer_factory=lambda c, s: None), ctx, fake, store


def board(app) -> Board:
    return app.query_one(Board)


def editor(app):
    found = list(app.query(CaptureEditor))
    return found[0] if found else None


def creates(fake):
    return [c for c in fake.calls if c[0] == "create_issue"]


async def open_card(pilot, app, key, press):
    b = board(app)
    b.focus()
    b._select(reselect(b._lanes, next(i.id for i in b.store.issues() if i.key == key)))
    await settle(pilot)
    await pilot.press(press)
    await wait_for(pilot, lambda: editor(app) is not None)


def option_names(app):
    return [str(o.prompt) for o in app.screen.query_one(OptionList).options]


async def choose(pilot, app, name):
    ol = app.screen.query_one(OptionList)
    ol.highlighted = option_names(app).index(name)
    await pilot.press("enter")


async def add_field(pilot, app, name, fill=None):
    """tab -> picker -> name -> form; `fill(screen)` sets values; ctrl+s submits."""
    await pilot.press("tab")
    await wait_for_screen(pilot, app, PromptScreen)
    await choose(pilot, app, name)
    await wait_for_screen(pilot, app, FieldsScreen)
    if fill:
        fill(app.screen)
    await pilot.press("ctrl+s")
    await wait_for(pilot, lambda: not isinstance(app.screen, FieldsScreen))
    await wait_for(pilot, lambda: app.focused is editor(app))


def set_region(screen):
    screen.query_one(Select).value = "1"


def set_text(text):
    def fill(screen):
        screen.query_one(Input).value = text
    return fill


async def test_tab_runs_fields_through_console_and_opens_picker():
    app, _ctx, fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await open_card(pilot, app, "DEMO-1", "n")
        assert editor(app).border_subtitle == HINT
        await pilot.press("tab")
        await wait_for_screen(pilot, app, PromptScreen)
        assert "› fields -p DEMO   (from board)" in log_text(app)
        names = option_names(app)
        assert "Description" in names and "Priority" in names
        await pilot.press("escape")
        await wait_for(pilot, lambda: app.focused is editor(app))
        assert not creates(fake)


async def test_added_field_shows_on_card_and_composes_ids():
    app, _ctx, fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await open_card(pilot, app, "DEMO-1", "n")
        await pilot.press(*"Patch it")
        await add_field(pilot, app, "Region", set_region)
        assert board(app).card_line("lane:DEMO") == "Task · + Region"
        await pilot.press("enter")
        await wait_for(pilot, lambda: creates(fake))
        assert ("› add -p DEMO --type Task --field customfield_10010=id:1 -- 'Patch it'"
                "   (from board)") in log_text(app)
        assert creates(fake)[0][1]["customfield_10010"] == {"id": "1"}


async def test_option_id_survives_metadata_change():
    app, _ctx, fake, _ = make()
    from tests.services.test_destination import TASK
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await open_card(pilot, app, "DEMO-1", "n")
        await pilot.press(*"Keep id")
        await add_field(pilot, app, "Region", set_region)
        meta = fake.field_meta[("DEMO", TASK.id)]
        region = next(f for f in meta if f.field_id == "customfield_10010")
        i = meta.index(region)
        meta[i] = region.model_copy(update={"allowed_values": av(("1", "Azure"), ("2", "Blue"))})
        await pilot.press("enter")
        await wait_for(pilot, lambda: creates(fake))
        assert creates(fake)[0][1]["customfield_10010"] == {"id": "1"}


async def test_remove_added_field():
    app, _ctx, fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await open_card(pilot, app, "DEMO-1", "n")
        await pilot.press(*"Keep me")
        await add_field(pilot, app, "Region", set_region)
        await add_field(pilot, app, "Description", set_text("Details"))
        assert board(app).card_line("lane:DEMO") == "Task · + Description, Region"
        await pilot.press("tab")
        await wait_for_screen(pilot, app, PromptScreen)
        assert "Region (added)" in option_names(app)
        await choose(pilot, app, "Region (added)")
        await wait_for(pilot, lambda: option_names(app) == ["Edit", "Remove"])
        await choose(pilot, app, "Remove")
        await wait_for(pilot, lambda: app.focused is editor(app))
        assert board(app).card_line("lane:DEMO") == "Task · + Description"
        assert editor(app).value == "Keep me"
        await pilot.press("enter")
        await wait_for(pilot, lambda: creates(fake))
        line = next(ln for ln in log_text(app).splitlines() if "› add" in ln)
        assert "customfield_10010" not in line and "--field description=Details" in line


async def test_failed_create_reopens_with_fields():
    app, _ctx, fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await open_card(pilot, app, "DEMO-1", "n")
        await pilot.press(*"Will fail")
        await add_field(pilot, app, "Region", set_region)
        # Jira refuses the cached option (400): the card reopens, nothing is sent again
        fake.fail_next("create_issue", JbenchError(
            ExitCode.REJECTED, "rejected", "Jira rejected the request: customfield_10010: invalid option",
            field_errors={"customfield_10010": "invalid option"}))
        await pilot.press("enter")
        await wait_for(pilot, lambda: editor(app) is not None)
        assert editor(app).value == "Will fail"
        assert board(app).draft_fields["lane:DEMO"] == {"customfield_10010": "1"}
        assert board(app).draft_meta["lane:DEMO"].type == "Task"
        assert len(creates(fake)) == 1  # the one refused attempt; no resend
        assert "Region" in board(app).card_line("lane:DEMO")


async def test_child_card_fields_use_sub():
    app, _ctx, fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await open_card(pilot, app, "DEMO-1", "N")
        await pilot.press(*"X")
        await add_field(pilot, app, "Region", set_region)
        await pilot.press("enter")
        await wait_for(pilot, lambda: creates(fake))
        text = log_text(app)
        assert "› fields --parent DEMO-1   (from board)" in text
        assert "› sub DEMO-1 --type Sub-task --field customfield_10010=id:1 -- X   (from board)" in text


async def test_epic_child_card_fields_use_sub():
    app, _ctx, fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await open_card(pilot, app, "DEMO-2", "N")
        await pilot.press(*"X")
        await add_field(pilot, app, "Region", set_region)
        await pilot.press("enter")
        await wait_for(pilot, lambda: creates(fake))
        assert "› sub DEMO-2 --type Task --field customfield_10010=id:1 -- X   (from board)" in log_text(app)


async def test_type_kept_after_last_field_removed():
    app, _ctx, fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await open_card(pilot, app, "DEMO-1", "n")
        await pilot.press(*"X")
        await add_field(pilot, app, "Region", set_region)
        await pilot.press("tab")
        await wait_for_screen(pilot, app, PromptScreen)
        await choose(pilot, app, "Region (added)")
        await wait_for(pilot, lambda: option_names(app) == ["Edit", "Remove"])
        await choose(pilot, app, "Remove")
        await wait_for(pilot, lambda: app.focused is editor(app))
        await pilot.press("enter")
        await wait_for(pilot, lambda: creates(fake))
        assert "› add -p DEMO --type Task -- X   (from board)" in log_text(app)


async def test_picker_lists_exactly_optional_fields():
    app, _ctx, _fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await open_card(pilot, app, "OPS-9", "n")
        await pilot.press("tab")
        await wait_for_screen(pilot, app, PromptScreen)
        # Due date is required with no default: the create flow's prompt asks for it, not the picker
        assert option_names(app) == ["Description", "Priority", "Region", "Labels", "Teams"]


async def test_multi_option_and_labels_compose():
    app, _ctx, fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await open_card(pilot, app, "DEMO-1", "n")
        await pilot.press(*"Multi")

        def teams(screen):
            screen.query_one(SelectionList).select_all()

        await add_field(pilot, app, "Teams", teams)
        await add_field(pilot, app, "Labels", set_text("a b"))
        await pilot.press("enter")
        await wait_for(pilot, lambda: creates(fake))
        line = next(ln for ln in log_text(app).splitlines() if "› add" in ln)
        assert "--field customfield_10030=id:1,id:2" in line
        assert "--field labels=a,b" in line


async def test_tab_when_fields_read_fails_keeps_card():
    app, _ctx, fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await open_card(pilot, app, "DEMO-1", "n")
        await pilot.press(*"Stay")
        fake.fail_next("create_fields", JbenchError(ExitCode.NETWORK, "network", "boom \x1b[31m[b]x"))
        await pilot.press("tab")
        await wait_for(pilot, lambda: "boom" in str(editor(app).border_subtitle))
        assert not isinstance(app.screen, PromptScreen)
        assert editor(app).value == "Stay"
        assert "\x1b" not in str(editor(app).border_subtitle)
        assert board(app).draft_meta == {}


async def test_tab_when_console_busy_shows_busy_note():
    app, _ctx, _fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await open_card(pilot, app, "DEMO-1", "n")
        board(app).run_line = lambda line: False
        await pilot.press("tab")
        await wait_for(pilot, lambda: editor(app).border_subtitle == BUSY_NOTE)
        assert app.focused is editor(app)


async def test_enter_without_tab_line_unchanged():
    app, _ctx, fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await open_card(pilot, app, "DEMO-1", "n")
        await pilot.press(*"X", "enter")
        await wait_for(pilot, lambda: creates(fake))
        assert "› add -p DEMO -- X   (from board)" in log_text(app)
        assert not list(app.query("#capture-info"))


async def test_card_fields_line_at_80x24():
    long = [mine(hier(3, 0))]
    app, _ctx, _fake, _ = make(extra=long)
    async with app.run_test(size=(80, 24)) as pilot:
        await settle(pilot)
        await open_card(pilot, app, "DEMO-1", "n")
        await pilot.press(*"Summary stays visible")
        await add_field(pilot, app, "Region", set_region)
        await add_field(pilot, app, "Description", set_text("d"))
        await add_field(pilot, app, "Labels", set_text("x"))
        await add_field(pilot, app, "Teams", lambda s: s.query_one(SelectionList).select_all())
        info = app.query_one("#capture-info")
        assert info.region.width <= editor(app).region.width
        assert info.region.right <= editor(app).region.right
        assert editor(app).value == "Summary stays visible"
        assert info.region.y > editor(app).region.y


async def test_fields_from_board_never_go_through_alias_or_name():
    """The board holds a Jira key: when the lane's project cannot be read, an alias or a project
    named like the key must not stand in for it (R1) — the card shows the error, no picker."""
    cfg = CFG.model_copy(update={"projects": ProjectPrefs(aliases={"demo": "OPS"})})
    app, _ctx, fake, _ = make(cfg=cfg)
    fake.projects[:] = [OPS, Project(id="77", key="ZZZ", name="DEMO")]  # DEMO itself unreadable
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await open_card(pilot, app, "DEMO-1", "n")
        await pilot.press("tab")
        await wait_for(pilot, lambda: "› fields -p DEMO" in log_text(app)
                       and editor(app).border_subtitle != HINT)
        assert not isinstance(app.screen, PromptScreen)
        assert not [c for c in fake.calls if c[0] == "create_fields"]
        assert board(app).draft_meta == {}


async def test_jira_names_are_sanitized_and_literal():
    from tests.cli.test_fields_command import fm
    from tests.services.test_destination import TASK
    evil = fm("customfield_10050", "Evil\x1b[31m [b]name[/b]", "string")
    app, _ctx, _fake, _ = make(fields={("DEMO", TASK.id): [evil]})
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await open_card(pilot, app, "DEMO-1", "n")
        await pilot.press("tab")
        await wait_for_screen(pilot, app, PromptScreen)
        assert option_names(app) == ["Evil[31m [b]name[/b]"]
        await choose(pilot, app, "Evil[31m [b]name[/b]")
        await wait_for_screen(pilot, app, FieldsScreen)
        app.screen.query_one(Input).value = "v"
        await pilot.press("ctrl+s")
        await wait_for(pilot, lambda: app.focused is editor(app))
        assert board(app).card_line("lane:DEMO") == "Task · + Evil[31m [b]name[/b]"


HINT_TEXT = "enter create · tab fields · esc keep · ^u clear"


async def test_hint_is_exact_and_untruncated_at_80x24():
    app, _ctx, _fake, _ = make()
    async with app.run_test(size=(80, 24)) as pilot:
        await settle(pilot)
        await open_card(pilot, app, "DEMO-1", "n")
        await settle(pilot)
        assert HINT == HINT_TEXT and editor(app).border_subtitle == HINT_TEXT
        rows = [strip.text for strip in app.screen._compositor.render_strips()]
        assert any(HINT_TEXT in r and "…" not in r for r in rows)


# -- a late completion never gives the old draft's fields to a newer draft ---------------
async def submit_first(pilot, app):
    """Submit `First` with Region picked, without running anything; return the sent line."""
    await open_card(pilot, app, "DEMO-1", "n")
    await pilot.press(*"First")
    await add_field(pilot, app, "Region", set_region)
    sent = []
    board(app).run_line = lambda line: sent.append(line) or True
    await pilot.press("enter")
    await wait_for(pilot, lambda: sent and editor(app) is None)
    return sent[0]


def unknown():
    return JbenchError(ExitCode.UNKNOWN_OUTCOME, "unknown_outcome", "unknown")


def rejected():
    return JbenchError(ExitCode.REJECTED, "rejected", "no")


def no_fields(app):
    b = board(app)
    assert b.draft_fields == {} and b.draft_meta == {}
    assert b._command("lane:DEMO", "Second") == ["add", "-p", "DEMO", "--", "Second"]


@pytest.mark.parametrize("make_error", [unknown, rejected])
async def test_late_completion_with_open_newer_draft_keeps_fields_off(make_error):
    app, _ctx, _fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        line = await submit_first(pilot, app)
        await open_card(pilot, app, "DEMO-1", "n")
        await pilot.press("ctrl+u", *"Second")
        board(app).write_done(line, None, make_error())
        await settle(pilot)
        assert editor(app).value == "Second"
        assert board(app).card_line("lane:DEMO") == ""
        no_fields(app)


@pytest.mark.parametrize("make_error", [unknown, rejected])
async def test_late_completion_with_closed_newer_draft_keeps_fields_off(make_error):
    app, _ctx, _fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        line = await submit_first(pilot, app)
        await open_card(pilot, app, "DEMO-1", "n")
        await pilot.press("ctrl+u", *"Second", "escape")
        await wait_for(pilot, lambda: editor(app) is None)
        board(app).write_done(line, None, make_error())
        await settle(pilot)
        assert board(app).drafts["lane:DEMO"] == "Second"
        no_fields(app)


async def test_late_unknown_outcome_with_same_draft_restores_fields_quietly():
    app, _ctx, _fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        line = await submit_first(pilot, app)
        board(app).write_done(line, None, unknown())
        await settle(pilot)
        assert editor(app) is None  # exit 10 never reopens
        assert board(app).draft_fields["lane:DEMO"] == {"customfield_10010": "1"}
        assert board(app).draft_meta["lane:DEMO"].type == "Task"


@pytest.mark.parametrize("close", [False, True])
@pytest.mark.parametrize("make_error", [unknown, rejected])
async def test_retyped_identical_text_is_a_new_draft_and_gets_no_fields(make_error, close):
    """Same summary text is not the same draft: identity, not text, decides (round 2)."""
    app, _ctx, _fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        line = await submit_first(pilot, app)
        await open_card(pilot, app, "DEMO-1", "n")
        await pilot.press("ctrl+u", *"First")
        if close:
            await pilot.press("escape")
            await wait_for(pilot, lambda: editor(app) is None)
        board(app).write_done(line, None, make_error())
        await settle(pilot)
        assert board(app).card_line("lane:DEMO") == ""
        b = board(app)
        assert b.draft_fields == {} and b.draft_meta == {}
        assert b._command("lane:DEMO", "First") == ["add", "-p", "DEMO", "--", "First"]


async def test_failure_reopen_of_the_same_draft_keeps_its_fields():
    app, _ctx, _fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        line = await submit_first(pilot, app)
        board(app).write_done(line, None, rejected())
        await wait_for(pilot, lambda: editor(app) is not None)
        assert editor(app).value == "First"
        assert board(app).card_line("lane:DEMO") == "Task · + Region"
        assert board(app).draft_fields["lane:DEMO"] == {"customfield_10010": "1"}


# -- settling a pending create settles its fields too (final review F1) -------------------
async def lose_first(pilot, app, fake, store, outcome="lost_after_create"):
    """Create `First` with Region picked; the response is lost, so the create is `unknown`."""
    fake.create_outcome = outcome
    await open_card(pilot, app, "DEMO-1", "n")
    await pilot.press(*"First")
    await add_field(pilot, app, "Region", set_region)
    await pilot.press("enter")
    await wait_for(pilot, lambda: [p.state for p in store.pending()] == ["unknown"])
    await settle(pilot)
    assert board(app).draft_fields["lane:DEMO"] == {"customfield_10010": "1"}


async def select_pending(pilot, app):
    b = board(app)
    b.focus()
    b._select(reselect(b._lanes, next(i.id for i in b.store.issues() if i.key == "DEMO-1")))
    await settle(pilot)
    await pilot.press("up")
    await settle(pilot)
    assert b.selected_pending() is not None


async def capture_second(pilot, app, fake):
    before = len(creates(fake))
    await open_card(pilot, app, "DEMO-1", "n")
    assert editor(app).value == ""
    await pilot.press(*"Second", "enter")
    await wait_for(pilot, lambda: len(creates(fake)) > before)
    return creates(fake)[-1][1]


async def test_reconcile_by_marker_clears_the_draft_fields(monkeypatch):
    monkeypatch.setattr("jbench.services.reconcile.DELAYS", (0,))
    app, _ctx, fake, store = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await lose_first(pilot, app, fake, store)
        await select_pending(pilot, app)
        await pilot.press("r")
        await wait_for(pilot, lambda: store.pending() == [])
        await settle(pilot)
        b = board(app)
        assert b.draft_fields == {} and b.draft_meta == {} and b.drafts == {}
        assert "customfield_10010" not in await capture_second(pilot, app, fake)


async def test_create_again_clears_the_draft_fields(monkeypatch):
    monkeypatch.setattr("jbench.services.reconcile.DELAYS", (0,))
    app, _ctx, fake, store = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await lose_first(pilot, app, fake, store, "lost_before_create")
        await select_pending(pilot, app)
        await pilot.press("r")  # nothing was created: "Create it again" (without the fields)
        await wait_for(pilot, lambda: len(app.screen_stack) > 1)
        await pilot.press("enter")
        await wait_for(pilot, lambda: len(creates(fake)) == 2 and store.pending() == [])
        await settle(pilot)
        b = board(app)
        assert b.draft_fields == {} and b.draft_meta == {} and b.drafts == {}
        assert "customfield_10010" not in await capture_second(pilot, app, fake)


async def test_newer_draft_keeps_its_fields_when_reconcile_completes(monkeypatch):
    monkeypatch.setattr("jbench.services.reconcile.DELAYS", (0,))
    app, _ctx, fake, store = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await lose_first(pilot, app, fake, store)
        await select_pending(pilot, app)
        sent = []
        real = board(app).run_line
        board(app).run_line = lambda line: sent.append(line) or True  # reconcile "in flight"
        await pilot.press("r")
        await wait_for(pilot, lambda: sent)
        board(app).run_line = real
        await open_card(pilot, app, "DEMO-1", "n")  # a newer draft starts meanwhile
        await pilot.press("ctrl+u", *"Second")
        await add_field(pilot, app, "Region", set_region)
        board(app).write_done(sent[0], None, None)  # the reconcile finishes: First was created
        await settle(pilot)
        b = board(app)
        assert b.draft_fields["lane:DEMO"] == {"customfield_10010": "1"}
        assert b.draft_meta["lane:DEMO"].type == "Task" and editor(app).value == "Second"


@pytest.mark.parametrize("size", [(120, 40), (80, 24)])
async def test_fields_row_lines_up_with_the_summary_text(size):
    app, _ctx, _fake, _ = make()
    async with app.run_test(size=size) as pilot:
        await settle(pilot)
        await open_card(pilot, app, "DEMO-1", "n")
        await pilot.press(*"Aligned")
        await add_field(pilot, app, "Region", set_region)
        await settle(pilot)
        info = board(app)._info
        assert info is not None and info.is_attached
        assert board(app).card_line("lane:DEMO") == "Task · + Region"
        assert info.content_region.x == editor(app).content_region.x
        rows = [strip.text for strip in app.screen._compositor.render_strips()]
        line = next(r for r in rows if "Task · + Region" in r)
        text = next(r for r in rows if "Aligned" in r)
        assert line.index("Task") == text.index("Aligned")


# -- a draft prepared BEFORE `r` is not the settled operation's draft (residual round F1) ----
@pytest.mark.parametrize("outcome", ["lost_after_create", "lost_before_create"])
async def test_draft_prepared_before_reconcile_keeps_summary_fields_and_meta(monkeypatch, outcome):
    monkeypatch.setattr("jbench.services.reconcile.DELAYS", (0,))
    app, _ctx, fake, store = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await lose_first(pilot, app, fake, store, outcome)
        await open_card(pilot, app, "DEMO-1", "n")  # First's draft comes back; start over on it
        await pilot.press("ctrl+u", *"Second")
        await add_field(pilot, app, "Description", set_text("Only for Second"))
        await pilot.press("escape")
        await wait_for(pilot, lambda: editor(app) is None)
        await select_pending(pilot, app)
        await pilot.press("r")
        if outcome == "lost_before_create":
            await wait_for(pilot, lambda: len(app.screen_stack) > 1)
            await pilot.press("enter")  # create it again
            await wait_for(pilot, lambda: len(creates(fake)) == 2)
        await wait_for(pilot, lambda: store.pending() == [])
        await settle(pilot)
        b = board(app)
        assert b.drafts == {"lane:DEMO": "Second"}
        assert b.draft_fields == {"lane:DEMO": {"description": "Only for Second"}}
        assert b.draft_meta["lane:DEMO"].type == "Task"
        assert b._command("lane:DEMO", "Second") == [
            "add", "-p", "DEMO", "--type", "Task", "--field", "description=Only for Second",
            "--", "Second"]
