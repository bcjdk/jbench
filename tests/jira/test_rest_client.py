import json
from pathlib import Path

import httpx
import pytest
import respx

from jbench.errors import ExitCode, JbenchError
from jbench.jira.rest import RestJira

BASE = "https://api.atlassian.com/ex/jira/00000000-0000-0000-0000-000000000001"
TOKEN = "s3cr3t-token-value"
FIX = Path(__file__).parent.parent / "fixtures"


def load(n):
    return json.loads((FIX / n).read_text())


def client(**kw):
    sleeps = []

    async def sleep(s):
        sleeps.append(s)

    return RestJira(BASE, "user@example.com", TOKEN, sleep=sleep, **kw), sleeps


async def test_success_and_basic_auth():
    with respx.mock(assert_all_mocked=True) as r:
        route = r.get(f"{BASE}/rest/api/3/myself").respond(200, json={"ok": 1})
        c, _ = client()
        assert await c._request("GET", "/rest/api/3/myself", idempotent=True) == {"ok": 1}
        assert route.calls[0].request.headers["authorization"].startswith("Basic ")


async def test_redirect_not_followed():
    with respx.mock(assert_all_mocked=True, assert_all_called=False) as r:
        r.get(f"{BASE}/rest/api/3/x").respond(302, headers={"location": "https://evil.example/steal"})
        evil = r.route(host="evil.example").respond(200)
        c, _ = client()
        with pytest.raises(JbenchError) as e:
            await c._request("GET", "/rest/api/3/x", idempotent=True)
        assert (e.value.code, e.value.category) == (ExitCode.AUTH, "redirect_refused")
        assert not evil.called


@pytest.mark.parametrize("status,code", [
    (401, ExitCode.AUTH), (403, ExitCode.PERMISSION), (404, ExitCode.NOT_FOUND),
    (400, ExitCode.REJECTED), (409, ExitCode.CONFLICT)])
async def test_status_mapping(status, code):
    with respx.mock(assert_all_mocked=True) as r:
        r.post(f"{BASE}/p").respond(status, json={"errorMessages": ["bad \x1b[31mthing"], "errors": {"summary": "req"}})
        c, _ = client()
        with pytest.raises(JbenchError) as e:
            await c._request("POST", "/p", idempotent=False)
    assert e.value.code == code
    if status == 400:
        assert "bad [31mthing" in e.value.message and "summary: req" in e.value.message
    assert "\x1b" not in e.value.message


async def test_5xx_by_idempotency():
    with respx.mock(assert_all_mocked=True) as r:
        r.get(f"{BASE}/p").respond(503)
        r.post(f"{BASE}/p").respond(503)
        c, _ = client()
        with pytest.raises(JbenchError) as e:
            await c._request("GET", "/p", idempotent=True)
        assert e.value.code == ExitCode.NETWORK
        with pytest.raises(JbenchError) as e:
            await c._request("POST", "/p", idempotent=False)
        assert (e.value.code, e.value.category) == (ExitCode.UNKNOWN_OUTCOME, "unknown_outcome")


async def test_429_retry_only_when_idempotent():
    with respx.mock(assert_all_mocked=True) as r:
        g = r.get(f"{BASE}/p").mock(side_effect=[httpx.Response(429, headers={"Retry-After": "100"}),
                                                  httpx.Response(429, headers={"Retry-After": "2"}),
                                                  httpx.Response(200, json={"a": 1})])
        c, sleeps = client()
        assert await c._request("GET", "/p", idempotent=True) == {"a": 1}
        assert sleeps == [30, 2] and g.call_count == 3

        g.mock(side_effect=None)
        g.respond(429, headers={"Retry-After": "1"})
        g.reset()
        c, sleeps = client()
        with pytest.raises(JbenchError) as e:
            await c._request("GET", "/p", idempotent=True)
        assert (e.value.code, e.value.category) == (ExitCode.NETWORK, "rate_limited")
        assert g.call_count == 3

        post = r.post(f"{BASE}/p").respond(429)
        c, sleeps = client()
        with pytest.raises(JbenchError) as e:
            await c._request("POST", "/p", idempotent=False)
        assert e.value.category == "rate_limited" and post.call_count == 1 and sleeps == []


async def test_read_timeout_nonidempotent_is_unknown_outcome():
    with respx.mock(assert_all_mocked=True) as r:
        post = r.post(f"{BASE}/p").mock(side_effect=httpx.ReadTimeout("t"))
        c, _ = client()
        with pytest.raises(JbenchError) as e:
            await c._request("POST", "/p", idempotent=False)
        assert e.value.code == ExitCode.UNKNOWN_OUTCOME and post.call_count == 1
        r.get(f"{BASE}/p").mock(side_effect=httpx.ReadTimeout("t"))
        with pytest.raises(JbenchError) as e:
            await c._request("GET", "/p", idempotent=True)
        assert e.value.code == ExitCode.NETWORK


