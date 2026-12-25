"""Slice 3 / Task 10: text and required-fields overlays."""
from rich.text import Text
from textual.widgets import Input, SelectionList, Static
from textual.widgets._select import SelectOverlay

from jbench.context import AppContext
from jbench.errors import Cancelled
from jbench.jira.fake import FakeJira
from jbench.models import AllowedValue, IssueTypeMeta
from jbench.services.fields import FieldSpec
from jbench.store import BoardStore
from jbench.tui.app import JbenchApp
from jbench.tui.console import Console
from jbench.tui.tui_ui import FieldsScreen, TextPromptScreen, TuiUi
from tests.cli.test_read_commands import CFG
from tests.helpers import DEMO, ME, mk
from tests.services.test_capture import fm
from tests.tui.test_app_layout import log_text, settle
from tests.tui.test_board_render import wait_for, wait_for_screen

OPTS = [AllowedValue(id="1", name="Alpha"), AllowedValue(id="2", name="Beta")]
TEXT = FieldSpec(field_id="cf_t", name="Team", kind="text", required=True)
DATE = FieldSpec(field_id="cf_d", name="Due", kind="date", required=True)
OPT = FieldSpec(field_id="cf_o", name="Area", kind="option", required=True, options=OPTS)


def make():
    ctx = AppContext.for_tests(FakeJira([mk(1, assignee=ME)], [DEMO]), config=CFG)
    return JbenchApp(ctx, BoardStore(), syncer_factory=lambda c, s: None)


def start(app, coro, group="ui"):
    out: list = []

    async def run():
        try:
            out.append(await coro)
        except BaseException as e:  # noqa: BLE001
            out.append(e)
    app.run_worker(run(), group=group)
    return out


def static_text(app) -> str:
    return "\n".join(w.content.plain for w in app.screen.query(Static) if hasattr(w.content, "plain"))


async def test_text_overlay_returns_typed_text():
    app = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        out = start(app, TuiUi(app).ask_text("Name?"))
        await wait_for_screen(pilot, app, TextPromptScreen)
        await pilot.press(*"hello", "enter")
        await wait_for(pilot, lambda: out)
        assert out == ["hello"]


async def test_text_overlay_secret_masks_and_esc_cancels():
    app = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        out = start(app, TuiUi(app).ask_text("Token?", secret=True))
        await wait_for_screen(pilot, app, TextPromptScreen)
        assert app.screen.query_one(Input).password
        await pilot.press("escape")
        await wait_for(pilot, lambda: out)
        assert isinstance(out[0], Cancelled)


async def test_wait_for_screen_means_ready_for_the_first_key():
    # app.screen switches on push, before the modal mounts and focuses its first field; a
    # key pressed in that gap is lost (CI flake: "core" arrived as "ore").
    app = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        start(app, TuiUi(app).ask_fields("DEMO", [TEXT, OPT], {}))
        await wait_for_screen(pilot, app, FieldsScreen, poll=0)
        await pilot.press("c")
        await wait_for(pilot, lambda: app.screen.query_one("#f0", Input).value == "c", timeout=2)


async def test_fields_overlay_returns_text_and_option():
    app = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        out = start(app, TuiUi(app).ask_fields("DEMO", [TEXT, OPT], {}))
        await wait_for_screen(pilot, app, FieldsScreen)
        assert "DEMO" in static_text(app)
        await pilot.press(*"core", "tab", "enter", "down", "enter", "ctrl+s")
        await wait_for(pilot, lambda: out)
        assert out == [{"cf_t": "core", "cf_o": "1"}]


async def test_fields_overlay_prefills_and_enter_on_last_submits():
    app = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        out = start(app, TuiUi(app).ask_fields("DEMO", [DATE], {"cf_d": "2026-01-02"}))
        await wait_for_screen(pilot, app, FieldsScreen)
        await pilot.press("enter")
        await wait_for(pilot, lambda: out)
        assert out == [{"cf_d": "2026-01-02"}]


async def test_fields_overlay_bad_date_shows_error_and_stays():
    app = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        out = start(app, TuiUi(app).ask_fields("DEMO", [DATE], {}))
        await wait_for_screen(pilot, app, FieldsScreen)
        await pilot.press(*"nope", "enter")
        await wait_for(pilot, lambda: "YYYY-MM-DD" in static_text(app))
        assert out == [] and isinstance(app.screen, FieldsScreen)
        app.screen.query_one(Input).value = "2026-03-04"
        await pilot.press("enter")
        await wait_for(pilot, lambda: out)
        assert out == [{"cf_d": "2026-03-04"}]


async def test_fields_overlay_esc_keeps_typed_values_in_place():
    app = make()
    values: dict = {}
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        out = start(app, TuiUi(app).ask_fields("DEMO", [TEXT, DATE], values))
        await wait_for_screen(pilot, app, FieldsScreen)
        await pilot.press(*"core", "escape")
        await wait_for(pilot, lambda: out)
        assert isinstance(out[0], Cancelled)
        assert values["cf_t"] == "core"


