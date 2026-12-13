"""Destination trust: only https://<name>.atlassian.net and api.atlassian.com/ex/jira/<cloudId> get credentials."""
from typing import Any

import httpx

from .config import ACCOUNT_RE, CLOUD_RE
from .errors import ExitCode, JbenchError
from .links import SITE_RE


def normalize_site(raw: str) -> str:
    s = raw.strip()
    if s.lower().startswith("http://"):
        raise JbenchError(ExitCode.USAGE, "insecure_url", "refusing http:// URL; Jira Cloud requires https://")
    if s.lower().startswith("https://"):
        s = s[8:]
    host = s.split("/", 1)[0].lower()
    if not SITE_RE.fullmatch(host):
        raise JbenchError(ExitCode.AUTH, "untrusted_host",
                          "only <name>.atlassian.net Jira Cloud sites are supported")
    return host


def _valid(rx, s: str, what: str) -> str:
    if not isinstance(s, str) or not rx.fullmatch(s):
        raise JbenchError(ExitCode.AUTH, "invalid_identity", f"invalid {what}")
    return s


def validate_cloud_id(s: str) -> str:
    return _valid(CLOUD_RE, s, "cloud id")


def validate_account_id(s: str) -> str:
    return _valid(ACCOUNT_RE, s, "account id")


def api_base(host: str, token_type: str, cloud_id: str) -> str:
    if not SITE_RE.fullmatch(host):
        raise JbenchError(ExitCode.AUTH, "untrusted_host",
                          "only <name>.atlassian.net Jira Cloud sites are supported")
    if token_type == "classic":
        return f"https://{host}"
    return f"https://api.atlassian.com/ex/jira/{validate_cloud_id(cloud_id)}"


async def _get_json(client: httpx.AsyncClient, url: str) -> Any:
    try:
        req = client.build_request("GET", url)
        req.headers.pop("Authorization", None)
        r = await client.send(req, auth=None, follow_redirects=False)
    except httpx.RequestError:
        raise JbenchError(ExitCode.NETWORK, "network", "could not reach the Jira site") from None
    if r.status_code != 200:
        raise JbenchError(ExitCode.AUTH, "preflight_failed", f"unexpected HTTP {r.status_code} from site preflight")
    try:
        return r.json()
    except ValueError:
        raise JbenchError(ExitCode.AUTH, "preflight_failed", "site preflight returned invalid JSON") from None


async def preflight(host: str, client: httpx.AsyncClient) -> str:
    """Unauthenticated check that `host` is a real Cloud site; returns its validated cloudId."""
    tenant = await _get_json(client, f"https://{host}/_edge/tenant_info")
    cloud_id = validate_cloud_id(tenant.get("cloudId") if isinstance(tenant, dict) else None)
    info = await _get_json(client, f"https://{host}/rest/api/3/serverInfo")
    base = info.get("baseUrl") if isinstance(info, dict) else None
    try:
        ok = isinstance(base, str) and httpx.URL(base).host == host
    except (httpx.InvalidURL, ValueError):
        ok = False
    if not ok:
        raise JbenchError(ExitCode.AUTH, "preflight_failed", "site serverInfo baseUrl does not match host")
    return cloud_id
