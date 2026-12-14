"""Safe browser opening: never take over the terminal (SSH session, headless Linux, text browser)."""
import asyncio
import os
import sys
import webbrowser
from collections.abc import Mapping

from ..errors import ExitCode, JbenchError
from ..links import is_resolver_url

TEXT_BROWSERS = {"lynx", "w3m", "links", "elinks", "www-browser"}


def _text_browser(entry: str) -> bool:
    words = entry.split()
    return bool(words) and os.path.basename(words[0]).removesuffix(".exe") in TEXT_BROWSERS


def browser_usable(env: Mapping[str, str], platform: str = sys.platform,
                   browser: object = None) -> bool:
    """False when opening would print nothing useful or hand the terminal to a text browser.
    May run `webbrowser.get()` (which can spawn processes): call it off the event loop."""
    if env.get("SSH_CONNECTION") or env.get("SSH_TTY"):
        return False
    if platform.startswith("linux") and not (env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")):
        return False
    if any(_text_browser(e) for e in env.get("BROWSER", "").split(os.pathsep)):
        return False
    if browser is None:
        try:
            browser = webbrowser.get()
        except webbrowser.Error:
            return False
    # Exactly GenericBrowser: console browsers (and BROWSER entries) run in the foreground
    # and wait; BackgroundBrowser (xdg-open etc.) is a subclass and is fine.
    return type(browser) is not webbrowser.GenericBrowser


def _launch(url: str, env: Mapping[str, str]) -> bool:
    if not browser_usable(env):
        return False
    try:
        return bool(webbrowser.open(url))
    except (webbrowser.Error, OSError):
        return False


async def open_url(url: str, env: Mapping[str, str]) -> bool:
    """Open a Jira URL built by the link resolver; True when a browser was launched."""
    if not is_resolver_url(url):
        raise JbenchError(ExitCode.INTERNAL, "internal", "refusing to open a non-Jira URL")
    return await asyncio.to_thread(_launch, url, env)
