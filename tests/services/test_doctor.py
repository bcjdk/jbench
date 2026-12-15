
import keyring
import keyring.backend
import keyring.errors

from jbench.actionlog import ActionLog
from jbench.cli.main import main
from jbench.config import Config
from jbench.context import AppContext
from jbench.errors import ExitCode, JbenchError
from jbench.jira.fake import FakeJira
from jbench.services import verify_identity
from jbench.services.doctor import DoctorService
from tests.helpers import DEMO, ME, OTHER

SITE = "example.atlassian.net"
CLOUD = "00000000-0000-0000-0000-000000000001"
TOKEN = "synthetic-secret-token-xyz"


def cfg():
    return Config(site_host=SITE, api_base=f"https://{SITE}", token_type="classic",
                  email="user@example.com", cloud_id=CLOUD, account_id=ME,
                  display_name="Example User", token_env="JBENCH_TEST_TOKEN",
                  capabilities={"done_window_field": True})


def make_ctx(account=ME, config=None, env=None):
    fake = FakeJira([], [DEMO], account_id=account)
    ctx = AppContext.for_tests(fake, config or cfg())
    ctx.env = {"JBENCH_TEST_TOKEN": TOKEN} if env is None else env
    return ctx


def factory(**kw):
    return lambda: make_ctx(**kw)


async def test_verify_identity_mismatch_logs_and_raises(tmp_path):
    import pytest
    log = ActionLog(tmp_path / "a.log")
    f = FakeJira([], [DEMO], account_id=OTHER)
    with pytest.raises(JbenchError) as e:
        await verify_identity(f, cfg(), log)
    assert e.value.code == ExitCode.AUTH and e.value.category == "identity_mismatch"
    assert str(e.value) == "token belongs to a different account — run `jbench init`"
    line = " ".join(log.lines(10))
    assert "identity" in line and "mismatch" in line and ME in line and OTHER in line


async def test_doctor_all_ok():
    ctx = make_ctx()
    r = await DoctorService(ctx).run()
    assert r.exit_code == ExitCode.OK and all(c.ok for c in r.checks)
    names = [c.name for c in r.checks]
    assert names == ["config", "token", "connectivity", "capabilities", "links", "files"]
    assert "env:JBENCH_TEST_TOKEN" in r.checks[1].detail


async def test_doctor_identity_mismatch_exit4():
    r = await DoctorService(make_ctx(account=OTHER)).run()
    assert r.exit_code == ExitCode.AUTH
    assert [c.ok for c in r.checks][:2] == [True, True] and not r.checks[2].ok
    assert r.checks[3].detail.startswith("skipped") and r.checks[3].code is None


def test_doctor_never_prints_token(capsys):
    assert main(["doctor"], factory()) == 0
    out = capsys.readouterr().out
    assert TOKEN not in out and "env:JBENCH_TEST_TOKEN" in out
    assert main(["doctor", "--json"], factory()) == 0
    assert TOKEN not in capsys.readouterr().out


def test_doctor_no_config_exit2(capsys):
    def f():
        return AppContext.for_tests(FakeJira([], [DEMO]), None)

    assert main(["doctor"], f) == 2
    assert "jbench init" in capsys.readouterr().out


class BrokenKeyring(keyring.backend.KeyringBackend):
    priority = 100  # type: ignore[assignment]

    def get_password(self, service, username):
        raise keyring.errors.KeyringError("boom")

    def set_password(self, *a):
        raise keyring.errors.KeyringError("boom")

    def delete_password(self, *a):
        raise keyring.errors.KeyringError("boom")


def test_doctor_keychain_unavailable_exit4(capsys):
    keyring.set_keyring(BrokenKeyring())
    assert main(["doctor"], factory(env={})) == 4
    out = capsys.readouterr().out
    assert "keychain" in out and "boom" not in out


def _corrupt():
    from jbench.config import config_path
    p = config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("not = [valid")
    return p


def test_doctor_invalid_config_prints_report_exit2(capsys):
    p = _corrupt()
    assert main(["doctor"], AppContext) == 2
    out = capsys.readouterr().out
    assert "config" in out and str(p) in out and "✗" in out


def test_other_command_invalid_config_still_errors(capsys):
    _corrupt()
    assert main(["list"], AppContext) == 2
    assert "invalid" in capsys.readouterr().err


def test_doctor_csv_is_usage_error(capsys):
    assert main(["doctor", "--csv"], factory()) == 2


async def test_doctor_oserror_is_failed_check(monkeypatch):
    def denied(*a, **kw):
        raise PermissionError("permission denied: data dir")

    monkeypatch.setattr("jbench.services.doctor.identity_dir", denied)
    r = await DoctorService(make_ctx()).run()
    files = r.checks[-1]
    assert files.name == "files" and not files.ok and "permission denied" in files.detail
    assert r.exit_code == ExitCode.INTERNAL


async def test_doctor_clears_create_properties_for_reprobe():
    from jbench.config import load_config, save_config
    c = cfg().model_copy(update={"capabilities": {"done_window_field": True, "create_properties": False}})
    save_config(c)
    ctx = make_ctx(config=c)
    r = await DoctorService(ctx).run()
    assert r.exit_code == ExitCode.OK
    assert "create_properties" not in ctx.require_config().capabilities
    assert load_config().capabilities == {"done_window_field": True}
    assert "re-probed" in r.checks[3].detail
