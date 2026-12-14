"""Safe browser opening: GUI/SSH/text-browser guard, resolver-only URLs, validated refs."""
import webbrowser

import pytest

from jbench.cli.main import main
from jbench.errors import JbenchError
from jbench.jira.fake import FakeJira
from jbench.tui.board import RefLinks
from jbench.tui.open import browser_usable, open_url
from tests.cli.test_read_commands import mkctx
from tests.helpers import DEMO, ME, fake_browser, mk

GUI = object()  # stands in for a GUI controller (MacOSXOSAScript, WindowsDefault, Chrome…)
URL = "https://example.atlassian.net/browse/DEMO-1"


@pytest.mark.parametrize(("env", "platform", "browser", "ok"), [
    ({}, "darwin", GUI, True),
    ({}, "win32", GUI, True),
    ({}, "linux", GUI, False),
    ({"DISPLAY": ":0"}, "linux", GUI, True),
    ({"WAYLAND_DISPLAY": "wayland-0"}, "linux", GUI, True),
    ({"SSH_CONNECTION": "10.0.0.1 50000 10.0.0.2 22"}, "darwin", GUI, False),
    ({"SSH_TTY": "/dev/ttys001", "DISPLAY": ":0"}, "linux", GUI, False),
    ({"DISPLAY": ":0", "BROWSER": "w3m"}, "linux", GUI, False),
    ({"BROWSER": "/usr/bin/lynx %s"}, "darwin", GUI, False),
    ({"BROWSER": "firefox:elinks"}, "darwin", GUI, False),
    ({"DISPLAY": ":0"}, "linux", webbrowser.GenericBrowser("w3m"), False),
    ({"DISPLAY": ":0"}, "linux", webbrowser.BackgroundBrowser("xdg-open"), True),
])
def test_open_guard_matrix(env, platform, browser, ok):
    assert browser_usable(env, platform=platform, browser=browser) is ok


def test_open_guard_no_browser_registered(monkeypatch):
    def none():
        raise webbrowser.Error("could not locate runnable browser")
    monkeypatch.setattr(webbrowser, "get", none)
    assert browser_usable({}, platform="darwin") is False


def test_open_without_gui_prints_url(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(webbrowser, "open", lambda u: calls.append(u) or True)
    f = FakeJira([mk(1, assignee=ME)], [DEMO])
    assert main(["open", "DEMO-1"], mkctx(f, env={"SSH_CONNECTION": "x"})) == 0
    assert capsys.readouterr().out.strip() == f"Open in your browser: {URL}"
    assert calls == []
    urls = fake_browser(monkeypatch)
    assert main(["open", "DEMO-1"], mkctx(f, env={})) == 0
    assert capsys.readouterr().out.strip() == f"Opened {URL}" and urls == [URL]


async def test_open_url_launch_result(monkeypatch):
    urls = fake_browser(monkeypatch)
    assert await open_url(URL, {}) is True and urls == [URL]
    monkeypatch.setattr(webbrowser, "open", lambda u: False)  # no browser could be launched
    assert await open_url(URL, {}) is False


async def test_open_ref_invalid_rejected(monkeypatch):
    urls = fake_browser(monkeypatch)
    for bad in ("https://evil.example/browse/DEMO-1", "http://example.atlassian.net/browse/DEMO-1",
                "https://example.atlassian.net/browse/DEMO-1/../x", "javascript:alert(1)",
                "https://example.atlassian.net/browse/demo-1", f"{URL}?x=1"):
        with pytest.raises(JbenchError):
            await open_url(bad, {})
    assert urls == []

    posted = []

    class W(RefLinks):
        def post_message(self, m):
            posted.append(m)
    for bad in ("DEMO-1') or app.quit('", "demo-1", "", "DEMO 1", "DEMO-1\x1b"):
        W().action_open_ref(bad)
    W().action_open_ref("DEMO-1")
    W().action_open_ref("OPS")
    assert [m.ref for m in posted] == ["DEMO-1", "OPS"]
