"""Slice 4b acceptance: project selection (pins, aliases) and optional fields at capture.
Public entry points only: CLI `main`, the services' reconcile entry, and the workspace driven by
Pilot, against FakeJira. Synthetic data only."""
import asyncio
import json
import threading
from datetime import timedelta

from jbench.cli.main import main
from jbench.config import ProjectPrefs, load_config, save_config, update_config
from jbench.context import AppContext
from jbench.jira.fake import FakeJira
from jbench.services import reconcile as rec
from tests.cli.test_fields_command import fake as fields_fake
from tests.cli.test_read_commands import mkctx
from tests.helpers import DEMO, ME, ScriptedUi, mk
from tests.services.test_destination import OPS, STD, WEB
from tests.test_config import make as make_cfg
from tests.tui.test_app_layout import settle
from tests.tui.test_capture_fields import (
    add_field,
    creates,
    make,
    open_card,
    set_region,
)


def _creates(f):
    return [c for c in f.calls if c[0] == "create_issue"]


def test_4b_alias_and_pin_route_creates(capsys):
    """Pins and aliases: `alias front WEB` then `add -p front` creates in WEB; the pin is kept."""
    f = FakeJira([mk(1, assignee=ME)], [DEMO, OPS, WEB],
                 issue_types={p.key: list(STD) for p in (DEMO, OPS, WEB)})
    save_config(make_cfg(projects=ProjectPrefs()))
    ctx = lambda: AppContext.for_tests(f, config=load_config())
    assert main(["alias", "front", "WEB"], ctx) == 0
    assert main(["pin", "OPS"], ctx) == 0
    capsys.readouterr()
    assert main(["add", "-p", "front", "Routed", "--json"], ctx) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["project"] == "WEB" and out["key"].startswith("WEB-")
    assert _creates(f)[0][1]["project"] == {"key": "WEB"}
    assert load_config().projects.pins == ["OPS"]
    assert load_config().projects.aliases == {"front": "WEB"}


async def test_4b_board_tab_description_reaches_jira():
    """Board: `tab` adds Description to a capture card and the text reaches Jira as ADF."""
    from textual.widgets import Input
    app, _ctx, fake_, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await open_card(pilot, app, "DEMO-1", "n")
        await pilot.press(*"Write it up")
        await add_field(pilot, app, "Description",
                        lambda s: setattr(s.query_one(Input), "value", "First line"))
        await pilot.press("enter")
        from tests.tui.test_board_render import wait_for
        await wait_for(pilot, lambda: creates(fake_))
    adf = creates(fake_)[0][1]["description"]
    assert adf["type"] == "doc" and "First line" in json.dumps(adf)


async def test_4b_cli_field_parity_with_board():
    """The board and the CLI send equal payloads for the same field choices."""
    app, _ctx, board_fake, _ = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        await open_card(pilot, app, "DEMO-1", "n")
        await pilot.press(*"Same")
        await add_field(pilot, app, "Region", set_region)
        await pilot.press("enter")
        from tests.tui.test_board_render import wait_for
        await wait_for(pilot, lambda: creates(board_fake))
    cli_fake = fields_fake()
    code = await asyncio.to_thread(
        main, ["add", "-p", "DEMO", "--type", "Task", "--field", "customfield_10010=id:1", "Same"],
        mkctx(cli_fake))
    assert code == 0
    b, c = creates(board_fake)[0][1], _creates(cli_fake)[0][1]
    for key in ("project", "issuetype", "summary", "customfield_10010"):
        assert b[key] == c[key]
    assert b["customfield_10010"] == {"id": "1"}


async def test_4b_create_again_names_dropped_fields(tmp_path):
    """A create logged with fields and then lost: 'create again' names the fields it drops,
    sends without them, and the log holds ids only."""
    from jbench.models import IssueTypeMeta
    from tests.services.test_capture import OP_X, fm
    from tests.services.test_reconcile import R
    r = R(tmp_path)
    r.ctx.type_cache["DEMO"] = [IssueTypeMeta(id="10001", name="Task", subtask=False,
                                              hierarchy_level=0)]
    r.ctx.field_cache[("DEMO", "10001")] = [fm("description", "Description", required=False),
                                            fm("priority", "Priority", required=False)]
    r.sent(summary="Draft rollback steps", fields="description,priority")
    assert all("fields" not in ln or ln["fields"] == "description,priority" for ln in r.lines())
    ui = ScriptedUi(choices=[0])
    res = await rec.reconcile(r.log.operations()[OP_X], ctx=r.ctx, ui=ui, sleep=r.sleep,
                              now=lambda: r.fake.now + timedelta(seconds=0))
    assert "Create again without Description, Priority?" in ui.prompts[0]
    assert res.state == "confirmed"
    sent = _creates(r.fake)[0][1]
    assert "description" not in sent and "priority" not in sent


def test_4b_concurrent_config_writes_survive():
    """Two writers changing different settings at once: both changes survive."""
    save_config(make_cfg())
    start = threading.Barrier(2)
    errors: list[Exception] = []

    def pin():
        try:
            start.wait(5)
            update_config(load_config(), lambda c: c.model_copy(update={
                "projects": c.projects.model_copy(update={"pins": ["OPS"]})}))
        except Exception as e:  # noqa: BLE001 - surfaced below
            errors.append(e)

    def inbox():
        try:
            start.wait(5)
            update_config(load_config(), lambda c: c.model_copy(update={
                "capture": c.capture.model_copy(update={"inbox": "DEMO"})}))
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    ts = [threading.Thread(target=pin), threading.Thread(target=inbox)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(10)
    assert not errors
    final = load_config()
    assert final.projects.pins == ["OPS"] and final.capture.inbox == "DEMO"
