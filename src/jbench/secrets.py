import os
from collections.abc import Callable, Mapping
from typing import TypeVar

import keyring
import keyring.errors

from .config import Config
from .errors import ExitCode, JbenchError
from .models import Identity

SERVICE = "jbench"
T = TypeVar("T")


def _account(identity: Identity | Config) -> str:
    return f"{identity.cloud_id}:{identity.account_id}"


def _keychain(op: Callable[[], T]) -> T:
    try:
        return op()
    except keyring.errors.KeyringError:  # never echo the backend's message
        raise JbenchError(ExitCode.AUTH, "keychain_unavailable",
                          "OS keychain unavailable; set JBENCH_API_TOKEN instead") from None


def get_token(cfg: Config, env: Mapping[str, str] = os.environ) -> str:
    token = (env.get(cfg.token_env) or "").strip()  # init verifies the stripped value
    if not token:
        token = _keychain(lambda: keyring.get_password(SERVICE, _account(cfg)))
    if not token:
        raise JbenchError(ExitCode.AUTH, "no_token",
                          f"no API token: set {cfg.token_env} or run `jbench init`")
    return token


def store_token(identity: Identity, token: str) -> None:
    _keychain(lambda: keyring.set_password(SERVICE, _account(identity), token))


def delete_token(identity: Identity) -> None:
    def op() -> None:
        try:
            keyring.delete_password(SERVICE, _account(identity))
        except keyring.errors.PasswordDeleteError:
            pass  # already absent: delete is idempotent

    _keychain(op)
