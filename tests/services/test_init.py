import json
from pathlib import Path

import httpx
import keyring
import keyring.errors
import pytest
import respx
import yaml

from jbench.actionlog import ActionLog
from jbench.config import Config, config_path, identity_dir, load_config, save_config
from jbench.errors import ExitCode, JbenchError, NeedsInput
from jbench.requests import InitRequest
from jbench.services.init import InitService

SITE = "example.atlassian.net"
CLOUD = "00000000-0000-0000-0000-000000000001"
ACCOUNT = "557058:00000000-0000-0000-0000-0000000000aa"
GATEWAY = f"https://api.atlassian.com/ex/jira/{CLOUD}"
TOKEN = "synthetic-token-value"
FIX = Path(__file__).parent.parent / "fixtures"


class ScriptedUi:
    """Answers prompts from a script; records every prompt shown."""

    def __init__(self, interactive=True, texts=(), choices=(), confirms=()):
        self.interactive = interactive
        self.texts, self.choices, self.confirms = list(texts), list(choices), list(confirms)
        self.prompts: list[str] = []
        self.secret_prompts: list[str] = []

    def _check(self, prompt):
        self.prompts.append(prompt)
        if not self.interactive:
            raise NeedsInput(prompt)

    async def choose(self, title, options):
        self._check(title + " " + " ".join(options))
        return self.choices.pop(0)

    async def ask_text(self, prompt, secret=False):
        self._check(prompt)
        if secret:
            self.secret_prompts.append(prompt)
        return self.texts.pop(0)

    async def confirm(self, prompt):
        self._check(prompt)
        return self.confirms.pop(0)


def fixture(name):
    return json.loads((FIX / name).read_text())


def router(base=f"https://{SITE}", account=ACCOUNT, search_status=200, myself_status=200):
    r = respx.Router(assert_all_mocked=True)
    r.get(f"https://{SITE}/_edge/tenant_info").respond(200, json=fixture("tenant_info.json"))
    r.get(f"https://{SITE}/rest/api/3/serverInfo").respond(200, json=fixture("server_info.json"))
    me = {**fixture("myself.json"), "accountId": account}
    r.get(f"{base}/rest/api/3/myself").respond(myself_status, json=me)
    r.post(f"{base}/rest/api/3/search/jql", name="search").respond(
        search_status, json={"issues": [], "isLast": True})
    return r


def service(r, env=None, **kw):
    return InitService(http_transport=httpx.MockTransport(r.async_handler),
                       env={"JBENCH_TEST_TOKEN": TOKEN} if env is None else env, **kw)


def env_req(**kw):
    return InitRequest(**{"site": f"https://{SITE}", "email": "user@example.com",
                          "token_env": "JBENCH_TEST_TOKEN", "yes": True, **kw})


def previous_config():
    old = Config(site_host="example-b.atlassian.net", api_base="https://example-b.atlassian.net",
                 token_type="classic", email="old@example.com",
                 cloud_id="00000000-0000-0000-0000-000000000002",
                 account_id="557058:00000000-0000-0000-0000-0000000000bb", display_name="Old")
    save_config(old)
    keyring.set_password("jbench", f"{old.cloud_id}:{old.account_id}", "old-token")
    return old


async def test_init_noninteractive_classic():
    r = router()
    done = await service(r).run(env_req(), ScriptedUi(interactive=False))
    cfg = load_config()
    assert cfg.site_host == SITE and cfg.api_base == f"https://{SITE}"
    assert cfg.token_type == "classic" and cfg.token_env == "JBENCH_TEST_TOKEN"
    assert (cfg.cloud_id, cfg.account_id, cfg.display_name) == (CLOUD, ACCOUNT, "Example User")
    assert cfg.capabilities == {"done_window_field": True}
    assert done.identity == cfg.identity and done.warnings == []
    assert any("config.toml" in n and "status categor" in n for n in done.notes)
    assert keyring.get_password("jbench", f"{CLOUD}:{ACCOUNT}") is None  # env mode: no keychain
    assert TOKEN not in config_path().read_text()
    assert r["search"].calls[0].request.headers["authorization"].startswith("Basic ")


async def test_init_scoped_uses_gateway():
    r = router(base=GATEWAY)
    await service(r).run(env_req(scoped=True), ScriptedUi(interactive=False))
    cfg = load_config()
    assert cfg.token_type == "scoped" and cfg.api_base == GATEWAY
    for call in r.calls:  # the site itself never sees credentials
        if call.request.url.host == SITE:
            assert "authorization" not in call.request.headers


