import os
import sys

import pytest
from pydantic import ValidationError

from jbench.config import Config, config_path, identity_dir, load_config, save_config
from jbench.errors import ExitCode, JbenchError
from jbench.models import Identity

CLOUD = "00000000-0000-0000-0000-000000000001"
ACCT = "557058:00000000-0000-0000-0000-0000000000aa"


def make(**kw) -> Config:
    base = dict(site_host="example.atlassian.net", api_base=f"https://api.atlassian.com/ex/jira/{CLOUD}",
                token_type="scoped", email="user@example.com", cloud_id=CLOUD,
                account_id=ACCT, display_name="Example User")
    base.update(kw)
    return Config(**base)


def test_config_roundtrip():
    assert load_config() is None
    cfg = make(capabilities={"x": True})
    save_config(cfg)
    assert load_config() == cfg
    assert cfg.identity == Identity(site_host="example.atlassian.net", cloud_id=CLOUD,
                                    account_id=ACCT, display_name="Example User")
    assert cfg.token_env == "JBENCH_API_TOKEN" and cfg.links == "auto"
    if sys.platform != "win32":
        assert config_path().stat().st_mode & 0o777 == 0o600


def test_corrupt_config():
    p = config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("not = [valid")
    with pytest.raises(JbenchError) as e:
        load_config()
    assert e.value.code == ExitCode.USAGE and e.value.category == "config_invalid"
    assert "jbench init" in e.value.message
    p.write_text('site_host = "evil.com"\n')
    with pytest.raises(JbenchError) as e:
        load_config()
    assert e.value.category == "config_invalid"


@pytest.mark.parametrize("kw", [
    {"cloud_id": "../x"}, {"account_id": "../x"}, {"site_host": "evil.com"},
    {"cloud_id": "٠" * 8 + "-0000-0000-0000-000000000001"},
    {"cloud_id": CLOUD + "\n"}, {"account_id": ""},
])
def test_config_rejects_bad_ids(kw):
    with pytest.raises(ValidationError):
        make(**kw)


def test_identity_dir_colon_account():
    ident = make().identity
    d = identity_dir("cache", ident)
    assert ":" not in d.name and "_" in d.name and d.is_dir()
    other = make(account_id="557058:00000000-0000-0000-0000-0000000000bb").identity
    assert identity_dir("cache", other) != d
    assert identity_dir("data", ident) != d
    if sys.platform != "win32":
        assert d.stat().st_mode & 0o777 == 0o700


def test_identity_dir_rejects_unvalidated_identity():
    bad = Identity(site_host="example.atlassian.net", cloud_id="../x",
                   account_id=ACCT, display_name="x")
    with pytest.raises(JbenchError):
        identity_dir("cache", bad)


def test_config_never_contains_token():
    save_config(make())
    text = config_path().read_text()
    assert "token" in text  # token_type / token_env names only
    assert "secret-token-value" not in text
    assert "api_token" not in text.replace("JBENCH_API_TOKEN", "")


def test_api_base_must_match_trust():
    with pytest.raises(ValidationError):
        make(api_base="https://evil.example")
    save_config(make())
    p = config_path()
    p.write_text(p.read_text().replace("api.atlassian.com", "evil.example"))
    with pytest.raises(JbenchError) as e:
        load_config()
    assert e.value.code == ExitCode.USAGE and e.value.category == "config_invalid"


def test_classic_api_base_is_site():
    assert make(token_type="classic", api_base="https://example.atlassian.net").token_type == "classic"


@pytest.mark.parametrize("name", ["lower", "1ABC", "A B", "HOME\n", ""])
def test_token_env_rejected(name):
    with pytest.raises(ValidationError):
        make(token_env=name)


def test_token_env_re_public():
    from jbench.config import TOKEN_ENV_RE
    assert TOKEN_ENV_RE.fullmatch("JBENCH_API_TOKEN") and not TOKEN_ENV_RE.fullmatch("lower")
