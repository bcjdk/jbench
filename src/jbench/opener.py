"""Safe browser opening: never take over the terminal (SSH session, headless Linux, text browser)."""
import asyncio
import os
import subprocess
import sys
import webbrowser
from collections.abc import Mapping

from .errors import ExitCode, JbenchError
from .links import is_resolver_url

TEXT_BROWSERS = {"lynx", "w3m", "links", "elinks", "www-browser"}


def _text_browser(command: str) -> bool:
    words = command.split()
    return bool(words) and os.path.basename(words[0]).removesuffix(".exe") in TEXT_BROWSERS


def _foreground(b: object) -> bool:
    """Controllers that run in the terminal and wait: console browsers, BROWSER commands,
    UnixBrowser subclasses with background=False (e.g. webbrowser.Elinks)."""
    return ((isinstance(b, webbrowser.GenericBrowser) and not isinstance(b, webbrowser.BackgroundBrowser))
            or getattr(b, "background", True) is False
            or _text_browser(str(getattr(b, "name", "") or "")))


def usable_browser(env: Mapping[str, str], platform: str = sys.platform,
                   browser: object = None) -> webbrowser.BaseBrowser | None:
    """The controller to launch with, or None when opening would hand the terminal to a text
    browser or nothing could show it. May run `webbrowser.get()` (which can spawn processes):
    call it off the event loop."""
    if env.get("SSH_CONNECTION") or env.get("SSH_TTY"):
        return None
    if platform.startswith("linux") and not (env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")):
        return None
    if any(_text_browser(e) for e in env.get("BROWSER", "").split(os.pathsep)):
        return None
    if browser is None:
        try:
            browser = webbrowser.get()
        except webbrowser.Error:
            return None
    return None if _foreground(browser) else browser  # type: ignore[return-value]


def browser_usable(env: Mapping[str, str], platform: str = sys.platform,
                   browser: object = None) -> bool:
    return usable_browser(env, platform, browser) is not None


def _launch(url: str, env: Mapping[str, str]) -> bool:
    # Launch through the controller that was checked: webbrowser.open() would fall through
    # `_tryorder` to the next controller (possibly a text browser) when this one fails.
    b = usable_browser(env)
    if b is None:
        return False
    try:
        return _detached_open(b, url)
    except Exception:  # noqa: BLE001 - any controller failure: not launched, the URL is shown
        return False


def _detached_open(b: webbrowser.BaseBrowser, url: str) -> bool:
    """Open without handing the launched process the terminal's stdio: inside the TUI its
    output would corrupt the screen. Background UnixBrowsers already use DEVNULL."""
    quiet = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if isinstance(b, webbrowser.BackgroundBrowser):
        cmd = [b.name, *(a.replace("%s", url) for a in b.args)]
        if not sys.platform.startswith("win"):
            quiet["start_new_session"] = True
        return subprocess.Popen(cmd, close_fds=True, **quiet).poll() is None
    osa = getattr(webbrowser, "MacOSXOSAScript", None)  # osascript errors go to inherited stderr
    if osa is not None and isinstance(b, osa):  # same script as the stdlib controller
        url = url.replace('"', "%22")
        script = (f'open location "{url}"' if b.name == "default" else
                  f'tell application "{b.name}"\nactivate\nopen location "{url}"\nend')
        return subprocess.run(["osascript"], input=script, text=True, timeout=30, check=False,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    return bool(b.open(url))


async def open_url(url: str, env: Mapping[str, str]) -> bool:
    """Open a Jira URL built by the link resolver; True when a browser was launched."""
    if not is_resolver_url(url):
        raise JbenchError(ExitCode.INTERNAL, "internal", "refusing to open a non-Jira URL")
    return await asyncio.to_thread(_launch, url, env)