async def test_init_refuses_untrusted_host_with_zero_requests():
    r = router()
    for site in ("https://jira.example.com", "http://example.atlassian.net"):
        with pytest.raises(JbenchError) as e:
            await service(r).run(env_req(site=site), ScriptedUi(interactive=False))
        assert e.value.category in ("untrusted_host", "insecure_url")
    assert len(r.calls) == 0
    assert not config_path().exists()


async def test_init_failed_verify_keeps_previous_config():
    old = previous_config()
    before = config_path().read_bytes()
    r = router(myself_status=401)
    ui = ScriptedUi(texts=["user@example.com", TOKEN], choices=[0], confirms=[True])
    with pytest.raises(JbenchError) as e:
        await service(r, env={}).run(InitRequest(site=SITE, yes=True), ui)
    assert e.value.code == ExitCode.AUTH
    assert config_path().read_bytes() == before
    assert keyring.get_password("jbench", f"{old.cloud_id}:{old.account_id}") == "old-token"
    assert keyring.get_password("jbench", f"{CLOUD}:{ACCOUNT}") is None


async def test_init_probe_failure_saves_nothing():
    r = router(search_status=403)
    ui = ScriptedUi(texts=["user@example.com", TOKEN], choices=[0])
    with pytest.raises(JbenchError) as e:
        await service(r, env={}).run(InitRequest(site=SITE), ui)
    assert e.value.code == ExitCode.PERMISSION
    assert not config_path().exists()
    assert keyring.get_password("jbench", f"{CLOUD}:{ACCOUNT}") is None


async def test_init_probe_falls_back_when_done_window_field_rejected():
    r = router()
    r.routes["search"].side_effect = [
        httpx.Response(400, json={"errorMessages": ["Field 'statusCategoryChangedDate' does not exist"]}),
        httpx.Response(200, json={"issues": [], "isLast": True})]
    await service(r).run(env_req(), ScriptedUi(interactive=False))
    assert load_config().capabilities == {"done_window_field": False}
    assert "resolutiondate" in json.loads(r["search"].calls[1].request.content)["jql"]


async def test_init_keychain_unavailable_at_commit(monkeypatch):
    def broken(*a):
        raise keyring.errors.KeyringError("backend details")

    monkeypatch.setattr(keyring, "set_password", broken)
    ui = ScriptedUi(texts=["user@example.com", TOKEN], choices=[0])
    with pytest.raises(JbenchError) as e:
        await service(router(), env={}).run(InitRequest(site=SITE), ui)
    assert (e.value.code, e.value.category) == (ExitCode.AUTH, "keychain_unavailable")
    assert not config_path().exists()


async def test_init_keychain_mode_stores_token_and_hides_prompt():
    ui = ScriptedUi(texts=["user@example.com", TOKEN], choices=[1])
    await service(router(base=GATEWAY), env={}).run(InitRequest(site=SITE), ui)
    assert keyring.get_password("jbench", f"{CLOUD}:{ACCOUNT}") == TOKEN
    assert load_config().token_env == "JBENCH_API_TOKEN"
    assert len(ui.secret_prompts) == 1 and "token" in ui.secret_prompts[0].lower()
    assert TOKEN not in config_path().read_text()


@pytest.mark.parametrize("req", [
    InitRequest(email="user@example.com", token_env="JBENCH_TEST_TOKEN"),  # no site
    InitRequest(site=SITE, token_env="JBENCH_TEST_TOKEN"),  # no email
    InitRequest(site=SITE, email="user@example.com"),  # no token source
    InitRequest(site=SITE, email="user@example.com", token_env="UNSET_VAR"),  # empty env var
])
async def test_init_missing_values_noninteractive_exit3(req):
    with pytest.raises(JbenchError) as e:
        await service(router()).run(req, ScriptedUi(interactive=False))
    assert e.value.code == ExitCode.NEEDS_INPUT
    assert not config_path().exists()


def jira_cli_yml(tmp_path, **extra):
    p = tmp_path / "jira-cli.yml"
    lines = {"server": f"https://{SITE}", "login": "user@example.com", "installation": "Cloud",
             "auth_type": "basic", "api_token": "IMPORTED-SECRET-TOKEN",
             "password_cmd": "echo IMPORTED-SECRET-CMD", "project": {"key": "SYNTH"}, **extra}
    p.write_text(yaml.safe_dump(lines))
    return p


