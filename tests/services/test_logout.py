from pathlib import Path

import keyring
import platformdirs
import pytest

from jbench.actionlog import ActionLog
from jbench.cli.main import main
from jbench.config import config_path, identity_dir, save_config
from jbench.context import AppContext
from jbench.errors import ExitCode, JbenchError, NeedsInput
from jbench.executor import default_executor
from jbench.requests import LogoutRequest
from jbench.secrets import store_token
from tests.services.test_init import ScriptedUi
from tests.test_config import make


def _setup():
    cfg = make()
    save_config(cfg)
    store_token(cfg.identity, "synthetic-token-value")
    (identity_dir("cache", cfg.identity) / "board.json").write_text("{}")
    (identity_dir("data", cfg.identity) / "history").write_text("list\n")
    return cfg


def _token(cfg):
    return keyring.get_password("jbench", f"{cfg.cloud_id}:{cfg.account_id}")


async def _run(req, ui=None, env=None):
    ctx = AppContext(env=env or {})
    return await default_executor(ctx).run(req, ui or ScriptedUi(interactive=False))


async def test_logout_removes_token_keeps_files_and_logs_event():
    cfg = _setup()
    result = await _run(LogoutRequest())
    assert _token(cfg) is None
    assert config_path().exists()
    assert (identity_dir("cache", cfg.identity) / "board.json").exists()
    assert "jbench init" in result.text and "--purge" in result.text
    log = ActionLog(identity_dir("data", cfg.identity) / "actions.log").lines(10)
    assert any("identity" in ln and "logged_out" in ln for ln in log)


async def test_logout_warns_when_env_token_still_set():
    _setup()
    result = await _run(LogoutRequest(), env={"JBENCH_API_TOKEN": "x"})
    assert "JBENCH_API_TOKEN is still set" in result.text


async def test_logout_without_config_is_a_no_op():
    result = await _run(LogoutRequest())
    assert "not signed in" in result.text.lower()


async def test_purge_deletes_everything_after_confirmation():
    cfg = _setup()
    result = await _run(LogoutRequest(purge=True), ui=ScriptedUi(confirms=[True]))
    assert _token(cfg) is None
    for kind in ("config", "data", "cache"):
        assert not Path(getattr(platformdirs, f"user_{kind}_dir")("jbench")).exists()
    assert "Removed" in result.text


async def test_purge_declined_deletes_nothing():
    cfg = _setup()
    result = await _run(LogoutRequest(purge=True), ui=ScriptedUi(confirms=[False]))
    assert _token(cfg) == "synthetic-token-value" and config_path().exists()
    assert "Nothing" in result.text


async def test_purge_never_prompts_in_scripts():
    cfg = _setup()
    with pytest.raises(NeedsInput) as e:
        await _run(LogoutRequest(purge=True))
    assert "--yes" in e.value.message
    assert _token(cfg) == "synthetic-token-value" and config_path().exists()


async def test_purge_refuses_with_unresolved_ops_unless_forced():
    cfg = _setup()
    ActionLog(identity_dir("data", cfg.identity) / "actions.log").append(
        "0000000000000", "create", "sent", project="DEMO")
    with pytest.raises(JbenchError) as e:
        await _run(LogoutRequest(purge=True, yes=True))
    assert e.value.code == ExitCode.USAGE and e.value.category == "unresolved_ops"
    assert _token(cfg) == "synthetic-token-value" and config_path().exists()
    await _run(LogoutRequest(purge=True, yes=True, force=True))
    assert not config_path().exists()


async def test_purge_works_with_an_unreadable_config():
    config_path().parent.mkdir(parents=True, exist_ok=True)
    config_path().write_text("not = [valid")
    result = await _run(LogoutRequest(purge=True, yes=True))
    assert not config_path().exists()
    assert "no keychain token was removed" in result.text


def test_cli_logout_is_standalone_only_and_validates_flags(capsys):
    assert main(["logout", "--yes"], stdin_tty=False, stdout_tty=False) == ExitCode.USAGE
    assert "--purge" in capsys.readouterr().err


async def test_no_keychain_logout_and_purge_still_work():
    from keyring.backends.fail import Keyring as NoKeyring
    _setup_files_only = make()
    save_config(_setup_files_only)
    keyring.set_keyring(NoKeyring())
    result = await _run(LogoutRequest())
    assert "nothing was stored in a keychain" in result.text and "keychain tool" in result.text
    result = await _run(LogoutRequest(purge=True, yes=True))
    assert not config_path().exists()
    assert result.text.startswith("Removed all local jbench data") and "keychain tool" in result.text


async def test_purge_handles_shared_and_nested_folders(monkeypatch, tmp_path):
    root = tmp_path / "Local" / "jbench" / "jbench"  # Windows-style: cache nested in data
    dirs = {"config": root, "data": root, "cache": root / "Cache"}
    for kind, d in dirs.items():
        monkeypatch.setattr(platformdirs, f"user_{kind}_dir", lambda *a, _d=d, **kw: str(_d))
    _setup()
    await _run(LogoutRequest(purge=True, yes=True))
    assert not (tmp_path / "Local" / "jbench").exists()  # the empty appauthor parent goes too


async def test_purge_partial_failure_is_exit_9(monkeypatch):
    cfg = _setup()
    import shutil

    def boom(path, *a, **kw):
        raise OSError("busy")
    monkeypatch.setattr(shutil, "rmtree", boom)
    with pytest.raises(JbenchError) as e:
        await _run(LogoutRequest(purge=True, yes=True))
    assert e.value.code == ExitCode.PARTIAL and "token removed" in e.value.message
    assert _token(cfg) is None


async def test_logout_sanitizes_display_name():
    cfg = make(display_name="Evil\x1b]8;;https://x\x07Name")
    save_config(cfg)
    result = await _run(LogoutRequest())
    assert "\x1b" not in result.text and "\x07" not in result.text


def test_cli_purge_exit_codes(capsys):
    cfg = _setup()
    assert main(["logout", "--purge"], stdin_tty=False, stdout_tty=False) == ExitCode.NEEDS_INPUT
    ActionLog(identity_dir("data", cfg.identity) / "actions.log").append(
        "0000000000000", "create", "sent", project="DEMO")
    assert main(["logout", "--purge", "--yes"], stdin_tty=False, stdout_tty=False) == ExitCode.USAGE
    assert config_path().exists() and _token(cfg) == "synthetic-token-value"