async def test_fields_overlay_multi_and_labels():
    multi = FieldSpec(field_id="cf_m", name="Areas", kind="multi_option", required=True, options=OPTS)
    labels = FieldSpec(field_id="cf_l", name="Tags", kind="labels", required=True)
    app = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        out = start(app, TuiUi(app).ask_fields("DEMO", [multi, labels], {"cf_m": ["2"]}))
        await wait_for_screen(pilot, app, FieldsScreen)
        assert app.screen.query_one(SelectionList).selected == ["2"]
        await pilot.press("tab", *"a b", "ctrl+s")
        await wait_for(pilot, lambda: out)
        assert out == [{"cf_m": ["2"], "cf_l": "a,b"}]


async def test_option_labels_render_literally():
    evil = FieldSpec(field_id="cf_o", name="[b]Area[/b]", kind="option", required=True,
                     options=[AllowedValue(id="1", name="[/x] evil")])
    app = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        start(app, TuiUi(app).ask_fields("DEMO", [evil], {}))
        await wait_for_screen(pilot, app, FieldsScreen)
        assert "[b]Area[/b]" in static_text(app)
        await pilot.press("enter")  # open the dropdown
        await pilot.pause(0.1)
        prompts = [o.prompt for o in app.screen.query_one(SelectOverlay).options]
        assert any(isinstance(p, Text) and p.plain == "[/x] evil" for p in prompts)


async def test_form_labels_and_option_names_are_sanitized_but_ids_kept():
    esc = "\x1b[31m"
    multi = FieldSpec(field_id="cf_m", name=f"Tea{esc}ms", kind="multi_option", required=False,
                      options=[AllowedValue(id="7", name=f"Re{esc}d")])
    opt = FieldSpec(field_id="cf_o", name=f"Are{esc}a", kind="option", required=False,
                    options=[AllowedValue(id="9", name=f"No{esc}rth")])
    app = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        out = start(app, TuiUi(app).ask_fields("DEMO", [opt, multi], {"cf_o": "9", "cf_m": ["7"]}))
        await wait_for_screen(pilot, app, FieldsScreen)
        labels = [str(lb.render()) for lb in app.screen.query("Label")]
        assert not any("\x1b" in t for t in labels)
        assert any("Are[31ma" in t for t in labels) and any("Tea[31mms" in t for t in labels)
        sel = app.screen.query_one(SelectionList)
        assert [o.value for o in sel.options] == ["7"]
        assert all("\x1b" not in str(o.prompt) for o in sel.options)
        await pilot.press("enter")
        await pilot.pause(0.1)
        prompts = [str(o.prompt) for o in app.screen.query_one(SelectOverlay).options]
        assert all("\x1b" not in p for p in prompts) and "No[31mrth" in prompts
        await pilot.press("escape")
        app.screen.action_submit()
        await wait_for(pilot, lambda: out)
        assert out == [{"cf_o": "9", "cf_m": ["7"]}]


async def test_console_add_prompts_required_field_and_creates():
    t = IssueTypeMeta(id="10001", name="Task", subtask=False, hierarchy_level=0)
    fake = FakeJira([mk(1, assignee=ME)], [DEMO], issue_types={"DEMO": [t]},
                    fields={("DEMO", "10001"): [fm("customfield_1", "Team")]})
    app = JbenchApp(AppContext.for_tests(fake, config=CFG), BoardStore(),
                    syncer_factory=lambda c, s: None)
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        app.query_one("#console-input").focus()
        app.query_one("#console-input").value = 'add -p DEMO "X"'
        await pilot.press("enter")
        await wait_for_screen(pilot, app, FieldsScreen)
        await pilot.press(*"core", "enter")
        await wait_for(pilot, lambda: fake.created)
        assert next(c for c in fake.calls if c[0] == "create_issue")[1]["customfield_1"] == "core"
        await wait_for(pilot, lambda: "DEMO-" in log_text(app))  # result line follows the create


def _app_with_required_field():
    t = IssueTypeMeta(id="10001", name="Task", subtask=False, hierarchy_level=0)
    fake = FakeJira([mk(1, assignee=ME)], [DEMO], issue_types={"DEMO": [t]},
                    fields={("DEMO", "10001"): [fm("customfield_1", "Team")]})
    return JbenchApp(AppContext.for_tests(fake, config=CFG), BoardStore(),
                     syncer_factory=lambda c, s: None), fake


async def test_console_esc_keeps_typed_value_for_next_add():
    app, fake = _app_with_required_field()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        for _ in range(2):
            app.query_one("#console-input").focus()
            app.query_one("#console-input").value = 'add -p DEMO "X"'
            await pilot.press("enter")
            await wait_for_screen(pilot, app, FieldsScreen)
            if _ == 0:
                await pilot.press(*"core", "escape")
                await wait_for(pilot, lambda: not isinstance(app.screen, FieldsScreen))
                await settle(pilot)
        assert app.screen.query_one(Input).value == "core"
        assert fake.created == []


async def test_ctrl_c_in_fields_overlay_cancels_command_and_closes_modal():
    # TextPromptScreen shares the same TuiUi._wait / ctrl+c binding path.
    app, fake = _app_with_required_field()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        base = len(app.screen_stack)
        app.query_one("#console-input").focus()
        app.query_one("#console-input").value = 'add -p DEMO "X"'
        await pilot.press("enter")
        await wait_for_screen(pilot, app, FieldsScreen)
        await pilot.press("ctrl+c")
        await wait_for(pilot, lambda: len(app.screen_stack) == base)
        assert not app.query_one(Console).busy and fake.created == []