async def test_import_jira_cli_reads_only_server_login(tmp_path):
    p = jira_cli_yml(tmp_path)
    ui = ScriptedUi(interactive=False)
    await service(router(), jira_cli_config=p).run(
        InitRequest(import_jira_cli=True, token_env="JBENCH_TEST_TOKEN"), ui)
    cfg = load_config()
    assert cfg.site_host == SITE and cfg.email == "user@example.com"
    text = config_path().read_text()
    assert "IMPORTED-SECRET" not in text and "SYNTH" not in text
    assert not any("IMPORTED-SECRET" in v for v in keyring.get_keyring()._d.values())


async def test_import_uses_jira_config_file_env(tmp_path):
    p = jira_cli_yml(tmp_path)
    await service(router(), env={"JBENCH_TEST_TOKEN": TOKEN, "JIRA_CONFIG_FILE": str(p)}).run(
        InitRequest(import_jira_cli=True, token_env="JBENCH_TEST_TOKEN"), ScriptedUi(interactive=False))
    assert load_config().site_host == SITE


@pytest.mark.parametrize("extra", [{"installation": "Local"}, {"auth_type": "bearer"}])
async def test_import_rejects_local_installation(tmp_path, extra):
    r = router()
    with pytest.raises(JbenchError) as e:
        await service(r, jira_cli_config=jira_cli_yml(tmp_path, **extra)).run(
            InitRequest(import_jira_cli=True, token_env="JBENCH_TEST_TOKEN"), ScriptedUi(interactive=False))
    assert (e.value.code, e.value.category) == (ExitCode.USAGE, "unsupported_import")
    assert len(r.calls) == 0


async def test_init_never_asks_for_project():
    previous_config()
    ui = ScriptedUi(texts=[SITE, "user@example.com", TOKEN], choices=[0], confirms=[True, False])
    await service(router(), env={}).run(InitRequest(), ui)
    assert ui.prompts and not any("project" in p.lower() for p in ui.prompts)
    assert any("cloud" in p.lower() for p in ui.prompts)  # Jira Cloud-only notice up front


async def test_init_identity_change_offers_old_token_delete():
    old = previous_config()
    ui = ScriptedUi(texts=["user@example.com", TOKEN], choices=[0], confirms=[True, True])
    await service(router(), env={}).run(InitRequest(site=SITE), ui)
    assert keyring.get_password("jbench", f"{old.cloud_id}:{old.account_id}") is None
    assert keyring.get_password("jbench", f"{CLOUD}:{ACCOUNT}") == TOKEN


async def test_init_identity_change_noninteractive_keeps_old_token():
    old = previous_config()
    await service(router()).run(env_req(), ScriptedUi(interactive=False))
    assert keyring.get_password("jbench", f"{old.cloud_id}:{old.account_id}") == "old-token"
    assert load_config().site_host == SITE


async def test_init_replacing_config_noninteractive_requires_yes():
    previous_config()
    before = config_path().read_bytes()
    r = router()
    with pytest.raises(JbenchError) as e:
        await service(r).run(env_req(yes=False), ScriptedUi(interactive=False))
    assert e.value.code == ExitCode.NEEDS_INPUT
    assert config_path().read_bytes() == before and len(r.calls) == 0


async def test_init_logs_identity_event():
    done = await service(router()).run(env_req(), ScriptedUi(interactive=False))
    lines = ActionLog(identity_dir("data", done.identity) / "actions.log").lines(10)
    assert len(lines) == 1
    d = ActionLog.parse(lines[0])
    assert (d["action"], d["state"], d["account"], d["site"]) == ("identity", "verified", ACCOUNT, SITE)
    assert TOKEN not in lines[0]


async def test_init_log_failure_is_warning(monkeypatch):
    def boom(*a, **kw):
        raise OSError("disk full")

    monkeypatch.setattr(ActionLog, "append", boom)
    done = await service(router()).run(env_req(), ScriptedUi(interactive=False))
    assert done.warnings and "action log" in done.warnings[0]
    assert load_config().account_id == ACCOUNT


async def test_init_colon_account_id():
    done = await service(router()).run(env_req(), ScriptedUi(interactive=False))
    assert done.identity.account_id == ACCOUNT and ":" in ACCOUNT
    d = identity_dir("data", done.identity)
    assert d.name == f"{CLOUD}-{ACCOUNT.replace(':', '_')}" and (d / "actions.log").exists()


async def test_init_corrupt_previous_config_is_replaced():
    config_path().parent.mkdir(parents=True, exist_ok=True)
    config_path().write_text("not = [valid")
    await service(router()).run(env_req(), ScriptedUi(interactive=False))
    assert load_config().account_id == ACCOUNT


