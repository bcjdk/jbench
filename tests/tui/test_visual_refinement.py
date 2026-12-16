"""Slice 2 / Task 14: workspace visual refinement (styling only; behaviour unchanged)."""
import re

from rich.cells import cell_len
from rich.console import Console as RichConsole
from textual.widgets import Static

from tests.tui.test_app_layout import header, make, settle
from tests.tui.test_board_render import Host, base_issues, lane_text, lanes, make_store
from tests.tui.test_board_render import settle as settle_host

CON = RichConsole()


def clicks(lane) -> set[str]:
    return {s.style.meta["@click"] for s in lane.text.spans if hasattr(s.style, "meta") and "@click" in s.style.meta}


async def test_selected_card_marker_spacing_bold_key_and_full_band():
    app = Host(make_store(base_issues()))
    async with app.run_test(size=(120, 40)) as pilot:
        await settle_host(pilot)
        lane = lanes(app)["DEMO"]
        lines = lane.text.plain.splitlines()
        assert "┌─ » DEMO-1 " in lines[1] and "»DEMO" not in lane_text(app, "DEMO")
        at = lines[1].index("DEMO-1")
        assert lane.text.get_style_at_offset(CON, len(lines[0]) + 1 + at).bold  # key survives NO_COLOR
        for y in range(1, 5):  # all four card rows carry the selection style
            off = len(lines[0]) + 1 + sum(len(x) + 1 for x in lines[1:y]) + 1
            assert lane.text.get_style_at_offset(CON, off).reverse


async def test_link_spans_unchanged_and_style_split():
    app = Host(make_store(base_issues()))
    async with app.run_test(size=(120, 40)) as pilot:
        await settle_host(pilot)
        lane = lanes(app)["DEMO"]
        assert clicks(lane) == {"open_ref('DEMO')", "open_ref('DEMO-1')", "open_ref('DEMO-2')",
                                "open_ref('DEMO-123')"}
        assert lane.link_style.color is None and lane.link_style_hover.color is None  # no widget-wide colour
        assert lane.link_style_hover.underline and not lane.link_style.underline
        # the summary keeps the default foreground; only the key carries link colour
        assert lane.text.get_style_at_offset(CON, lane.text.plain.index("sub work")).color is None
        # ...while its key does carry the link role colour
        assert lane.text.get_style_at_offset(CON, lane.text.plain.index("DEMO-2")).color is not None


async def test_priority_words_stay_and_are_coloured():
    app = Host(make_store(base_issues()))
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.press("down", "down")  # leave DEMO-1 so it is not the selected band
        await settle_host(pilot)
        lane = lanes(app)["DEMO"]
        assert "Task · High" in lane.text.plain
        off = lane.text.plain.index("High")
        assert lane.text.get_style_at_offset(CON, off).color is not None


async def test_lane_header_band_count_and_no_palette():
    app = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        assert app.ENABLE_COMMAND_PALETTE is False
        assert not any("palette" in (b.description or "").lower()
                       for _, b, *_ in app.screen.active_bindings.values())
        assert not [k for k in app.query("FooterKey") if "palette" in str(k.render()).lower()]
        head = lanes_text(app)[0]
        assert re.fullmatch(r"▾ \S+  .*\(\d+\) \[\+\]", head) and cell_len(head) >= 100


def lanes_text(app):
    from jbench.tui.board import Lane
    return [la.text.plain.splitlines()[0] for la in app.query(Lane)]


async def test_console_prompt_prefix_and_title():
    app = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        assert str(app.query_one("#console-prompt", Static).render()).strip() == "jbench ›"
        assert app.query_one("#console-input").border_title == "Console"


async def test_no_color_keeps_text_markers(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    app = make()
    async with app.run_test(size=(120, 40)) as pilot:
        await settle(pilot)
        assert app.no_color
        app.sync_status = lambda: "partial · synced 3m ago"
        app._refresh_header()
        assert "partial" in header(app)
        app.sync_status = lambda: "stale · synced 2h ago"
        app._refresh_header()
        assert "stale" in header(app)
    host = Host(make_store(base_issues()))
    async with host.run_test(size=(120, 40)) as pilot:
        await settle_host(pilot)
        assert "» DEMO-1" in lane_text(host, "DEMO")
        assert "⚠ Weird" in lane_text(host, "OPS")
