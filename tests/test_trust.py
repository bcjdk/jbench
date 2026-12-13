import json
from pathlib import Path

import httpx
import pytest
import respx

from jbench.errors import ExitCode, JbenchError
from jbench.trust import (
    api_base,
    normalize_site,
    preflight,
    validate_account_id,
    validate_cloud_id,
)

FIX = Path(__file__).parent / "fixtures"
CLOUD = "00000000-0000-0000-0000-000000000001"
H = "example.atlassian.net"


@pytest.mark.parametrize("raw", ["example.atlassian.net", "EXAMPLE.atlassian.net/", "https://Example.Atlassian.net/jira/x", " https://example.atlassian.net "])
def test_normalize_site_variants(raw):
    assert normalize_site(raw) == H


def test_http_is_usage_error():
    with pytest.raises(JbenchError) as e:
        normalize_site("http://example.atlassian.net")
    assert (e.value.code, e.value.category) == (ExitCode.USAGE, "insecure_url")


@pytest.mark.parametrize("raw", ["evil.example", "example.atlassian.net.evil.example", "user@" + "example.atlassian.net", "example.atlassian.net:8443", "évil.atlassian.net", ""])
def test_untrusted_host_refused(raw):
    with pytest.raises(JbenchError) as e:
        normalize_site(raw)
    assert (e.value.code, e.value.category) == (ExitCode.AUTH, "untrusted_host")


def test_identity_validators():
    assert validate_cloud_id(CLOUD) == CLOUD
    assert validate_account_id("557058:abc") == "557058:abc"
    for f, bad in ((validate_cloud_id, "../x"), (validate_account_id, "a/b")):
        with pytest.raises(JbenchError) as e:
            f(bad)
        assert (e.value.code, e.value.category) == (ExitCode.AUTH, "invalid_identity")


def test_api_base_scoped():
    assert api_base(H, "classic", CLOUD) == f"https://{H}"
    assert api_base(H, "scoped", CLOUD) == f"https://api.atlassian.com/ex/jira/{CLOUD}"
    with pytest.raises(JbenchError):
        api_base(H, "scoped", "../..")


def _mock(router, server=None, tenant=None):
    t = tenant or json.loads((FIX / "tenant_info.json").read_text())
    s = server or json.loads((FIX / "server_info.json").read_text())
    router.get(f"https://{H}/_edge/tenant_info").respond(200, json=t)
    router.get(f"https://{H}/rest/api/3/serverInfo").respond(200, json=s)


async def test_preflight_ok():
    with respx.mock(assert_all_mocked=True) as r:
        _mock(r)
        async with httpx.AsyncClient(follow_redirects=False) as c:
            assert await preflight(H, c) == CLOUD
        assert all("authorization" not in q.request.headers for q in r.calls)


async def test_preflight_baseurl_mismatch():
    with respx.mock(assert_all_mocked=True) as r:
        _mock(r, server={"baseUrl": "https://evil.example"})
        async with httpx.AsyncClient() as c:
            with pytest.raises(JbenchError) as e:
                await preflight(H, c)
    assert (e.value.code, e.value.category) == (ExitCode.AUTH, "preflight_failed")


async def test_preflight_invalid_cloud_id():
    with respx.mock(assert_all_mocked=True, assert_all_called=False) as r:
        _mock(r, tenant={"cloudId": "../../x"})
        async with httpx.AsyncClient() as c:
            with pytest.raises(JbenchError) as e:
                await preflight(H, c)
    assert e.value.category == "invalid_identity"


async def test_preflight_dns_failure_is_network():
    with respx.mock(assert_all_mocked=True) as r:
        r.get(f"https://{H}/_edge/tenant_info").mock(side_effect=httpx.ConnectError("dns"))
        async with httpx.AsyncClient() as c:
            with pytest.raises(JbenchError) as e:
                await preflight(H, c)
    assert e.value.code == ExitCode.NETWORK


async def test_preflight_malformed_baseurl_is_preflight_failed():
    with respx.mock(assert_all_mocked=True) as r:
        _mock(r, server={"baseUrl": "http://[::1"})
        async with httpx.AsyncClient() as c:
            with pytest.raises(JbenchError) as e:
                await preflight(H, c)
    assert (e.value.code, e.value.category) == (ExitCode.AUTH, "preflight_failed")


async def test_preflight_sends_no_credentials_even_if_client_has_auth():
    with respx.mock(assert_all_mocked=True) as r:
        _mock(r)
        async with httpx.AsyncClient(auth=httpx.BasicAuth("u", "p"),
                                     headers={"Authorization": "Bearer x"}) as c:
            await preflight(H, c)
        assert all("authorization" not in q.request.headers for q in r.calls)
