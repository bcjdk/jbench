# Verification register

The single list of external facts jbench relies on. Release notes and the
[support matrix](support-matrix.md) may only claim what is `verified-live`.
Mocked tests prove how jbench handles a representation, not that Jira produces
it.

Statuses: **documented** (official docs), **community** (community or bug
reports), **assumed**, **verified-synthetic** (jbench behaviour against fixtures
only), **verified-live** (against an approved live site), **unsupported-deferred**.

No row is `verified-live` yet.

| ID | Fact | Status | Source | Used by |
|---|---|---|---|---|
| V01 | Every issue belongs to exactly one project; no native inbox | community | [community thread](https://community.atlassian.com/forums/Jira-questions/Is-it-possible-to-create-an-Issue-without-a-project/qaq-p/1195625) | capture policy (design 2.1) |
| V02 | Search is `/rest/api/3/search/jql` with `nextPageToken` and no total; legacy `/search` removed | documented | [KB](https://confluence.atlassian.com/jirakb/run-jql-search-query-using-jira-cloud-rest-api-1289424308.html), [JRACLOUD-94632](https://jira.atlassian.com/browse/JRACLOUD-94632) | REST adapter search, `list`, `search` |
| V03 | Classic API token: Basic auth against the site URL | documented | [Atlassian docs](https://support.atlassian.com/atlassian-account/docs/manage-api-tokens-for-your-atlassian-account/) | REST client, `init` |
| V04 | Scoped API token: Basic auth only via `api.atlassian.com/ex/jira/{cloudId}` | documented + community | same | REST client, `init --scoped` |
| V05 | `{site}/_edge/tenant_info` returns cloudId unauthenticated | community | none | destination preflight (`trust`) |
| V06 | `serverInfo` readable unauthenticated; `baseUrl` equals the site | assumed | none | destination preflight |
| V07 | OAuth 3LO needs a client secret; no Cloud PKCE | documented | [docs](https://developer.atlassian.com/cloud/jira/platform/oauth-2-3lo-apps/), [ECO-283](https://jira.atlassian.com/browse/ECO-283) | auth choice (API tokens only) |
| V08 | Createmeta `/issue/createmeta/{project}/issuetypes[/{id}]` exposes `schema`/`allowedValues`; may be incomplete | documented + community | [report](https://community.developer.atlassian.com/t/jira-rest-api-no-reliable-way-to-discover-all-fields-available-for-issue-creation/104296) | required fields (later slices) |
| V09 | Create payload accepts `properties` (entity properties) | assumed | none | reconciliation marker (later slices) |
| V10 | Issue entity property readable via `/issue/{key}/properties/{key}` | assumed | none | reconciliation (later slices) |
| V11 | JQL fields `creator` and `statusCategoryChangedDate` | assumed | none | `list --created` |
| V12 | Issue type `hierarchyLevel` (-1 subtask, 0 standard, 1 epic); epic child via `parent` | assumed | none | subtasks (later slices) |
| V13 | Assignee omitted gives project default; explicit null gives unassigned if allowed | assumed | none | capture (later slices) |
| V14 | Transitions listable per issue with required fields | assumed | none | transitions (later slices) |
| V15 | `/browse/{PROJECTKEY}` reaches the project | assumed | none | project links |
| V16 | Rate limiting via `429` + `Retry-After` | assumed | none | REST client |
| V17 | Bulk move across projects | documented; unsupported-deferred | [reference](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issue-bulk-operations/) | not planned for MVP |
| V18 | Data Center compatibility | unsupported-deferred | none | support matrix |
| V19 | `/search/jql` responses include `isLast` | documented + community | same as V02 | pagination |
| V20 | `statusCategory.key` may be `undefined` | community | none | status mapping fallback (verified-synthetic only for handling) |
| V21 | `text ~` search: escaping of Lucene special characters | assumed | none | `search` query building |
| V22 | `reconcileIssues` on `/search/jql` gives read-after-write consistency | assumed | none | candidate for slices 2-3 reconciliation |
| V23 | Custom-domain Jira Cloud sites | unsupported-deferred | none | `trust` rejects non-`*.atlassian.net` hosts |
| V24 | `--allow-host` for other hosts | unsupported-deferred | none | deferred from MVP |
| V25 | Perf targets (design section 9): echo <= 50 ms, first frame <= 1.5 s, `--help` <= 500 ms, `list` (fake adapter) <= 1.0 s, p95 | verified-synthetic (`--help`, `list` with fake adapter); echo and first frame not yet measured | design section 9 | `tests/perf/bench_cli.py`; see [Performance baseline](#performance-baseline) |

## Performance baseline

Measured with `uv run python tests/perf/bench_cli.py`: 3 warm-ups, then 20 cold subprocess runs each; p95. Dataset M: 200 issues, 30 projects in `FakeJira` (no network). Machine: macOS 26 (Darwin 25), arm64, Python 3.13.1, developer laptop; one run, not a CI figure.

| Case | p95 | Median | Target (V25) | Result |
|---|---|---|---|---|
| `jbench --help` | 105 ms | 88 ms | 500 ms | met |
| `list` (fake adapter, dataset M) | 136 ms | 120 ms | 1.0 s | met |

The echo (50 ms) and first-frame (1.5 s) targets belong to slice 2 and are not measured yet. The real REST path is not measured (no live Jira).