@pytest.mark.parametrize("exc", [httpx.ConnectError("x"), httpx.ConnectTimeout("x")])
async def test_connect_error_is_network_not_sent(exc):
    with respx.mock(assert_all_mocked=True) as r:
        r.post(f"{BASE}/p").mock(side_effect=exc)
        c, _ = client()
        with pytest.raises(JbenchError) as e:
            await c._request("POST", "/p", idempotent=False)
    assert e.value.code == ExitCode.NETWORK


async def test_on_auth_failure_called():
    seen = []
    with respx.mock(assert_all_mocked=True) as r:
        r.get(f"{BASE}/p").respond(401)
        c, _ = client(on_auth_failure=seen.append)
        with pytest.raises(JbenchError):
            await c._request("GET", "/p", idempotent=True)
    assert seen == [401]


async def test_auth_header_never_in_error_message():
    with respx.mock(assert_all_mocked=True) as r:
        r.get(f"{BASE}/p").respond(400, json={"errorMessages": ["nope"]})
        r.get(f"{BASE}/q").mock(side_effect=httpx.ConnectError("boom"))
        c, _ = client()
        for path in ("/p", "/q"):
            with pytest.raises(JbenchError) as e:
                await c._request("GET", path, idempotent=True)
            blob = f"{e.value} {e.value.message} {e.value.extra} {e.value.__cause__!r}"
            assert TOKEN not in blob and "Basic" not in blob and "authorization" not in blob.lower()


@pytest.mark.parametrize("path", ["@evil.example/x", ".evil.example/x", "//evil.example/x", "x", "/a@b", "/a\\b",
                                  "/a\nb", "/ok/../x\x00"])
async def test_bad_path_rejected_no_request(path):
    with respx.mock(assert_all_mocked=True, assert_all_called=False) as r:
        c, _ = client()
        with pytest.raises(ValueError):
            await c._request("GET", path, idempotent=True)
        assert len(r.calls) == 0


async def test_path_at_in_query_is_allowed():
    with respx.mock(assert_all_mocked=True) as r:
        r.get(f"{BASE}/p").respond(200, json={})
        c, _ = client()
        await c._request("GET", "/p?q=a@b", idempotent=True)


@pytest.mark.parametrize("kw", [{"follow_redirects": True}, {"auth": ("a", "b")},
                                {"headers": {"authorization": "x"}}])
async def test_trust_overrides_rejected(kw):
    with respx.mock(assert_all_mocked=True, assert_all_called=False) as r:
        c, _ = client()
        with pytest.raises(ValueError):
            await c._request("GET", "/p", idempotent=True, **kw)
        assert len(r.calls) == 0


@pytest.mark.parametrize("value,expected", [("nan", 1.0), ("inf", 30.0), ("-inf", 0.0)])
async def test_retry_after_non_finite_never_reaches_sleep(value, expected):
    with respx.mock(assert_all_mocked=True) as r:
        r.get(f"{BASE}/p").mock(side_effect=[httpx.Response(429, headers={"Retry-After": value}),
                                              httpx.Response(200, json={})])
        c, sleeps = client()
        await c._request("GET", "/p", idempotent=True)
    assert sleeps == [expected]


@pytest.mark.parametrize("idem,code,cat", [(True, ExitCode.NETWORK, "bad_response"),
                                           (False, ExitCode.ACKED_DETAILS_UNAVAILABLE, "ack_unreadable")])
async def test_2xx_invalid_json_is_jbench_error(idem, code, cat):
    with respx.mock(assert_all_mocked=True) as r:
        r.route(method="GET" if idem else "POST", url=f"{BASE}/p").respond(200, content=b"<html>")
        c, _ = client()
        with pytest.raises(JbenchError) as e:
            await c._request("GET" if idem else "POST", "/p", idempotent=idem)
    assert (e.value.code, e.value.category) == (code, cat)


async def test_204_returns_none():
    with respx.mock(assert_all_mocked=True) as r:
        r.post(f"{BASE}/p").respond(204)
        c, _ = client()
        assert await c._request("POST", "/p", idempotent=False) is None


async def test_decoding_error_maps_like_transport_error():
    with respx.mock(assert_all_mocked=True) as r:
        r.post(f"{BASE}/p").mock(side_effect=httpx.DecodingError("x"))
        c, _ = client()
        with pytest.raises(JbenchError) as e:
            await c._request("POST", "/p", idempotent=False)
    assert e.value.code == ExitCode.UNKNOWN_OUTCOME


@pytest.mark.parametrize("body", [{"errorMessages": 5}, {"errors": [1]}, [1, 2], "str", {"errorMessages": [None]}])
async def test_detail_tolerates_odd_bodies(body):
    with respx.mock(assert_all_mocked=True) as r:
        r.get(f"{BASE}/p").respond(400, json=body)
        c, _ = client()
        with pytest.raises(JbenchError) as e:
            await c._request("GET", "/p", idempotent=True)
    assert e.value.code == ExitCode.REJECTED


