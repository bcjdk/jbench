"""Safe browser opening: GUI/SSH/text-browser guard, resolver-only URLs, validated refs."""
import os
import webbrowser

import pytest

from jbench.cli.main import main
from jbench.errors import JbenchError
from jbench.jira.fake import FakeJira
from jbench.opener import browser_usable, open_url
from jbench.tui.board import RefLinks
from tests.cli.test_read_commands import mkctx
from tests.helpers import DEMO, ME, fake_browser, mk

REAL_GET = webbrowser.get  # conftest replaces it per test with a blocking controller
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
    # webbrowser splits BROWSER on the host's os.pathsep (";" on Windows), whatever `platform` says
    ({"BROWSER": f"firefox{os.pathsep}elinks"}, "darwin", GUI, False),
    ({"DISPLAY": ":0"}, "linux", webbrowser.GenericBrowser("w3m"), False),
    ({"DISPLAY": ":0"}, "linux", webbrowser.BackgroundBrowser("xdg-open"), True),
    ({"DISPLAY": ":0"}, "linux", webbrowser.Elinks("elinks"), False),  # UnixBrowser, foreground
    ({"DISPLAY": ":0"}, "linux", webbrowser.BackgroundBrowser("w3m"), False),
    ({"DISPLAY": ":0"}, "linux", webbrowser.GenericBrowser("firefox"), False),  # waits in foreground
    ({"DISPLAY": ":0"}, "linux", webbrowser.Chrome("google-chrome"), True),
])
def test_open_guard_matrix(env, platform, browser, ok):
    assert browser_usable(env, platform=platform, browser=browser) is ok


def test_open_guard_no_browser_registered(monkeypatch):
    def none():
        raise webbrowser.Error("could not locate runnable browser")
    monkeypatch.setattr(webbrowser, "get", none)
    assert browser_usable({}, platform="darwin") is False


class Rec(webbrowser.BaseBrowser):
    def __init__(self, name, result, calls):
        super().__init__(name)
        self.result, self.calls = result, calls

    def open(self, url, new=0, autoraise=True):
        self.calls.append((self.name, url))
        return self.result


def registry(monkeypatch, *controllers):
    """Real `webbrowser.get()` over a fake `_tryorder` of controllers."""
    monkeypatch.setattr(webbrowser, "get", REAL_GET)
    monkeypatch.setattr(webbrowser, "_tryorder", [c.name for c in controllers])
    monkeypatch.setattr(webbrowser, "_browsers", {c.name: [None, c] for c in controllers})


def test_open_without_gui_prints_url(monkeypatch, capsys):
    calls = []
    registry(monkeypatch, Rec("gui", True, calls))
    f = FakeJira([mk(1, assignee=ME)], [DEMO])
    assert main(["open", "DEMO-1"], mkctx(f, env={"SSH_CONNECTION": "x"})) == 0
    assert capsys.readouterr().out.strip() == f"Open in your browser: {URL}"
    assert calls == []
    urls = fake_browser(monkeypatch)
    assert main(["open", "DEMO-1"], mkctx(f, env={})) == 0
    assert capsys.readouterr().out.strip() == f"Opened {URL}" and urls == [URL]


async def test_open_url_launches_the_checked_controller(monkeypatch):
    calls = []
    registry(monkeypatch, Rec("gui", True, calls), Rec("backup", True, calls))
    assert await open_url(URL, {"DISPLAY": ":0"}) is True
    assert calls == [("gui", URL)]


async def test_failing_controller_does_not_fall_through(monkeypatch):
    calls = []
    registry(monkeypatch, Rec("gui", False, calls), Rec("elinks", True, calls))
    assert await open_url(URL, {"DISPLAY": ":0"}) is False  # URL is printed instead
    assert calls == [("gui", URL)]


async def test_text_browser_first_in_order_is_rejected(monkeypatch):
    calls = []
    registry(monkeypatch, Rec("elinks", True, calls), Rec("gui", True, calls))
    assert await open_url(URL, {"DISPLAY": ":0"}) is False
    assert calls == []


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


async def test_open_url_launch_result(monkeypatch):
    urls = fake_browser(monkeypatch)
    assert await open_url(URL, {}) is True and urls == [URL]
    fake_browser(monkeypatch, launched=False)  # the controller could not launch a browser
    assert await open_url(URL, {}) is False


class FakePopen:
    def __init__(self, calls):
        self.calls = calls

    def __call__(self, cmd, **kw):
        self.calls.append((cmd, kw))
        return self

    def poll(self):
        return None  # still running: launched


def use(monkeypatch, browser):
    monkeypatch.setattr("jbench.opener.usable_browser", lambda *a, **k: browser)


async def test_background_browser_detached_from_terminal(monkeypatch):
    import subprocess
    calls = []
    monkeypatch.setattr(subprocess, "Popen", FakePopen(calls))
    use(monkeypatch, webbrowser.BackgroundBrowser(["xdg-open", "%s"]))
    assert await open_url(URL, {"DISPLAY": ":0"}) is True
    (cmd, kw), = calls
    assert cmd == ["xdg-open", URL]
    assert (kw["stdin"], kw["stdout"], kw["stderr"]) == (subprocess.DEVNULL,) * 3


async def test_macos_osascript_controller_detached_from_terminal(monkeypatch):
    import subprocess

    class OSA(webbrowser.BaseBrowser):
        def open(self, *a, **k):
            raise AssertionError("would inherit the terminal's stdout/stderr")
    monkeypatch.setattr(webbrowser, "MacOSXOSAScript", OSA, raising=False)
    calls = []

    def run(cmd, **kw):
        calls.append((cmd, kw))
        return subprocess.CompletedProcess(cmd, 0)
    monkeypatch.setattr(subprocess, "run", run)
    use(monkeypatch, OSA("default"))
    assert await open_url(URL, {}) is True
    use(monkeypatch, OSA("Safari"))
    assert await open_url(URL, {}) is True
    assert [c for c, _ in calls] == [["osascript"]] * 2
    assert calls[0][1]["input"] == f'open location "{URL}"'
    assert 'tell application "Safari"' in calls[1][1]["input"]
    assert all((kw["stdout"], kw["stderr"]) == (subprocess.DEVNULL,) * 2 for _, kw in calls)


async def test_any_controller_exception_means_not_launched(monkeypatch):
    class Broken(webbrowser.BaseBrowser):
        def open(self, *a, **k):
            raise ValueError("bad controller")
    use(monkeypatch, Broken("broken"))
    assert await open_url(URL, {}) is False
