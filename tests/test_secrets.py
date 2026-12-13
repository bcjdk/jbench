import keyring
import keyring.errors
import pytest

from jbench.errors import ExitCode, JbenchError
from jbench.secrets import delete_token, get_token, store_token
from tests.test_config import make


def test_token_env_wins():
    cfg = make()
    store_token(cfg.identity, "from-keychain")
    assert get_token(cfg, env={"JBENCH_API_TOKEN": "from-env"}) == "from-env"


def test_token_from_keychain():
    cfg = make()
    store_token(cfg.identity, "tok")
    assert keyring.get_password("jbench", f"{cfg.cloud_id}:{cfg.account_id}") == "tok"
    assert get_token(cfg, env={}) == "tok"
    delete_token(cfg.identity)
    with pytest.raises(JbenchError) as e:
        get_token(cfg, env={})
    assert e.value.code == ExitCode.AUTH and e.value.category == "no_token"


class Broken(keyring.backend.KeyringBackend):
    priority = 1  # type: ignore[assignment]

    def get_password(self, s, u):
        raise keyring.errors.NoKeyringError("secret-token-value leaked?")

    def set_password(self, s, u, p):
        raise keyring.errors.NoKeyringError("secret-token-value leaked?")

    def delete_password(self, s, u):
        raise keyring.errors.NoKeyringError("secret-token-value leaked?")


def test_keychain_unavailable():
    keyring.set_keyring(Broken())
    cfg = make()
    for call in (lambda: get_token(cfg, env={}),
                 lambda: store_token(cfg.identity, "t"),
                 lambda: delete_token(cfg.identity)):
        with pytest.raises(JbenchError) as e:
            call()
        assert e.value.code == ExitCode.AUTH and e.value.category == "keychain_unavailable"
        assert "JBENCH_API_TOKEN" in e.value.message
        assert "leaked" not in e.value.message


def test_env_token_whitespace_stripped():
    cfg = make()
    assert get_token(cfg, env={"JBENCH_API_TOKEN": "  tok\n"}) == "tok"


def test_env_token_all_whitespace_is_unset():
    cfg = make()
    store_token(cfg.identity, "from-keychain")
    assert get_token(cfg, env={"JBENCH_API_TOKEN": " \n"}) == "from-keychain"
    delete_token(cfg.identity)
    with pytest.raises(JbenchError) as e:
        get_token(cfg, env={"JBENCH_API_TOKEN": "\t"})
    assert e.value.category == "no_token"
