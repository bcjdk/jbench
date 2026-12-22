import sys
import threading

import pytest
from pydantic import ValidationError

from jbench.config import (
    Config,
    config_path,
    identity_dir,
    load_config,
    save_config,
    update_config,
)
from jbench.errors import ExitCode, JbenchError
from jbench.filelock import exclusive
from jbench.models import Identity

CLOUD = "00000000-0000-0000-0000-000000000001"
ACCT = "557058:00000000-0000-0000-0000-0000000000aa"


def make(**kw) -> Config:
    base = {"site_host": "example.atlassian.net", "api_base": f"https://api.atlassian.com/ex/jira/{CLOUD}",
            "token_type": "scoped", "email": "user@example.com", "cloud_id": CLOUD,
            "account_id": ACCT, "display_name": "Example User"}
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


def test_nested_config_sections_roundtrip():
    cfg = make(cache={"enabled": False}, history={"enabled": False, "max_entries": 5},
               ui={"mode": "board", "console_height": 12, "compact": True},
               theme={"accent": "red"}, refresh_seconds=30, echo_commands=False)
    save_config(cfg)
    import tomllib
    raw = tomllib.loads(config_path().read_text())
    assert raw["cache"] == {"enabled": False} and raw["history"]["max_entries"] == 5
    assert raw["ui"]["mode"] == "board" and raw["theme"] == {"accent": "red"}
    assert load_config() == cfg


def test_old_config_without_sections_loads():
    cfg = make()
    assert cfg.cache.enabled and cfg.history.enabled and cfg.history.max_entries == 1000
    assert (cfg.ui.mode, cfg.ui.console_height, cfg.ui.compact) == ("split", 9, False)
    assert cfg.theme == {} and cfg.refresh_seconds == 60 and cfg.echo_commands is True


@pytest.mark.parametrize("kw", [{"refresh_seconds": 14}, {"refresh_seconds": 3601},
                                {"history": {"max_entries": 100001}}, {"history": {"max_entries": -1}},
                                {"ui": {"mode": "bogus"}}])
def test_config_section_bounds(kw):
    with pytest.raises(ValidationError):
        make(**kw)


def test_update_config_serializes_concurrent_writers():
    cfg = make()
    save_config(cfg)
    a_in, b_in, go = threading.Event(), threading.Event(), threading.Event()
    errors: list[Exception] = []

    def run(change):
        try:
            update_config(cfg, change)
        except Exception as e:  # noqa: BLE001 - surfaced by the assertions below
            errors.append(e)

    def change_a(c):
        a_in.set()
        assert go.wait(5)
        return c.model_copy(update={"ui": c.ui.model_copy(update={"compact": True})})

    def change_b(c):
        b_in.set()
        return c.model_copy(update={"capture": c.capture.model_copy(update={"inbox": "DEMO"})})

    ta = threading.Thread(target=run, args=(change_a,))
    tb = threading.Thread(target=run, args=(change_b,))
    ta.start()
    try:
        assert a_in.wait(5)
        tb.start()
        assert not b_in.wait(0.2), "B entered its change while A held the lock"
    finally:
        go.set()
        ta.join(5)
        if tb.is_alive() or tb.ident is not None:
            tb.join(5)
    assert not ta.is_alive() and not tb.is_alive() and not errors
    final = load_config()
    assert final.ui.compact is True and final.capture.inbox == "DEMO"


def test_save_config_takes_the_lock():
    cfg = make()
    save_config(cfg)
    held, release, done = threading.Event(), threading.Event(), threading.Event()

    def holder():
        with exclusive(config_path()):
            held.set()
            release.wait(5)

    th = threading.Thread(target=holder)
    th.start()
    assert held.wait(5)
    ts = threading.Thread(target=lambda: (save_config(cfg), done.set()))
    ts.start()
    try:
        assert not done.wait(0.2), "save_config wrote while the lock was held"
    finally:
        release.set()
        th.join(5)
        ts.join(5)
    assert done.is_set() and not th.is_alive() and not ts.is_alive()


def test_update_config_skips_other_account_under_lock():
    save_config(make())
    before = config_path().read_bytes()
    other = make(account_id="557058:00000000-0000-0000-0000-0000000000bb")
    assert update_config(other, lambda c: c) is None
    assert config_path().read_bytes() == before


def test_project_prefs_roundtrip_and_validation(tmp_path, monkeypatch):
    from jbench.config import ProjectPrefs, alias_name_problem

    assert make().projects == ProjectPrefs(pins=[], aliases={})
    cfg = make(projects={"pins": ["OPS", "WEB"], "aliases": {"front": "WEB"}})
    save_config(cfg)
    assert load_config().projects.pins == ["OPS", "WEB"]
    assert load_config().projects.aliases == {"front": "WEB"}
    for bad in ({"pins": ["ops"]}, {"pins": ["OPS", "OPS"]}, {"aliases": {"Front": "WEB"}},
                {"aliases": {"front": "web"}}, {"aliases": {"": "WEB"}},
                {"aliases": {"x" * 33: "WEB"}}, {"aliases": {"demo-1": "WEB"}}):
        with pytest.raises(ValidationError):
            make(projects=bad)
    assert alias_name_problem("front") is None
    assert alias_name_problem("a_b-c") is None
    assert alias_name_problem("Front") is None  # lower()-ed before the check
    assert "issue key" in alias_name_problem("demo-1")
    assert alias_name_problem("has space") is not None
    assert alias_name_problem("") is not None