@pytest.mark.parametrize("headers", [{b"Authorization": b"x"}, [("Authorization", "x")], [(b"AUTHORIZATION", b"x")]])
async def test_authorization_header_forms_rejected(headers):
    with respx.mock(assert_all_mocked=True, assert_all_called=False) as r:
        c, _ = client()
        with pytest.raises(ValueError):
            await c._request("GET", "/p", idempotent=True, headers=headers)
        assert len(r.calls) == 0


async def test_transitions_parses_metadata_and_quotes_key():
    with respx.mock(assert_all_mocked=True) as r:
        route = r.get(f"{BASE}/rest/api/3/issue/DEMO%2F1/transitions").respond(
            200, json=load("transitions.json"))
        c, _ = client()
        got = await c.transitions("DEMO/1")
        req = route.calls[0].request
    assert req.url.raw_path.startswith(b"/ex/jira/00000000-0000-0000-0000-000000000001/rest/api/3/issue/DEMO%2F1/transitions?")
    assert req.url.params["expand"] == "transitions.fields"
    assert [(t.id, t.name, t.to_status, t.to_category) for t in got] == [
        ("31", "Resolve", "Done", "done"),
        ("41", "Close", "Done", "done"),
        ("21", "Back to To Do", "To Do", "new"),
    ]
    by = {t.id: t for t in got}
    assert [(f.field_id, f.name, f.required, f.schema_type, f.system) for f in by["31"].fields] == [
        ("resolution", "Resolution", True, "resolution", "resolution")]
    assert [(a.id, a.name) for a in by["31"].fields[0].allowed_values] == [
        ("1", "Fixed"), ("2", "Won't Do")]
    assert by["41"].fields == [] and by["21"].fields == []


async def _transitions_with(body):
    with respx.mock(assert_all_mocked=True) as r:
        r.get(f"{BASE}/rest/api/3/issue/DEMO-1/transitions").respond(200, json=body)
        c, _ = client()
        return await c.transitions("DEMO-1")


_VALID_TRANSITION = {
    "id": "11", "name": "Start",
    "to": {"name": "In Progress", "statusCategory": {"key": "indeterminate"}},
    "fields": {},
}


def _with_fields(fields):
    return {**_VALID_TRANSITION, "fields": fields}


@pytest.mark.parametrize("bad", [
    "not a dict",
    {"name": "Start", "to": {"name": "In Progress"}},
    {"id": "11", "name": "Start", "to": {}},
    {"id": 11, "name": "Start", "to": {"name": "In Progress"}},
    {"id": "11", "name": None, "to": {"name": "In Progress"}},
    {"id": "11", "name": "Start", "to": {"name": 5}},
    {"id": "11", "name": "Start", "to": {"name": "In Progress"}, "fields": []},
    _with_fields({"resolution": "nope"}),
    _with_fields({"resolution": {"name": "Resolution", "schema": {"type": "resolution"},
                                "allowedValues": "Fixed"}}),
    _with_fields({"resolution": {"name": "Resolution", "schema": {"type": "resolution"},
                                "allowedValues": [{"id": "1", "name": "Fixed"}, {"name": "Won't Do"}]}}),
    _with_fields({"resolution": {"name": "Resolution", "schema": {"type": "resolution"},
                                "allowedValues": [{"id": "1", "name": "Fixed"}, "Won't Do"]}}),
    _with_fields({"resolution": {"name": "Resolution", "schema": {"type": "resolution"},
                                "allowedValues": [{"id": "1"}]}}),
    _with_fields({"resolution": {"name": "Resolution", "schema": {"type": "resolution"},
                                "allowedValues": [{"id": 1, "name": "Fixed"}]}}),
    _with_fields({"resolution": {"name": "Resolution", "schema": {"type": "resolution"},
                                "required": "yes"}}),
    _with_fields({"resolution": {"name": "Resolution", "schema": "resolution"}}),
    _with_fields({"resolution": {"name": "Resolution", "schema": {"type": 5}}}),
])
async def test_malformed_transition_entry_makes_list_unreadable(bad):
    with pytest.raises(JbenchError) as e:
        await _transitions_with({"transitions": [_VALID_TRANSITION, bad]})
    assert (e.value.code, e.value.category) == (ExitCode.NETWORK, "bad_response")
    assert e.value.message == "Jira returned an unreadable response"


@pytest.mark.parametrize("body", [{}, {"transitions": "x"}, {"transitions": 5}])
async def test_malformed_transitions_envelope_is_bad_response(body):
    with pytest.raises(JbenchError) as e:
        await _transitions_with(body)
    assert (e.value.code, e.value.category) == (ExitCode.NETWORK, "bad_response")


@pytest.mark.parametrize("to", [
    {"name": "Done"},
    {"name": "Done", "statusCategory": {}},
    {"name": "Done", "statusCategory": {"key": "weird"}},
    {"name": "Done", "statusCategory": None},
])
async def test_missing_or_unknown_status_category_is_unknown(to):
    got = await _transitions_with({"transitions": [{"id": "31", "name": "Resolve", "to": to}]})
    assert got[0].to_category == "unknown"
