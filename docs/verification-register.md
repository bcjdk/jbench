# Verification register

The single list of external facts jbench relies on. Release notes and the
[support matrix](support-matrix.md) may only claim what is `verified-live`.
Mocked tests prove how jbench handles a representation, not that Jira produces
it.

Statuses: **documented** (official docs), **community** (community or bug
reports), **assumed**, **verified-synthetic** (jbench behaviour against fixtures
only), **verified-live** (against an approved live site), **unsupported-deferred**.

Rows marked `verified-live` were checked by hand against one Jira Cloud site on 2026-12-16 (maintainer session); the note says what was and wasn't exercised. A second maintainer session on 2026-12-24/25 (acceptance test for 0.2.0, macOS, one team-managed project with To Do / In Progress / In Review / Done, release candidates `f596971` → `e0a8274`) ran capture, status changes and pins; its notes say "live 2026-12-24/25". Not run in that session: `--field` and board `tab` (4b), board drafts (4c), a transition screen with a required field.

| ID | Fact | Status | Source | Used by |
|---|---|---|---|---|
| V01 | Every issue belongs to exactly one project; no native inbox | community | [community thread](https://community.atlassian.com/forums/Jira-questions/Is-it-possible-to-create-an-Issue-without-a-project/qaq-p/1195625) | capture policy (design 2.1) |
| V02 | Search is `/rest/api/3/search/jql` with `nextPageToken` and no total; legacy `/search` removed | documented | [KB](https://confluence.atlassian.com/jirakb/run-jql-search-query-using-jira-cloud-rest-api-1289424308.html), [JRACLOUD-94632](https://jira.atlassian.com/browse/JRACLOUD-94632) | REST adapter search, `list`, `search` |
| V03 | Classic API token: Basic auth against the site URL | documented | [Atlassian docs](https://support.atlassian.com/atlassian-account/docs/manage-api-tokens-for-your-atlassian-account/) | REST client, `init` |
| V04 | Scoped API token: Basic auth only via `api.atlassian.com/ex/jira/{cloudId}` | documented + community | same | REST client, `init --scoped` |
| V05 | `{site}/_edge/tenant_info` returns cloudId unauthenticated | community | none | destination preflight (`trust`) |
| V06 | `serverInfo` readable unauthenticated; `baseUrl` equals the site | assumed | none | destination preflight |
| V07 | OAuth 3LO needs a client secret; no Cloud PKCE | documented | [docs](https://developer.atlassian.com/cloud/jira/platform/oauth-2-3lo-apps/), [ECO-283](https://jira.atlassian.com/browse/ECO-283) | auth choice (API tokens only) |
| V08 | Createmeta `/issue/createmeta/{project}/issuetypes[/{id}]` exposes `schema`/`allowedValues`; may be incomplete | documented + community; verified-live (one field kind) | live 2026-12-24/25: a required custom field on a Task was read from createmeta, prompted for (CLI and workspace dialog) and accepted by Jira; [report](https://community.developer.atlassian.com/t/jira-rest-api-no-reliable-way-to-discover-all-fields-available-for-issue-creation/104296) | required fields (later slices) |
| V09 | Create payload accepts `properties` (entity properties) | verified-live | live 2026-12-16: creates with `properties` succeeded, no marker warning | reconciliation marker (`create_issue`, slice 3) |
| V10 | Issue entity property readable via `/issue/{key}/properties/{key}` | assumed | not exercised live: the interrupted create never reached Jira, so reconcile took the not-found path | reconciliation (`get_issue_property`, slice 3) |
| V11 | JQL fields `creator` and `statusCategoryChangedDate` | assumed | none | `list --created` |
| V12 | Issue type `hierarchyLevel` (-1 subtask, 0 standard, 1 epic); epic child via `parent` | verified-live (sub-task) | live 2026-12-24/25: `sub` and board `N` created Sub-tasks under a Task; epic child not confirmed | subtasks (later slices) |
| V13 | Assignee omitted gives project default; explicit null gives unassigned if allowed | assumed | none | capture (later slices) |
| V14 | Transitions listable per issue with required fields | verified-live (listing) | live 2026-12-24/25: the picker listed exactly the transitions Jira offered; required transition fields not exercised (team-managed workflows have no transition screens) | `transitions` (slice 4a) |
| V15 | `/browse/{PROJECTKEY}` reaches the project | assumed | none | project links |
| V16 | Rate limiting via `429` + `Retry-After` | assumed | none | REST client |
| V17 | Bulk move across projects | documented; unsupported-deferred | [reference](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issue-bulk-operations/) | not planned for MVP |
| V18 | Data Center compatibility | unsupported-deferred | none | support matrix |
| V19 | `/search/jql` responses include `isLast` | documented + community | same as V02 | pagination |
| V20 | `statusCategory.key` may be `undefined` | community | none | status mapping fallback (verified-synthetic only for handling) |
| V21 | `text ~` search: escaping of Lucene special characters | assumed | none | `search` query building |
| V22 | `reconcileIssues` on `/search/jql` gives read-after-write consistency | assumed | live 2026-12-24/25: only the not-found path ran (consistent with Jira) | candidate for slices 2-3 reconciliation |
| V23 | Custom-domain Jira Cloud sites | unsupported-deferred | none | `trust` rejects non-`*.atlassian.net` hosts |
| V24 | `--allow-host` for other hosts | unsupported-deferred | none | deferred from MVP |
| V25 | Perf targets (design section 9): echo <= 50 ms, first frame <= 1.5 s, `--help` <= 500 ms, `list` (fake adapter) <= 1.0 s, p95 | verified-synthetic (`--help`, `list` with fake adapter; workspace keystroke, repaint and cold first frame, headless); real terminals and real Jira not measured | design section 9 | `tests/perf/bench_cli.py`, `tests/perf/bench_tui.py`; see [Performance baseline](#performance-baseline) |
| V26 | Create metadata is paged: `/issue/createmeta/{key}/issuetypes` (`issueTypes`) and `.../issuetypes/{id}` (`fields`, with `hasDefaultValue`, `schema`, `allowedValues`); `values` accepted as fallback list key | verified-live | live 2026-12-16: issue types and fields read on every create; required-field prompts exercised live 2026-12-24/25 (see V08) | `issue_types`, `create_fields` |
| V27 | A 400 create response carries `errors` keyed by field id, plus `errorMessages` | assumed | none | `JbenchError.extra["field_errors"]` |
| V28 | Datetime custom fields accept `yyyy-MM-dd'T'HH:mm:ss.SSSZ` (offset without colon) | assumed | none | required-field serialization (`services/fields.py`) |
| V29 | Relative JQL `created >= -Nm` is evaluated in Jira's own clock/time zone, so a window computed from elapsed minutes needs no local time zone | assumed | live 2026-12-24/25: only the not-found path ran | reconciliation search (`services/reconcile.py`) |
| V30 | A 400 on create persists nothing, so a rejected create may be resent as a new operation | assumed | none | `rejected` handling in `services/capture.py` |
| V31 | `GET /rest/api/3/project/search?query=` filters by key or name substring, case-insensitively; jbench treats the answer only as a pre-filter (exact match is decided locally, with a full listing when the query finds no exact match) | verified-live | live 2026-12-16: `-p SANDBOX` / `-p sandbox` resolved to the key-differing project; Unicode twins not exercised | `resolve_project` in `services/destination.py`; `FakeJira.list_projects` |
| V32 | a successful transition returns 204 with no body | verified-live (success only) | live 2026-12-24/25: `status` (picker and direct target), `done` and board `s` were accepted, applied and confirmed; the exact status code and empty body were not observed (the adapter accepts any 2xx) | `transition_issue` (slice 4a) |
| V33 | a transition id that is no longer available is rejected with 400 (`errorMessages`), not 409, and changes nothing | assumed | none | stale transition rejection (`transition_issue`, slice 4a) |
| V34 | transition `fields` (with `expand=transitions.fields`) is a map keyed by field id with `required`, `schema`, `allowedValues`, `hasDefaultValue` as in createmeta | assumed | none | `transitions` (`RestJira.transitions`, slice 4a) |
| V35 | createmeta marks optional fields `required: false`; Priority may be `required: true` with `hasDefaultValue: true` | assumed | none | `offerable`, `fields`, `--field`, board `tab` (slice 4b) |
| V36 | `fields.assignee.displayName` is present in issue reads | assumed | none | assignee name in the not-on-your-board note (slice 4b) |
| V37 | a textarea field accepts ADF with several paragraphs and `hardBreak` | assumed | none | multi-paragraph `--field` text (`services/fields.py`, slice 4b) |
| V38 | `fields.status.id` (issue read) and `transitions[].to.id` are present on a live site; observable: an unattended `jbench status KEY "<other status>" --no-input` succeeds (exit 0) only when both ids were present; if they were absent at the first reads it exits 3 with the status-identity message, and if an id is lost only at the re-read before the send it exits 7 (changed in Jira); ids that are not `[A-Za-z0-9_-]{1,64}` count as absent | verified-live | live 2026-12-24/25: an unattended `status KEY "In Progress"` succeeded (exit 0), so both ids were present; `done` on a Done issue and `status` to the current status exited 6 and sent nothing | `Issue.status_id`, `TransitionMeta.to_status_id`, current-status filtering (`services/transition.py`, slice 4c) |

## Performance baseline

Measured with `uv run python tests/perf/bench_cli.py`: 3 warm-ups, then 20 cold subprocess runs each; p95. Dataset M: 200 issues, 30 projects in `FakeJira` (no network). Machine: macOS 26 (Darwin 25), arm64, Python 3.13.1, developer laptop; one run, not a CI figure.

| Case | p95 | Median | Target (V25) | Result |
|---|---|---|---|---|
| `jbench --help` | 105 ms | 88 ms | 500 ms | met |
| `list` (fake adapter, dataset M) | 136 ms | 120 ms | 1.0 s | met |

### Workspace (slice 2)

Measured with `uv run python tests/perf/bench_tui.py`: headless Textual Pilot at 120x40, `FakeJira` data (no network), one run on the same developer laptop; p95. S = 10 issues / 3 projects, M = 200 / 30, L = 2,000 / 300. Keystroke: 50 samples (board up/down alternating; console character), from the key event being dispatched until the widget state and lane text changed. Repaint: 20 samples, `store.apply_issue` until the visible lane's text shows the change. Cold first frame: 10 fresh subprocesses, process spawn until the first lane has text, snapshot injected in memory (disk read not included); includes interpreter start, imports and teardown. All of these exclude real terminal I/O, so they are lower bounds. Targets apply at M.

| Case | S | M | L | Target (M) | Result |
|---|---|---|---|---|---|
| Keystroke, board `down`/`up` | 7 ms | 6 ms | 7 ms | 50 ms | met |
| Keystroke, console character | 3 ms | 2 ms | 1 ms | 50 ms | met |
| Store change to lane repaint | 5 ms | 3 ms | 6 ms | 100 ms | met |
| Cold first frame from snapshot | 330 ms | 351 ms | 529 ms | 1.5 s | met |

Not measured: a real terminal's rendering latency, the real REST path (no live Jira), and cache load from disk. Timings are a baseline, not a CI gate.
