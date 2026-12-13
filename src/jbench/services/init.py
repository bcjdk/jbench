"""`jbench init` (design §8.1): trust the site before any credential is sent, verify the
identity before anything is saved, and commit keychain → config → log in that order."""
import asyncio
import os
from collections.abc import Awaitable, Mapping
from pathlib import Path

import httpx
import yaml

from ..actionlog import ActionLog, new_op_id
from ..config import (
    TOKEN_ENV_RE,
    Config,
    config_path,
    identity_dir,
    load_config,
    save_config,
)
from ..errors import Cancelled, ExitCode, JbenchError, NeedsInput
from ..jira.rest import RestJira
from ..models import Identity
from ..requests import InitRequest
from ..results import InitDone
from ..secrets import delete_token, store_token
from ..trust import api_base, normalize_site, preflight
from ..ui import Ui
from .workload import DONE_WINDOW, DONE_WINDOW_FALLBACK, board_jql

DEFAULT_TOKEN_ENV = "JBENCH_API_TOKEN"


def _import_error(msg: str) -> JbenchError:
    return JbenchError(ExitCode.USAGE, "unsupported_import", msg)


def _read_jira_cli(path: Path) -> tuple[str | None, str | None]:
    """Only `server` and `login` are used; tokens and *_cmd values are never read into config."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise JbenchError(ExitCode.USAGE, "import_failed", f"no jira-cli config at {path}") from None
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        raise JbenchError(ExitCode.USAGE, "import_failed", f"could not read jira-cli config at {path}") from None
    if not isinstance(data, dict):
        raise JbenchError(ExitCode.USAGE, "import_failed", f"unexpected jira-cli config format in {path}")
    if str(data.get("installation", "")).lower() == "local":
        raise _import_error("jira-cli config is for Jira Data Center/Server; only Jira Cloud is supported")
    if str(data.get("auth_type", "")).lower() == "bearer":
        raise _import_error("jira-cli bearer (PAT) auth is not supported; use an Atlassian API token")
    server, login = data.get("server"), data.get("login")
    return (server if isinstance(server, str) else None,
            login if isinstance(login, str) else None)


async def _ask[T](prompt: Awaitable[T], flag: str) -> T:
    """Name the flag that supplies this value when it cannot be prompted for."""
    try:
        return await prompt
    except NeedsInput as e:
        raise NeedsInput(f"{e.message} (use {flag})") from None


class InitService:
    def __init__(self, http_transport: httpx.AsyncBaseTransport | None = None,
                 env: Mapping[str, str] = os.environ, jira_cli_config: Path | None = None):
        self.transport = http_transport
        self.env = env
        self.jira_cli_config = jira_cli_config

    def _jira_cli_path(self) -> Path:
        return self.jira_cli_config or Path(
            self.env.get("JIRA_CONFIG_FILE") or Path.home() / ".config" / ".jira" / ".config.yml")

    async def run(self, req: InitRequest, ui: Ui) -> InitDone:
        try:
            previous = await asyncio.to_thread(load_config)
        except JbenchError:
            previous = None  # corrupt config: init is the documented fix

        site, email = req.site, req.email
        if req.import_jira_cli:
            server, login = await asyncio.to_thread(_read_jira_cli, self._jira_cli_path())
            site, email = site or server, email or login
        if req.token_env is not None and not TOKEN_ENV_RE.fullmatch(req.token_env):
            raise JbenchError(ExitCode.USAGE, "usage", "--token-env must be an environment variable name")
        if previous is not None and not req.yes and not await _ask(ui.confirm(
                f"Replace the existing configuration for {previous.display_name} on "
                f"{previous.site_host} (only after the new sign-in is verified)?"), "--yes"):
            raise Cancelled()

        # 1–3: Cloud only; trust the destination before any request, then unauthenticated preflight.
        if not site:
            site = await _ask(ui.ask_text("Jira Cloud site URL, e.g. https://<name>.atlassian.net "
                                          "(Jira Cloud only; Data Center is not yet supported)"),
                              "--site")
        host = normalize_site(site)
        async with httpx.AsyncClient(transport=self.transport, follow_redirects=False,
                                     timeout=20.0) as client:
            cloud_id = await preflight(host, client)

        # 4: credentials, held in memory only.
        if not email:
            email = await _ask(ui.ask_text("Atlassian account email"), "--email")
        email = email.strip()
        if req.scoped is None and ui.interactive:
            scoped = await ui.choose("API token type", [
                "classic (sent to the site)", "scoped (sent to api.atlassian.com)"]) == 1
        else:
            scoped = bool(req.scoped)
        token_type = "scoped" if scoped else "classic"
        if req.token_env is not None:
            token = self.env.get(req.token_env, "")
            if not token:
                raise NeedsInput(f"environment variable {req.token_env} is not set")
        else:
            token = await _ask(ui.ask_text("API token", secret=True), "--token-env")
        token = token.strip()
        if not email or not token:
            raise NeedsInput("email and API token are required")

        # 5: verify identity and probe capabilities (read-only).
        base = api_base(host, token_type, cloud_id)
        jira = RestJira(base, email, token, transport=self.transport)
        try:
            account_id, display_name = await jira.myself()
            done_window_field = True
            try:
                await jira.search(board_jql(False, [], DONE_WINDOW), max_results=1)
            except JbenchError as e:
                if not (e.code == ExitCode.REJECTED and "statusCategoryChangedDate" in e.message):
                    raise
                await jira.search(board_jql(False, [], DONE_WINDOW_FALLBACK), max_results=1)
                done_window_field = False
        finally:
            await jira.aclose()

        cfg = Config(site_host=host, api_base=base, token_type=token_type, email=email,
                     cloud_id=cloud_id, account_id=account_id, display_name=display_name,
                     token_env=req.token_env or DEFAULT_TOKEN_ENV,
                     capabilities={"done_window_field": done_window_field})
        identity = cfg.identity

        # 6: commit — keychain first; if it fails nothing is saved.
        if req.token_env is None:
            await asyncio.to_thread(store_token, identity, token)
        try:
            await asyncio.to_thread(save_config, cfg)
        except BaseException:
            if req.token_env is None and (previous is None or _key(previous.identity) != _key(identity)):
                try:  # don't leave an orphaned secret for an identity that was never configured
                    await asyncio.to_thread(delete_token, identity)
                except JbenchError:
                    pass
            raise

        warnings: list[str] = []
        notes: list[str] = []
        if req.token_env is None and (self.env.get(DEFAULT_TOKEN_ENV) or "").strip():
            warnings.append(f"{DEFAULT_TOKEN_ENV} is set; it takes precedence over the keychain "
                            "token just stored. Unset it to use the keychain.")
        if previous is not None and _key(previous.identity) != _key(identity) and ui.interactive:
            try:  # config is already committed: a cancelled answer means "keep it"
                remove = await ui.confirm(f"Remove the stored API token for the previous account "
                                          f"{previous.display_name} on {previous.site_host}?")
            except (Cancelled, NeedsInput):
                remove = False
            if remove:
                try:
                    await asyncio.to_thread(delete_token, previous.identity)
                except JbenchError as e:
                    warnings.append(f"could not remove the previous token: {e.message}")
            else:
                notes.append(f"The previous account's token ({previous.display_name} on "
                             f"{previous.site_host}) was kept in the keychain.")

        # 7: identity event; config stays committed if logging fails.
        def log() -> None:
            ActionLog(identity_dir("data", identity) / "actions.log").append(
                new_op_id(), "identity", "verified", account=account_id, site=host)

        try:
            await asyncio.to_thread(log)
        except (OSError, JbenchError):
            warnings.append("signed in, but the identity event could not be written to the action log")

        # 8
        notes.append("Board columns follow Jira status categories; per-project mapping can be "
                     f"edited in {config_path()}.")
        return InitDone(identity=identity, warnings=warnings, notes=notes)


def _key(identity: Identity) -> tuple[str, str]:
    return identity.cloud_id, identity.account_id
