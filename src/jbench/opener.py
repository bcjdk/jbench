"""Safe browser opening: never take over the terminal (SSH session, headless Linux, text browser)."""
import asyncio
import os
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
        return bool(b.open(url))
    except (webbrowser.Error, OSError):
        return False


async def open_url(url: str, env: Mapping[str, str]) -> bool:
    """Open a Jira URL built by the link resolver; True when a browser was launched."""
    if not is_resolver_url(url):
        raise JbenchError(ExitCode.INTERNAL, "internal", "refusing to open a non-Jira URL")
    return await asyncio.to_thread(_launch, url, env)
