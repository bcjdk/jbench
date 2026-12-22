"""Slice 1 acceptance (AC1-AC3) through `main()` with the real default AppContext; HTTP via respx.

AC1 host refusal and redirect refusal are covered by (re-run with this suite):
  tests/services/test_init.py::test_init_refuses_untrusted_host_with_zero_requests
  tests/jira/test_rest_client.py::test_redirect_not_followed
"""
import asyncio
import copy
import json
import re
from collections import Counter
from pathlib import Path

import respx

from jbench.cli.main import main
from jbench.config import ProjectPrefs, config_path, identity_dir, load_config
from jbench.requests import InitRequest
from jbench.services.init import InitService
from tests.helpers import ME, OTHER, ScriptedUi

FIX = Path(__file__).parent.parent / "fixtures"
CLOUD_A = "00000000-0000-0000-0000-000000000001"
CLOUD_B = "00000000-0000-0000-0000-000000000002"
TOKEN = "synthetic-token-value"
OSC8 = re.compile(r"\x1b\]8;;([^\x1b]+)\x1b\\")  # opening sequences only


def fx(name):
    return json.loads((FIX / name).read_text())


def search_body():
    a = fx("search_page1.json")["issues"][0]
    b = copy.deepcopy(fx("search_page2.json")["issues"][0])
    b["key"], b["id"] = "OPS-10", "10010"
    b["fields"]["project"].update(id="10001", key="OPS", name="Operations")
    return {"issues": [a, b], "isLast": True}


def routes(r, site, cloud, account):
    base = f"https://{site}"
    r.get(f"{base}/_edge/tenant_info").respond(200, json={"cloudId": cloud})
    r.get(f"{base}/rest/api/3/serverInfo").respond(
        200, json={**fx("server_info.json"), "baseUrl": base})
    r.get(f"{base}/rest/api/3/myself").respond(
        200, json={**fx("myself.json"), "accountId": account})
    r.post(f"{base}/rest/api/3/search/jql").respond(200, json=search_body())
    return r


async def _init(site, cloud, account):
    with respx.mock(assert_all_mocked=True) as r:
        routes(r, site, cloud, account)
        await InitService(http_transport=None, env={"JBENCH_TEST_TOKEN": TOKEN}).run(
            InitRequest(site=f"https://{site}", email="user@example.com",
                        token_env="JBENCH_TEST_TOKEN", yes=True), ScriptedUi(interactive=False))


def do_init(*a):
    asyncio.run(_init(*a))


def run(argv, site, cloud, account, capsys, tty=False):
    with respx.mock(assert_all_mocked=True, assert_all_called=False) as r:
        routes(r, site, cloud, account)
        code = main(argv, None, tty, tty)
    return code, capsys.readouterr().out


def test_ac1_init_then_list_without_default_project(monkeypatch, capsys):
    import shutil
    orig, asked = shutil.which, []
    monkeypatch.setattr(shutil, "which", lambda c, *a, **k: asked.append(c) or orig(c, *a, **k))
    monkeypatch.setenv("JBENCH_TEST_TOKEN", TOKEN)
    do_init("example.atlassian.net", CLOUD_A, ME)
    saved = load_config()  # no default project: no inbox, no pins, no aliases
    assert saved.capture.inbox is None and saved.projects == ProjectPrefs()
    assert "default" not in config_path().read_text().lower()
    code, out = run(["list"], "example.atlassian.net", CLOUD_A, ME, capsys)
    assert code == 0 and "DEMO-1" in out and "OPS-10" in out
    assert "jira" not in asked and "acli" not in asked


def test_ac2_list_links_and_clean_structured(monkeypatch, capsys):
    monkeypatch.setenv("JBENCH_TEST_TOKEN", TOKEN)
    do_init("example.atlassian.net", CLOUD_A, ME)
    args = ("example.atlassian.net", CLOUD_A, ME, capsys)
    _, out = run(["list", "--links", "always"], *args)
    b = "https://example.atlassian.net/browse/"
    expected = Counter({b + k: 2 for k in ("DEMO", "OPS", "DEMO-1", "OPS-10")})
    assert Counter(OSC8.findall(out)) == expected
    for argv, tty in ((["list", "--json", "--links", "always"], True),
                      (["list", "--csv", "--links", "always"], True), (["list"], False)):
        code, out = run(argv, *args, tty=tty)
        assert code == 0 and "\x1b" not in out and "DEMO-1" in out, argv


def test_ac3_second_site_no_code_change(monkeypatch, capsys):
    monkeypatch.setenv("JBENCH_TEST_TOKEN", TOKEN)
    do_init("example.atlassian.net", CLOUD_A, ME)
    _, out_a = run(["list", "--links", "always"], "example.atlassian.net", CLOUD_A, ME, capsys)
    do_init("example-b.atlassian.net", CLOUD_B, ME)
    assert load_config().site_host == "example-b.atlassian.net"
    _, out_b = run(["list", "--links", "always"], "example-b.atlassian.net", CLOUD_B, ME, capsys)
    urls_a, urls_b = set(OSC8.findall(out_a)), set(OSC8.findall(out_b))
    assert urls_a and all(u.startswith("https://example.atlassian.net/browse/") for u in urls_a)
    assert urls_b and all(u.startswith("https://example-b.atlassian.net/browse/") for u in urls_b)


def test_ac3_same_site_two_accounts_isolated_log(monkeypatch, capsys):
    """Scope (slice 1): action-log and data-dir isolation only. Cache and history isolation
    are verified in slice 2, where those stores are created."""
    monkeypatch.setenv("JBENCH_TEST_TOKEN", TOKEN)
    site = "example.atlassian.net"
    do_init(site, CLOUD_A, ME)
    dir_a = identity_dir("data", load_config().identity)
    code, log_a = run(["log"], site, CLOUD_A, ME, capsys)
    assert code == 0 and ME in log_a
    do_init(site, CLOUD_A, OTHER)
    dir_b = identity_dir("data", load_config().identity)
    code, log_b = run(["log"], site, CLOUD_A, OTHER, capsys)
    assert code == 0 and OTHER in log_b and ME not in log_b
    assert dir_a != dir_b and (dir_a / "actions.log").exists() and (dir_b / "actions.log").exists()


def test_ac3_wrong_account_token_exit4(monkeypatch, capsys):
    monkeypatch.setenv("JBENCH_TEST_TOKEN", TOKEN)
    do_init("example.atlassian.net", CLOUD_A, ME)
    code, out = run(["doctor", "--json"], "example.atlassian.net", CLOUD_A, OTHER, capsys)
    assert code == 4 and TOKEN not in out
    conn = next(c for c in json.loads(out)["checks"] if c["name"] == "connectivity")
    assert (conn["ok"], conn["code"]) == (False, 4)
    assert conn["detail"] == "token belongs to a different account — run `jbench init`"  # identity_mismatch
