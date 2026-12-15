"""`jbench logout`: remove the stored API token; with --purge, every local jbench file too."""
import asyncio
import contextlib
import shutil
from pathlib import Path

import platformdirs

from ..actionlog import ActionLog, new_op_id
from ..config import Config, identity_dir
from ..context import AppContext
from ..errors import ExitCode, JbenchError, NeedsInput
from ..links import sanitize
from ..requests import LogoutRequest
from ..results import Message
from ..secrets import delete_token
from ..ui import Ui

DEFAULT_TOKEN_ENV = "JBENCH_API_TOKEN"


def jbench_dirs() -> list[Path]:
    """Config, data and cache roots (one folder on macOS; nested on Windows)."""
    return sorted({Path(getattr(platformdirs, f"user_{k}_dir")("jbench"))
                   for k in ("config", "data", "cache")})


def _unresolved() -> int:
    data = Path(platformdirs.user_data_dir("jbench"))
    return sum(len(ActionLog(p).unresolved_ops()) for p in data.glob("*/actions.log"))


def _remove_all() -> list[str]:
    failed = []
    for d in jbench_dirs():
        try:
            shutil.rmtree(d)  # refuses a symlinked root (OSError) rather than following it
        except FileNotFoundError:
            pass  # absent, or already removed with its parent
        except OSError:
            failed.append(str(d))
            continue
        if d.parent.name == "jbench":  # Windows: %LOCALAPPDATA%\jbench\jbench; drop the empty parent
            with contextlib.suppress(OSError):
                d.parent.rmdir()
    return failed


NO_KEYCHAIN = ("note: the OS keychain could not be reached, so no stored token was removed; "
               "if one is stored, delete the `jbench` entry with your keychain tool")


async def _delete_token(cfg: Config) -> bool:
    """True when the keychain answered (the token is gone or was never there). No keychain
    (headless Linux, containers, CI) is not an error: those setups use the env variable."""
    try:
        await asyncio.to_thread(delete_token, cfg.identity)
        return True
    except JbenchError:
        return False


async def logout(req: LogoutRequest, ctx: AppContext, ui: Ui) -> Message:
    try:
        cfg = ctx.config_or_none()
    except JbenchError:  # unreadable config: --purge can still remove it
        if not req.purge:
            raise
        cfg = None
    env_var = cfg.token_env if cfg else DEFAULT_TOKEN_ENV
    notes = []
    if (ctx.env.get(env_var) or "").strip():
        notes.append(f"warning: {env_var} is still set in your environment and jbench would "
                     "keep using it; remove it from your shell profile.")

    if not req.purge:
        if cfg is None:
            return Message(text="\n".join(["Not signed in: jbench has no configuration.", *notes]))
        if not await _delete_token(cfg):
            notes.append(NO_KEYCHAIN)

        def log() -> None:
            ActionLog(identity_dir("data", cfg.identity) / "actions.log").append(
                new_op_id(), "identity", "logged_out", account=cfg.account_id, site=cfg.site_host)
        try:
            await asyncio.to_thread(log)
        except (OSError, JbenchError):
            notes.append("warning: the sign-out could not be written to the action log")
        who = sanitize(f"{cfg.display_name} on {cfg.site_host}")
        done = "the API token was removed from the keychain" if NO_KEYCHAIN not in notes else \
            "nothing was stored in a keychain"
        return Message(text="\n".join([
            f"Signed out ({who}): {done}.",
            ("Settings, console history, the saved board and the action log are kept; "
             "`jbench logout --purge` removes them. Run `jbench init` to sign in again."), *notes]))

    n = await asyncio.to_thread(_unresolved)
    if n and not req.force:
        raise JbenchError(ExitCode.USAGE, "unresolved_ops",
                          f"{n} unresolved operation{'' if n == 1 else 's'} in the action log; "
                          "check them in Jira first (`jbench log`), or use --force")
    dirs = jbench_dirs()
    if not req.yes:
        try:
            ok = await ui.confirm("Quit any open jbench workspace first. Remove the API token and "
                                  f"delete all local jbench data ({', '.join(map(str, dirs))})?")
        except NeedsInput:
            raise NeedsInput("`logout --purge` deletes local files; pass --yes to confirm "
                             "without a prompt") from None
        if not ok:
            return Message(text="Nothing was deleted.")
    token_gone = cfg is not None and await _delete_token(cfg)
    if cfg is not None and not token_gone:
        notes.append(NO_KEYCHAIN)
    failed = await asyncio.to_thread(_remove_all)
    if failed:
        raise JbenchError(ExitCode.PARTIAL, "partial",
                          f"{'token removed, but ' if token_gone else ''}could not delete: "
                          f"{', '.join(failed)}")
    if cfg is None:  # unreadable or missing config: the keychain entry's account is unknown
        notes.append("note: no readable configuration, so no keychain token was removed; delete "
                     "any `jbench` entry with your OS keychain tool")
    head = "Removed the API token and all" if token_gone else "Removed all"
    return Message(text="\n".join([
        f"{head} local jbench data:", *[f"  {d}" for d in dirs], *notes]))