def test_init_cli_parses_to_request():
    from jbench.cli.commands import parse_line
    p = parse_line(["init", "--site", SITE, "--email", "user@example.com", "--token-env",
                    "JBENCH_API_TOKEN", "--scoped", "--yes", "--import-jira-cli"])
    assert p.request == InitRequest(site=SITE, email="user@example.com", token_env="JBENCH_API_TOKEN",
                                    scoped=True, yes=True, import_jira_cli=True)
    assert parse_line(["init"]).request == InitRequest()


def test_init_registered_in_executor():
    from jbench.context import AppContext
    from jbench.executor import default_executor
    assert InitRequest in default_executor(AppContext())._handlers



async def test_init_config_write_failure_removes_new_token(monkeypatch):
    old = previous_config()
    before = config_path().read_bytes()

    def fail(cfg):
        raise OSError("disk full")

    monkeypatch.setattr("jbench.services.init.save_config", fail)
    ui = ScriptedUi(texts=["user@example.com", TOKEN], choices=[0])
    with pytest.raises(OSError):
        await service(router(), env={}).run(InitRequest(site=SITE, yes=True), ui)
    assert config_path().read_bytes() == before
    assert keyring.get_password("jbench", f"{CLOUD}:{ACCOUNT}") is None
    assert keyring.get_password("jbench", f"{old.cloud_id}:{old.account_id}") == "old-token"


async def test_init_env_token_newline_roundtrips_to_get_token():
    from jbench.secrets import get_token
    env = {"JBENCH_TEST_TOKEN": TOKEN + "\n"}
    r = router()
    await service(r, env=env).run(env_req(), ScriptedUi(interactive=False))
    assert get_token(load_config(), env=env) == TOKEN
    sent = r["search"].calls[0].request.headers["authorization"]
    import base64
    assert base64.b64decode(sent.split()[1]).decode() == f"user@example.com:{TOKEN}"


async def test_init_cancel_at_old_token_confirm_keeps_commit():
    from jbench.errors import Cancelled

    class CancelOnSecondConfirm(ScriptedUi):
        async def confirm(self, prompt):
            if "Remove" in prompt:
                self.prompts.append(prompt)
                raise Cancelled()
            return await super().confirm(prompt)

    old = previous_config()
    ui = CancelOnSecondConfirm(texts=["user@example.com", TOKEN], choices=[0], confirms=[True])
    done = await service(router(), env={}).run(InitRequest(site=SITE), ui)
    assert load_config().account_id == ACCOUNT and done.identity.account_id == ACCOUNT
    assert keyring.get_password("jbench", f"{old.cloud_id}:{old.account_id}") == "old-token"
    assert any("previous" in n and "kept" in n for n in done.notes)
    lines = ActionLog(identity_dir("data", done.identity) / "actions.log").lines(10)
    assert ActionLog.parse(lines[0])["action"] == "identity"


async def test_init_handler_resets_context_even_on_failure(monkeypatch):
    from jbench.context import AppContext
    from jbench.executor import default_executor
    from jbench.services.init import InitService as Svc

    async def boom(self, req, ui):
        raise JbenchError(ExitCode.AUTH, "auth_failed", "x")

    monkeypatch.setattr(Svc, "run", boom)
    ctx = AppContext(config_loader=lambda: None)
    calls = []

    async def reset():
        calls.append(1)

    monkeypatch.setattr(ctx, "reset", reset)
    with pytest.raises(JbenchError):
        await default_executor(ctx).run(InitRequest(), ScriptedUi(interactive=False))
    assert calls == [1]


async def test_init_keychain_mode_warns_when_env_token_set():
    ui = ScriptedUi(texts=["user@example.com", TOKEN], choices=[1])
    done = await service(router(base=GATEWAY), env={"JBENCH_API_TOKEN": "x"}).run(
        InitRequest(site=SITE), ui)
    assert any("JBENCH_API_TOKEN" in w and "precedence" in w for w in done.warnings)


@pytest.mark.parametrize("req,flag", [
    (InitRequest(email="user@example.com", token_env="JBENCH_TEST_TOKEN"), "--site"),
    (InitRequest(site=SITE, token_env="JBENCH_TEST_TOKEN"), "--email"),
    (InitRequest(site=SITE, email="user@example.com"), "--token-env"),
])
async def test_init_needs_input_names_flag(req, flag):
    with pytest.raises(NeedsInput) as e:
        await service(router()).run(req, ScriptedUi(interactive=False))
    assert flag in e.value.message


async def test_init_replace_needs_input_names_yes():
    previous_config()
    with pytest.raises(NeedsInput) as e:
        await service(router()).run(env_req(yes=False), ScriptedUi(interactive=False))
    assert "--yes" in e.value.message
