"""`jbench logout`: remove the stored API token; with --purge, every local jbench file too."""
import asyncio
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
            shutil.rmtree(d)
        except FileNotFoundError:
            pass  # absent, or already removed with its parent
        except OSError:
            failed.append(str(d))
    return failed


async def _delete_token(cfg: Config) -> None:
    try:
        await asyncio.to_thread(delete_token, cfg.identity)
    except JbenchError:
        raise JbenchError(ExitCode.AUTH, "keychain_unavailable",
                          "could not reach the OS keychain to remove the API token; "
                          "nothing was deleted") from None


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
        await _delete_token(cfg)

        def log() -> None:
            ActionLog(identity_dir("data", cfg.identity) / "actions.log").append(
                new_op_id(), "identity", "logged_out", account=cfg.account_id, site=cfg.site_host)
        try:
            await asyncio.to_thread(log)
        except (OSError, JbenchError):
            notes.append("warning: the sign-out could not be written to the action log")
        who = sanitize(f"{cfg.display_name} on {cfg.site_host}")
        return Message(text="\n".join([
            f"Signed out ({who}): the API token was removed from the keychain.",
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
            ok = await ui.confirm("Remove the API token and delete all local jbench data "
                                  f"({', '.join(map(str, dirs))})?")
        except NeedsInput:
            raise NeedsInput("`logout --purge` deletes local files; pass --yes to confirm "
                             "without a prompt") from None
        if not ok:
            return Message(text="Nothing was deleted.")
    if cfg is not None:
        await _delete_token(cfg)
    failed = await asyncio.to_thread(_remove_all)
    if failed:
        raise JbenchError(ExitCode.PARTIAL, "partial",
                          f"token removed, but could not delete: {', '.join(failed)}")
    if cfg is None:  # unreadable or missing config: the keychain entry's account is unknown
        notes.append("note: no readable configuration, so no keychain token was removed; delete "
                     "any `jbench` entry with your OS keychain tool")
    head = "Removed the API token and all" if cfg else "Removed all"
    return Message(text="\n".join([
        f"{head} local jbench data:", *[f"  {d}" for d in dirs], *notes]))
