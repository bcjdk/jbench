# jbench Slice 3 — Capture — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Create Jira tasks and subtasks from the CLI, the console and the board with predictable destinations, required-field prompts, a durable operation lifecycle and duplicate-free recovery of uncertain creates.

**Architecture:** Every create is an *operation* run by one `CaptureService` behind the existing `Executor` (`AddRequest`/`SubRequest`), so CLI, console and board share one path; board actions compose a console command line (`add -p OPS "…"`) and run it through the console, which gives parity and command echo by construction. The action log is the journal (`sent` fsynced before the POST); `BoardStore` carries a pending-operation overlay that the board renders as `◌` cards. Reconciliation correlates by an entity-property marker and never auto-confirms or auto-retries.

**Tech Stack:** Python ≥3.12, Click (parse only), Textual 8.2.x (pinned `~=8.2.0`), httpx, Pydantic v2, pytest + pytest-asyncio + respx, ruff. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-13-jbench-design.md` — §2.1, §3.6, §3.8, §4.1–4.7, §6.3, §6.5–6.7, §7.1, §10 slice 3 (AC7–AC9). OpenSpec: `openspec/changes/jbench-mvp/specs/{task-capture,write-safety,command-line-contract}/spec.md`. Entry conditions: `docs/superpowers/plans/2026-12-14-jbench-slice-2-carryover.md`.

Branch: `jbench-slice-3` (from `main` at `aab2197`).

## Global Constraints

- **No live Jira calls.** Every test uses `FakeJira` or `respx` (`assert_all_mocked=True`); the conftest network guard stays on.
- **Synthetic data only:** `example.atlassian.net`, `example-b.atlassian.net`, projects `DEMO`/`OPS`/`WEB`, `user@example.com`. No real names, orgs, hosts or paths.
- **Secrets:** tokens only from keychain or `JBENCH_API_TOKEN`; never logged, printed or persisted in plaintext. The action log refuses secret-like keys (existing guard).
- **Untrusted Jira text:** everything from Jira (summaries, error messages, field names, allowed values) passes `links.sanitize` before display and is rendered as `Text`, never markup.
- **Keys:** validate with `links.ISSUE_RE` / `links.PROJECT_RE` (ASCII-only, defined once) before any request is built; uppercase user-typed keys first.
- **Exit codes (public contract, §4.7):** 0 ok · 2 usage · 3 input needed · 4 auth/identity · 5 permission · 6 not found · 7 conflict · 8 rejected · 10 outcome unknown (message names `jbench reconcile <op>`) · 11 network/not sent · 12 acked, details unavailable · 130 interrupted (never after a write was sent — that is 10).
- **Writes are never retried automatically.** `RestJira._request(..., idempotent=False)` already refuses retries; keep it that way.
- **Operation states (§4.5):** `sent`, `rejected`, `unknown`, `acked`, `confirmed`, `acked-inaccessible`, `abandoned` (`observed` is transitions-only, slice 4).
- **Action log line format (§6.7):** `TS op=… action=create state=sent project=DEMO type=Task parent=- assignee=me summary="…"`; later lines add `key=`, `reason=`. `sent` is fsynced before the request.
- **Entity property marker:** key `jbench.op`, value `{"op": "<op id>"}`.
- **Reconciliation JQL (timezone-independent):** `project = X AND creator = currentUser() AND created >= -Nm ORDER BY created DESC` with `N = ceil((now − sent) / 60 s) + 2` (relative window; absolute date literals are read in the user's Jira profile timezone and are therefore forbidden). Poll 4 times over ~30 s (delays 0, 10, 10, 10 s; injectable). **Summaries are never placed in JQL**; matching happens client-side.
- **Lock scope:** `ctx.write_lock` is held only from the `sent` log line through the POST to the outcome log line — never across prompts, resolution or retrieval. `asyncio.Lock` is not re-entrant: nothing that holds it may call `CaptureService.create`. `ActionLog.append` (flock + fsync) runs via `asyncio.to_thread` in async code.
- **One confirm helper** (`capture.confirm(op, issue_id, key)`) is used by every path that moves an op to `confirmed`/`acked-inaccessible` (create, reconcile, retrieval retry): `store.note_ack(id)` → new `store.token()` → `get_issue` → log → store update, in that order (ack before token, so `_upsert` accepts the re-read).
- **Ack retention:** `ACK_RETENTION = 600.0` s (existing); re-read once before removal (D10).
- **Marker fallback safety (assumed, register):** a 400 from create is a whole-request validation failure, so nothing was persisted and a new operation without the marker is not a retry of a sent write. If Jira instead silently dropped `properties`, recovery finds no marker and asks the user — it fails safe.
- **Textual pinned `~=8.2.0`**; no screenshot-comparison library; TUI tests via Pilot at 120×40 (plus 80×24 where layout matters).
- Commits: small, conventional, ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; author identity is the repo-local `bcjdk` noreply (never change git config).

## Review Focus

1. **Summary input edge cases** — empty/whitespace-only, >255 characters, embedded newline/control characters: rejected before anything is logged or sent (exit 2), text kept in the editor. Test: Task 7 `test_add_rejects_bad_summary_before_logging`.
2. **Quit or ctrl+c while a create is in flight** — the op ends `unknown` (exit 10 / `?` card), is surfaced on next start, and is never resent silently. Test: Task 7 `test_cancel_after_send_is_unknown`, Task 11 `test_quit_during_create_surfaces_on_restart`.
3. **Two processes creating at once (CLI + TUI)** — both ops logged as whole lines with distinct ids; reconciliation excludes keys already linked to other ops. Test: Task 8 `test_candidates_exclude_keys_of_other_ops`.
4. **Lower-case or odd project input** (`-p demo`, `-p "DEMO "`, `-p DEMO-1`) — normalised to upper case and validated; an issue key passed as a project is a usage error naming it. Test: Task 4 `test_project_argument_normalised_and_validated`.
5. **Created issue not assigned to me** (project default assignee is someone else, or `--assignee none`) — console states where it went and why it is not on the board; no phantom card. Test: Task 7 `test_default_assignee_elsewhere_not_on_board`, Task 11 `test_pending_card_removed_when_assigned_elsewhere`.

## Decisions made in this plan (builder calls; human to confirm at plan review)

- **D1 One path for board capture:** the inline editor submits by running `add -p KEY "summary"` / `sub PARENT "summary"` through `Console.start(line)`. Echo, history and parity come for free; the board never calls services directly.
- **D2 `tab → optional fields` (§3.6) is deferred to slice 4 — NEEDS EXPLICIT HUMAN ACCEPTANCE** (it narrows task-capture "when Jira requires them or the user asks"). Required fields are fully supported (§6.6). Optional fields would need a CLI equivalent (`--field`) to keep parity. If accepted, record it in `openspec/changes/jbench-mvp/tasks.md` (slice 4) and the carry-over; the editor shows no `tab` hint until it exists. Cost if wrong: users can't set optional fields at capture time in slice 3.
- **D7 Identity change while running:** `AppContext.generation` increments on every `reset()`; a capture records it at the start and refuses to send if it changed (exit 4, input kept). If the reset found a different account, the workspace is blocked with `identity changed — restart jbench` (meets the carry-over "require restart" option).
- **D8 Accepted deviation:** reads (console, preview) are not guarded against `reset()`; a read interrupted by a reset fails with a network-class error and is safe to repeat.
- **D9 CLI recovery scan:** the CLI warns about unresolved operations before write commands and on `doctor`/`log`; read commands stay quiet so scripts' stderr isn't noisy (interpretation of §6.7 "on every start").
- **D10 Ack re-read timing:** an ack-retained issue omitted by a complete collection is re-read on its first omission (once), not at expiry; equivalent safety, earlier correction.
- **D3 Picker = relevant projects (from the board store, most issues first) + recent create destinations (action log, last 10) + "Search all projects…"** (subsequence match over `list_projects`). Pins/aliases/recents ranking are slice 4.
- **D4 Issue-type memory** lives in config `capture.issue_types` (`{"DEMO": "10001", "DEMO:subtask": "10003"}`), written with `update_config`.
- **D5 Identity gate:** requests with `needs = "write"` call `ctx.ensure_verified()` (one `GET /myself` per context, shared with the Syncer). Writes wait on `ctx.write_lock`; `ctx.reset()` acquires it, so the client is never closed under a write.
- **D6 Unsupported required fields** → exit 3, category `unsupported_fields`, message names the fields and gives `jbench open KEY`; the TUI toast offers `o` to open the project.

## Requirement → task traceability

| Requirement | Task |
|---|---|
| Entry conditions (identity gate, no close under writes, key validation, log dir fsync/fchmod, cancel-after-send) | 1 |
| Ack re-read before removal; pending overlay; lane signature includes op state | 2 |
| Create / createmeta / property endpoints, fake failure modes | 3 |
| §4.4 destination precedence, no fall-through, hierarchy, conflicts, inbox, picker, issue type | 4 |
| §6.6 required fields, serialization, loop guard | 5, 7 |
| §4.5 lifecycle, §6.7 log ops view, §4.7 write JSON + exit codes | 6, 7 |
| §3.6 assignee modes; duplicate-unknown guard; marker + unsupported fallback | 7 |
| §6.5 reconciliation, `log pending`, `reconcile OP`, recovery scan | 8 |
| §4.3 working context (`context`, `JBENCH_CONTEXT`, prompt, header; invalid env → error, Task 4) | 4, 9 |
| TuiUi text/fields overlays | 10 |
| §3.6/§3.8 inline editors, `◌` cards, `r`/`x`, reopen on failure, echo | 11 |
| AC7, AC8, AC9; docs, register, tracker | 12 |

---

### Task 1: Slice 3 entry conditions

**Files:**
- Modify: `src/jbench/context.py`, `src/jbench/executor.py`, `src/jbench/requests.py`, `src/jbench/tui/sync.py`, `src/jbench/actionlog.py`, `src/jbench/services/workload.py`, `src/jbench/cli/main.py`
- Test: `tests/test_context.py`, `tests/test_executor.py`, `tests/test_actionlog.py`, `tests/tui/test_sync_rulings.py`, `tests/cli/test_read_commands.py`

**Interfaces:**
- Produces:
  - `CommandRequest.needs: ClassVar[Literal["none", "config", "adapter", "write"]]`.
  - `AppContext.identity_verified: bool` (False after `reset()`); `async AppContext.ensure_verified() -> None` (runs `services.verify_identity` once under a lock; sets `identity_blocked` and raises on mismatch).
  - `AppContext.write_lock: asyncio.Lock`; the whole of `reset()` runs under it (D7). `AppContext.generation: int` increments on every `reset()`. If the reloaded config names a different `(cloud_id, account_id)`, `reset()` sets `identity_blocked = "identity changed — restart jbench"`.
  - `AppContext.store: BoardStore | None` (set by the TUI, None in the CLI); `BoardStore.clear()` also drops pending ops (Task 2) and the context's issue-type/field caches are cleared on `reset()`.
  - When `ensure_verified()` raises `identity_mismatch` from any path, it also calls `ctx.store.clear("blocked", msg)` if a store is set.
  - `ExitCode` unchanged; new helper `errors.unknown_outcome(op: str) -> JbenchError` (code 10, category `unknown_outcome`, message `"the outcome of operation {op} is unknown — run \`jbench reconcile {op}\` before retrying"`).
  - `ActionLog` creates its directory `0o700`, `fchmod(fd, 0o600)` on every open (POSIX), and fsyncs the directory after the file is first created.

- [ ] **Step 1: Failing tests**

```python
async def test_write_request_verifies_identity_once(...):  # tests/test_executor.py
    # a dummy request with needs="write" registered to a handler; FakeJira.calls counts "myself"
    await ex.run(req, ui); await ex.run(req, ui)
    assert [c for c in fake.calls if c[0] == "myself"] == [("myself",)]

async def test_write_refused_on_identity_mismatch(...):
    # FakeJira(account_id=OTHER); config account ACCT
    with pytest.raises(JbenchError) as e: await ex.run(req, ui)
    assert e.value.code == ExitCode.AUTH and ctx.identity_blocked
    assert handler_called == []

async def test_reset_waits_for_write_lock():  # tests/test_context.py
    async with ctx.write_lock:
        t = asyncio.create_task(ctx.reset()); await asyncio.sleep(0.01)
        assert not t.done() and not fake.closed
    await t; assert fake.closed

async def test_reset_to_other_account_blocks_until_restart(): ...  # generation bumps; identity_blocked set

async def test_syncer_verification_marks_context(...):  # tests/tui/test_sync_rulings.py
    await syncer.refresh_now(); assert ctx.identity_verified

def test_show_invalid_key_is_usage_before_token(capsys):  # tests/cli/test_read_commands.py
    # config present, NO token anywhere
    assert main(["show", "DEMO-1x"], stdin_tty=False, stdout_tty=False) == ExitCode.USAGE
    assert "invalid issue key" in capsys.readouterr().err

def test_actionlog_file_and_dir_modes(tmp_path):  # tests/test_actionlog.py, skip on Windows
    log = ActionLog(tmp_path / "new" / "actions.log"); log.append("0000000000000", "identity", "verified")
    assert stat.S_IMODE((tmp_path / "new").stat().st_mode) == 0o700
    assert stat.S_IMODE(log.path.stat().st_mode) == 0o600
```

- [ ] **Step 2: Run** `uv run pytest tests/test_executor.py tests/test_context.py tests/test_actionlog.py tests/tui/test_sync_rulings.py tests/cli/test_read_commands.py -q` — expected FAIL (no `write`, no `identity_verified`, show key unchecked).

- [ ] **Step 3: Implement.**
  - `Executor.run`: `needs == "write"` → identity_blocked check, `await ctx.adapter()`, `await ctx.ensure_verified()`.
  - `Syncer._verify` calls `ctx.ensure_verified()` instead of its own flag; `Syncer._resume` keeps calling `ctx.reset()` (now safe: waits for the write lock).
  - `ShowRequest`/`OpenRequest` handlers validate the key (`ISSUE_RE`, upper-cased) **before** `ctx.adapter()`: move validation into a request validator (`ShowRequest` gets a Pydantic `field_validator` raising `JbenchError(USAGE, "usage", "invalid issue key: …")`; the Click callback surfaces it through `parse_line`).
  - `ActionLog.append`: `os.makedirs(parent, 0o700, exist_ok=True)`; after `os.open`, `os.fchmod(fd, 0o600)` on POSIX; if the file did not exist before, fsync the directory fd (POSIX only).

- [ ] **Step 4: Run** the same command — expected PASS; then `uv run pytest -q` all green.

- [ ] **Step 5: Commit** `feat: identity-gated writes, write lock, key validation before token, log modes`

---

### Task 2: Store — pending operations overlay and ack re-read

**Files:**
- Modify: `src/jbench/store.py`, `src/jbench/tui/board_model.py`, `src/jbench/tui/sync.py`
- Test: `tests/test_store.py`, `tests/tui/test_board_model.py`, `tests/tui/test_sync.py`

**Interfaces:**
- Produces (in `store.py`):
  ```python
  OpState = Literal["sent", "rejected", "unknown", "acked", "confirmed", "acked-inaccessible", "abandoned"]
  class PendingOp(BaseModel, frozen=True):
      op: str; project_key: str; summary: str; parent_key: str | None; state: OpState   # buildable from log lines
      key: str | None = None; message: str = ""
  BoardStore.set_pending(op: PendingOp) -> None        # insert or replace by op id; notifies
  BoardStore.drop_pending(op_id: str) -> None
  BoardStore.pending() -> list[PendingOp]               # insertion order
  BoardStore.take_rereads() -> list[str]                # issue keys kept only by ack retention and
                                                        # omitted by a complete collection, each returned once
  BoardStore.remove(issue_id: str) -> None
  ```
- `board_model.build_lanes(issues, view, pending: Iterable[PendingOp] = (), names: Mapping[str, str] = {})` (existing function, new optional arguments) adds a lane for a pending op's project when no issue has it (name from `names`, else the key). Pending ops go in a separate `LaneModel.pending: tuple[PendingOp, ...]`, drawn as the first rows of the To Do column; `CardModel` is unchanged. Pending cards ignore the filter and are **not** counted in lane/column totals. `LaneModel.signature()` includes each pending op's `(op, state, key)`. Selection over pending rows uses `Selection.pending: int | None` (rows above the issue cards); `selected_issue()` returns None there.
- Syncer: after each complete collection, `for key in store.take_rereads()`: token, `get_issue`, then `apply_issue` if `assignee_account_id == cfg.account_id` else `store.remove(id)`; a `NOT_FOUND`/`PERMISSION` error removes it.

- [ ] **Step 1: Failing tests**

```python
def test_pending_overlay_roundtrip():
    s = BoardStore(); s.set_pending(PendingOp(op="A", project_key="DEMO", summary="x", parent_key=None, state="sent"))
    s.set_pending(PendingOp(op="A", project_key="DEMO", summary="x", parent_key=None, state="unknown"))
    assert [p.state for p in s.pending()] == ["unknown"]; s.drop_pending("A"); assert s.pending() == []

def test_clear_drops_pending(): ...
def test_take_rereads_once_for_ack_retained_omissions(): ...   # D10
    # issue acked, complete collection without it -> take_rereads() == ["DEMO-1"], second call == []

def test_pending_card_first_in_todo_and_new_lane():  # tests/tui/test_board_model.py
    lanes = build_lanes([], ViewState(), [PendingOp(op="A", project_key="OPS", ...)])
    assert lanes[0].project.key == "OPS" and lanes[0].pending[0].op == "A"

def test_signature_changes_with_op_state(): ...

async def test_syncer_rereads_then_removes_if_assigned_elsewhere(): ...
```

- [ ] **Step 2: Run** `uv run pytest tests/test_store.py tests/tui/test_board_model.py tests/tui/test_sync.py -q` — FAIL.
- [ ] **Step 3: Implement** the interfaces above; `take_rereads` tracks ids recorded during `apply_collection(complete)` that survived only via `ACK_RETENTION`.
- [ ] **Step 4: Run** — PASS; full suite green.
- [ ] **Step 5: Commit** `feat(store): pending-operation overlay and ack re-read before removal`

---

### Task 3: Adapter — create, create metadata, entity property

**Files:**
- Modify: `src/jbench/models.py`, `src/jbench/jira/adapter.py`, `src/jbench/jira/rest.py`, `src/jbench/jira/fake.py`, `src/jbench/errors.py`
- Create: `tests/fixtures/createmeta_issuetypes.json`, `tests/fixtures/createmeta_fields_task.json`, `tests/fixtures/create_response.json`, `tests/fixtures/create_error_fields.json`, `tests/fixtures/issue_property.json`
- Test: `tests/jira/test_rest_writes.py`, `tests/jira/test_contract.py` (extend for both adapters)

**Interfaces:**
- Produces (models):
  ```python
  class AllowedValue(_Frozen): id: str; name: str
  class IssueTypeMeta(_Frozen): id: str; name: str; subtask: bool; hierarchy_level: int | None
  class FieldMeta(_Frozen):
      field_id: str; name: str; required: bool; has_default: bool
      schema_type: str; items: str | None = None; system: str | None = None; custom: str | None = None
      allowed_values: list[AllowedValue] = []
  ```
- `JiraAdapter` adds:
  ```python
  async def create_issue(self, fields: dict, properties: list[dict] | None) -> tuple[str, str]  # (id, key)
  async def issue_types(self, project_key: str) -> list[IssueTypeMeta]
  async def create_fields(self, project_key: str, issuetype_id: str) -> list[FieldMeta]
  async def get_issue_property(self, key: str, prop: str) -> dict | None   # 404 -> None
  ```
- REST: `POST /rest/api/3/issue` (`idempotent=False`), body `{"fields": …, "properties": [{"key": "jbench.op", "value": {"op": …}}]}` (omit `properties` when None); `GET /rest/api/3/issue/createmeta/{KEY}/issuetypes?startAt=N&maxResults=50` (page until `startAt+len >= total`); `GET …/issuetypes/{id}?startAt=N&maxResults=50` (field list under `fields`); `GET /rest/api/3/issue/{KEY}/properties/jbench.op`. `allowedValues` name = `name` or else `value`.
- `create_issue` maps **every** 2xx response it cannot read (non-JSON, or JSON without string `id`/`key`) to `JbenchError(ACKED_DETAILS_UNAVAILABLE, "ack_unreadable", …)` — never to `_bad_response()` (exit 11, "safe to retry"), because the issue may exist.
- `JbenchError.extra["field_errors"]: dict[str, str]` — `RestJira._map` fills it for 400 responses from body `errors` (values sanitized); `errorMessages` stay in the message.
- `FakeJira` additions (controllable, for every later test):
  ```python
  FakeJira(..., issue_types: dict[str, list[IssueTypeMeta]] = {}, fields: dict[tuple[str, str], list[FieldMeta]] = {},
           properties_supported: bool = True, default_assignee: dict[str, str | None] = {},
           reject_assignee_me: set[str] = set(), required_server_fields: dict[str, list[str]] = {},
           search_lag: int = 0)
  fake.create_outcome: Literal["ok", "lost_after_create", "lost_before_create", "ack_unreadable"] = "ok"   # one-shot, resets to "ok"
  fake.created: list[Issue]; fake.properties: dict[str, dict]
  ```
  Semantics: `lost_after_create` stores the issue then raises `unknown_outcome`; `lost_before_create` raises it without storing; `ack_unreadable` stores and raises code 12. `properties_supported=False` → 400 with `field_errors={"properties": "…"}`. Missing `required_server_fields` → 400 naming them. Assignee: `{"accountId": me}` → me (unless project in `reject_assignee_me` → 400 `{"assignee": …}`); omitted → `default_assignee.get(project)`; `None` → unassigned. New issues get `creator_account_id=me`, `created`-ordered keys `DEMO-<n>`; `search_lag=n` hides a new issue from the next n searches. `FakeJira.search` honours `project = X` and `created >= -Nm` (against a settable `fake.now`) so reconciliation tests are not vacuous; `Issue.created` is set on create.

- [ ] **Step 1: Failing tests** — REST via respx with the fixtures: create returns `("10100", "DEMO-146")` and the request body contains the marker; a POST timeout raises code 10 and is attempted exactly once; a 201 with `{}` or non-JSON raises code 12 `ack_unreadable`; a 201 with `{}` is never exit 11; FakeJira search filters by project and relative `created`; 400 with `errors` sets `field_errors`; createmeta pagination concatenates two pages; property 404 → `None`. Contract (both adapters): create then `get_issue` returns it with `creator_account_id == me`; `get_issue_property` returns `{"op": …}`.
- [ ] **Step 2: Run** `uv run pytest tests/jira -q` — FAIL.
- [ ] **Step 3: Implement.** Add `created: datetime | None = None` to `Issue` and `"created"` to `_LIST_FIELDS` in `rest.py` (needed to show candidate times in reconciliation). Move `ScriptedUi` from `tests/services/test_init.py` to `tests/helpers.py` (update its imports) and give it `ask_fields` (pops from a `fields` script list) for Tasks 4–8.
- [ ] **Step 4: Run** — PASS. Add register rows (Task 12 finalises wording).
- [ ] **Step 5: Commit** `feat(jira): create, create metadata and entity property endpoints`

---

### Task 4: Destination resolution and working-context plumbing

**Files:**
- Create: `src/jbench/services/destination.py`
- Modify: `src/jbench/config.py` (add `CaptureSettings`), `src/jbench/context.py`
- Test: `tests/services/test_destination.py`

**Interfaces:**
- Produces:
  ```python
  class CaptureSettings(BaseModel):
      inbox: str | None = None                      # validated PROJECT_RE
      issue_types: dict[str, str] = {}              # "DEMO" / "DEMO:subtask" -> issuetype id
  Config.capture: CaptureSettings = CaptureSettings()

  AppContext.working_context: str | None   # from env JBENCH_CONTEXT, normalised (strip+upper)
  AppContext.context_error: str | None     # set when JBENCH_CONTEXT is non-empty but invalid after normalising;
                                           # resolve() then raises USAGE "JBENCH_CONTEXT='demo-1' is not a project key"
                                           # instead of falling through; the TUI shows it as a notice at start

  class Destination(BaseModel, frozen=True):
      project: Project; issuetype: IssueTypeMeta; parent_key: str | None
      parent_kind: Literal["none", "subtask", "epic_child"]
      def label(self) -> str
      # "NEW · Task in OPS Operations" | "NEW · Sub-task of DEMO-123" | "NEW · Task under epic DEMO-100"
      #  (issue type name substituted for "Task"/"Sub-task")

  async def resolve(*, adapter, cfg: Config, ctx: AppContext, ui: Ui, project: str | None, parent: str | None,
                    type_name: str | None, relevant: list[Project]) -> Destination
  def normalise_project(s: str) -> str   # strip + upper; PROJECT_RE else JbenchError(USAGE, "usage", "invalid project key: 'X'")
  ```
- Precedence (§4.4): `parent`/`project` args → `ctx.working_context` → `cfg.capture.inbox` → picker. **No fall-through**: a chosen candidate that fails validation raises naming it (`"project OPS: you cannot create issues there"`, `"inbox WEB is not available: …"`), never tries the next step.
- Validation: project via `adapter.get_project`; types via `adapter.issue_types` and fields via `create_fields` (both cached on the context per project/type for the session, cleared on `reset()`; refetched once on a type- or field-related rejection, §4.4).
- Parent: `adapter.get_issue(parent)`; level 0 → subtask type; 1 → standard type, `epic_child`; −1 → `JbenchError(USAGE, "parent_invalid", "DEMO-5 is a sub-task; sub-tasks cannot have children")`; None/other → reject with explanation. Parent + different `project` → `JbenchError(USAGE, "conflict_destination", "parent DEMO-123 is in DEMO, but -p OPS was given")`.
- Type choice: `type_name` (case-insensitive, among eligible) → remembered id (if still present) → standard: exactly one eligible named `Task` or only one eligible → else `ui.choose` and remember via `update_config`. No eligible → `JbenchError(REJECTED, "no_issue_type", …)`.
- Picker (D3): `ui.choose("Create in which project?", [relevant…, recent…, "Search all projects…"])`; search → `ui.ask_text("Project search")` → subsequence match on key and name over all `list_projects` pages → `ui.choose`. Non-interactive → `NeedsInput("no destination: use -p KEY, set a context (jbench context KEY) or configure capture.inbox")`.

- [ ] **Step 1: Failing tests** (FakeJira + `tests.helpers.ScriptedUi`):

```python
async def test_precedence_explicit_over_context_over_inbox(): ...
async def test_invalid_context_does_not_fall_through_to_inbox(): ...    # error names DEMO, ui never asked
async def test_stale_inbox_is_an_error_not_picker(): ...
async def test_parent_project_conflict_names_both(): ...
async def test_hierarchy_levels(): ...    # 0 -> subtask "Sub-task of", 1 -> "Task under epic", -1 -> parent_invalid, None -> rejected
async def test_type_ambiguous_asks_once_and_remembers_id(): ...   # second resolve: no prompt; removed id -> asks again
async def test_picker_non_interactive_needs_input(): ...
async def test_project_argument_normalised_and_validated(): ...   # "demo " -> DEMO; "DEMO-1" -> usage error naming it
async def test_invalid_env_context_is_an_error_not_inbox(): ...    # JBENCH_CONTEXT="DEMO-1", inbox set -> USAGE naming JBENCH_CONTEXT
async def test_metadata_cached_and_refetched_once_on_failure(): ...
```

- [ ] **Step 2–4: Run / implement / run** `uv run pytest tests/services/test_destination.py -q`.
- [ ] **Step 5: Commit** `feat: destination resolution with no fall-through, hierarchy and issue-type memory`

---

### Task 5: Required fields — classification, prompting, serialization

**Files:**
- Create: `src/jbench/services/fields.py`
- Modify: `src/jbench/ui.py` (port + `TtyUi`)
- Test: `tests/services/test_fields.py`, `tests/test_tty_ui.py`

**Interfaces:**
- Produces:
  ```python
  FieldKind = Literal["text", "textarea", "number", "date", "datetime", "option", "multi_option", "labels"]
  class FieldSpec(BaseModel, frozen=True):
      field_id: str; name: str; kind: FieldKind; required: bool; options: list[AllowedValue] = []
  JBENCH_SET = {"summary", "project", "issuetype", "parent", "assignee", "reporter"}
  def classify(fields: list[FieldMeta]) -> tuple[list[FieldSpec], list[FieldMeta]]   # (prompt these, unsupported) — required, not has_default, not JBENCH_SET
  def serialize(spec: FieldSpec, raw: str | list[str]) -> Any    # §6.6 table; ValueError with a user message on bad input
  # Ui port addition:
  async def ask_fields(self, title: str, specs: list[FieldSpec], values: dict[str, str | list[str]]) -> dict[str, str | list[str]]
  ```
- Mapping (from `schema_type`/`items`/`system`): `string` → text (`custom` textarea → textarea, serialized as ADF `{"type":"doc","version":1,"content":[{"type":"paragraph","content":[{"type":"text","text":…}]}]}`); `number` → float/int; `date` `YYYY-MM-DD`; `datetime` ISO-8601 with offset; `option`/`priority`/`resolution` → `{"id": …}`; `array`+`option|component|version` → `[{"id": …}]`; `array`+`string` with system `labels` → `[str]` (no spaces in a label); anything else, or option kinds without `allowed_values` → unsupported.
- `TtyUi.ask_fields`: one prompt session; text kinds via `click.prompt` with re-ask on `ValueError`; option via numbered choice; multi via comma-separated numbers; pre-fills from `values`. Non-interactive → `NeedsInput` listing field names.

- [ ] **Step 1: Failing tests** — classification of a fixture mixing supported, defaulted and user-picker fields; serialize table (one assertion per kind incl. ADF, bad date raises `ValueError("Due date: use YYYY-MM-DD")`); `TtyUi.ask_fields` non-interactive raises with both names.
- [ ] **Step 2–4:** `uv run pytest tests/services/test_fields.py tests/test_tty_ui.py -q`.
- [ ] **Step 5: Commit** `feat: required-field classification, serialization and CLI prompting`

---

### Task 6: Operation records, write results and rendering

**Files:**
- Modify: `src/jbench/actionlog.py`, `src/jbench/results.py`, `src/jbench/cli/render.py`, `src/jbench/cli/main.py`, `src/jbench/tui/rich_render.py`
- Test: `tests/test_actionlog.py`, `tests/cli/test_render.py`

**Interfaces:**
- Produces:
  ```python
  class OpRecord(BaseModel):   # merged view of all lines of one op, last value wins
      op: str; action: str; state: str; fields: dict[str, str]; first_ts: str; last_ts: str
  ActionLog.operations() -> dict[str, OpRecord]      # one read under the lock
  ActionLog.unresolved() -> list[OpRecord]           # last state in {"sent", "unknown"}; "sent" reported as "unknown"
  ActionLog.keys_of_other_ops(exclude_op: str) -> set[str]
  # Op ids are 13-character Crockford base32 (existing new_op_id); OP_RE defined next to it.

  class WriteResult(BaseModel):
      op: str; state: str; key: str | None; url: str | None; project: str
      assignee: Literal["me", "default", "none"]; assigned_to_me: bool | None = None
      notes: list[str] = []; warnings: list[str] = []
  class PendingList(BaseModel): ops: list[OpRecord]
  class Candidates(BaseModel): op: str; issues: list[Issue]
  ```
- Rendering: human `Created DEMO-146 in DEMO Demo Platform` (key/project linked via existing resolver), plus notes; JSON exactly `{op, state, key, url, project, assignee}` (§4.7). Exit code: `confirmed` → 0; `acked` and `acked-inaccessible` → 12 (§4.7) (`_exit_code` in `cli/main.py`). `render_warnings` covers `WriteResult`. `--json` errors for unknown outcomes include `op` and `candidates` (keys) in the error object from `JbenchError.extra`.

- [ ] **Step 1: Failing tests** — `operations()` merges three lines of one op; `unresolved()` reports a trailing `sent` as unknown and skips `abandoned`; JSON shape; human output has OSC 8 links when enabled and none in `--json`; exit code 12 for `acked`; unknown-outcome JSON error contains `"op"`.
- [ ] **Step 2–4:** `uv run pytest tests/test_actionlog.py tests/cli/test_render.py -q`.
- [ ] **Step 5: Commit** `feat: operation records, write results, JSON and exit codes`

---

### Task 7: Capture service and `add` / `sub` commands

**Files:**
- Create: `src/jbench/services/capture.py`
- Modify: `src/jbench/requests.py`, `src/jbench/executor.py`, `src/jbench/cli/commands.py`, `src/jbench/context.py` (store handle)
- Test: `tests/services/test_capture.py`, `tests/cli/test_capture_commands.py`

**Interfaces:**
- Consumes: Task 1 (`needs="write"`, `write_lock`, `unknown_outcome`), 2 (`PendingOp`), 3 (adapter), 4 (`resolve`), 5 (`classify`, `serialize`, `ask_fields`), 6 (`WriteResult`, `ActionLog.unresolved`).
- Produces:
  ```python
  class AddRequest(CommandRequest):  needs = "write"; summary: str; project: str | None = None
      type: str | None = None; assignee: Literal["me", "default", "none"] = "me"; new_despite_unknown: str | None = None
  class SubRequest(CommandRequest):  needs = "write"; parent: str; summary: str
      type: str | None = None; assignee: Literal["me", "default", "none"] = "me"; new_despite_unknown: str | None = None
  # CLI: add [-p KEY] [--type T] [--assignee me|default|none] [--new-despite-unknown OP] SUMMARY ; sub PARENT SUMMARY [same opts]
  # Validation lives on the requests (Pydantic validators, same pattern as ShowRequest in Task 1), so a bad
  # summary/key/op id is exit 2 before any token lookup, log line or request — identically in CLI and console:
  #   summary: strip; 1–255 chars; no control chars (\x00-\x1f\x7f) -> USAGE "invalid_summary"
  #   project: normalise_project (Task 4); parent: ISSUE_RE after upper(); new_despite_unknown / op: OP_RE
  class CaptureService:
      async def create(self, req: AddRequest | SubRequest, ui: Ui) -> WriteResult
  ```
- Flow (exactly §4.5):
  1. Record `gen = ctx.generation` (D7). (Summary/keys were already validated by the request.)
  2. `resolve(...)` (Task 4). Duplicate guard: an `unresolved()` op with same project + summary + parent → interactive `ui.confirm("An earlier create of this task has an unknown outcome (op X). Create another anyway?")`; non-interactive → `unknown_outcome(X)` unless `new_despite_unknown == X`.
  3. Fields: `create_fields` → `classify`; unsupported required → `JbenchError(NEEDS_INPUT, "unsupported_fields", "DEMO needs fields jbench can't fill (Team, Approver); create it in Jira: jbench open DEMO")`; prompt required ones in **one** `ask_fields` call; values cached per `(project, issuetype)` for the session so a retry pre-fills.
  4. `async with ctx.write_lock:` (scope per Global Constraints) — if `ctx.generation != gen` → `JbenchError(AUTH, "identity_changed", …)` with the input kept, nothing logged; re-fetch adapter/config/log from `ctx`; then log `sent` (fsynced) with `project type parent assignee summary`; `store.set_pending(sent)`; `create_issue(fields, [marker] if capability != False else None)`.
  5. Outcomes: `(id, key)` → log `acked key=` immediately, `store.note_ack(id)`, then `token()`+`get_issue(key)`: ok → `confirmed` (apply to store only if assignee is me; else note `"DEMO-146 is assigned to <name or unassigned>, so it is not on your board"`), `PERMISSION`/`NOT_FOUND` → `acked-inaccessible`, other error → stays `acked` (exit 12). Code 12 from create → `acked` without key → treat as unknown for reconciliation (log `unknown reason=ack_unreadable`).
  6. `REJECTED` with `field_errors` containing `properties` → log `rejected reason=properties_unsupported`, save capability `create_properties=False` (via `remember_capabilities` pattern), resend **as a new operation** without marker. Containing `assignee` while mode `me` → interactive `ui.choose("Jira rejected assigning it to you: …", ["Use the project's default assignee", "Leave unassigned", "Cancel"])` → new operation; non-interactive → raise with hint `--assignee default|none`. Naming other required fields → one more `ask_fields` round for those; if Jira names a field already supplied → stop with Jira's message verbatim (sanitized). Any other 4xx → `rejected`, raise (exit 8 / 5 / 6).
  7. Every outcome after `sent` maps through one table, `capture.classify(exc) -> (state, reason, exit)`, tested row by row; the catch-all is `unknown`:

     | Raised by `create_issue` | State logged | Exit |
     |---|---|---|
     | `NETWORK` `network` (connect error/timeout, pool timeout: not sent) | `rejected reason=not_sent` | 11 |
     | `NETWORK` `rate_limited` (429: not processed) | `rejected reason=rate_limited` | 11 |
     | `AUTH` (401), `AUTH` `redirect_refused` (3xx) | `rejected reason=auth` / `redirect` | 4 |
     | `PERMISSION` / `NOT_FOUND` / `CONFLICT` / `REJECTED` | `rejected reason=<category>` (after step 6 handling) | 5 / 6 / 7 / 8 |
     | `ACKED_DETAILS_UNAVAILABLE` `ack_unreadable` | `unknown reason=ack_unreadable` | 10 |
     | `UNKNOWN_OUTCOME`, `asyncio.CancelledError`, `KeyboardInterrupt`, any other exception | `unknown reason=<category or type name>` | 10 |

     Unknown: pending card `unknown`, raise `unknown_outcome(op)` (Cancelled is converted, never 130). The outcome line is written even when the task is being cancelled (shielded `to_thread` append).
  8. Step 6 combined errors: if the 400 names several keys, handle them in one pass — drop `properties` only when it is named, switch assignee only after the user chose, add one `ask_fields` round for missing fields — and send **one** new operation. The properties fallback triggers only when `properties` is among the error keys, warns `"this site rejects jbench's duplicate-protection marker; recovery after a lost response will ask you to pick"`, and saves `create_properties=False`; `doctor` clears it so it is re-probed.
- CLI before a write: print one stderr warning per `unresolved()` op (`warning: operation X (create "…" in DEMO) has an unknown outcome — run jbench reconcile X`).

- [ ] **Step 1: Failing tests** (FakeJira, `ScriptedUi`, tmp log):

```python
async def test_add_confirmed_logs_sent_acked_confirmed(): ...   # states in order; sent line before fake saw create
async def test_add_rejects_bad_summary_before_logging(): ...    # "", " ", 256 chars, "a\nb" -> exit 2, log empty, no calls
async def test_assignee_modes_payload(): ...                    # me -> {"accountId": ME}; default -> absent; none -> None
async def test_me_rejected_offers_default_or_none(): ...        # choose default -> 2 ops: rejected then confirmed
async def test_default_assignee_elsewhere_not_on_board(): ...   # note mentions "not on your board"; store has no card
async def test_properties_unsupported_resends_without_marker_once(): ...
async def test_required_fields_one_dialog_then_create(): ...    # ask_fields called once with both specs
async def test_server_names_more_fields_one_more_round_then_loop_guard(): ...
async def test_unsupported_required_field_nothing_sent(): ...   # exit 3, no "sent" line
async def test_cancel_after_send_is_unknown(): ...              # cancel while fake.delay; exit 10; log state unknown
async def test_ack_then_failed_retrieval_is_acked_no_resubmit(): ...   # AC9(f): exit 12, one create call
async def test_duplicate_guard_requires_confirmation(): ...     # non-interactive exit 10 unless --new-despite-unknown
async def test_sub_creates_subtask_and_epic_child(): ...
async def test_outcome_table(row): ...                          # parametrised over every row above incl. RuntimeError
async def test_identity_changed_between_resolve_and_send(): ... # generation bump -> exit 4, nothing logged
async def test_combined_400_one_resend(): ...                   # properties + assignee + field -> exactly 2 POSTs
```
plus CLI: `jbench add -p DEMO "X" --json` stdout is exactly the six keys; `echo | jbench add "X"` (no context/inbox) exits 3 and nothing is logged; `jbench add ""` with no token configured exits 2 (validation before token); a SIGINT delivered through a real `asyncio.run` during a slow create (`fake.delay`) exits 10.

- [ ] **Step 2–4:** `uv run pytest tests/services/test_capture.py tests/cli/test_capture_commands.py -q`; full suite.
- [ ] **Step 5: Commit** `feat: capture service with operation lifecycle; add and sub commands`

---

### Task 8: Reconciliation, `log pending`, `reconcile OP`, recovery scan

**Files:**
- Create: `src/jbench/services/reconcile.py`
- Modify: `src/jbench/requests.py`, `src/jbench/executor.py`, `src/jbench/cli/commands.py`
- Test: `tests/services/test_reconcile.py`

**Interfaces:**
- Produces:
  ```python
  class LogPendingRequest(CommandRequest): needs = "config"            # `log pending`
  class ReconcileRequest(CommandRequest): needs = "write"; op: str      # `reconcile OP`
  async def reconcile(op: OpRecord, *, adapter, log: ActionLog, ui: Ui, store: BoardStore | None,
                      sleep=asyncio.sleep, delays=(0, 10, 10, 10)) -> WriteResult
  ```
- Algorithm (§6.5): candidates via the Global-Constraints JQL (relative window); exclude `log.keys_of_other_ops(op)`; poll with `delays`. Check the marker on **every** candidate in the window (`get_issue_property(key, "jbench.op")`); equal → log `acked key=` (`reason=marker`) then `capture.confirm`. Summary (and parent) equality is used only to rank unmarked candidates — never to filter out a marked one. No marker match: interactive `ui.choose("Is one of these the task you created?", [*"KEY summary (created HH:MM local)", "None of these — create it again", "Decide later"])` → pick → `acked` (`reason=user_confirmed`); create again → old op `abandoned`, then a new `AddRequest`/`SubRequest` built from the logged fields runs through `CaptureService`; later → stays unknown (exit 10). Non-interactive → `JbenchError(UNKNOWN_OUTCOME, "unknown_outcome", …, op=…, candidates=[keys])`. Nothing found after polling → interactive `ui.choose("Nothing matching was found in OPS. Jira search can lag; create it again?", ["Create it again", "Decide later"])`; non-interactive → stays `unknown` (exit 10) with that hint.
- `acked` ops (key known, details unavailable): `reconcile OP` retries retrieval via `capture.confirm` → `confirmed` / `acked-inaccessible` (§3.8 "retry retrieves the issue"; no new create).
- Unknown op ids → `JbenchError(NOT_FOUND, "not_found", "no operation X in the action log")`; `confirmed`/`rejected`/`abandoned` ops → `Message("operation X is already <state> (KEY)")`. `reconcile` never holds `write_lock` while calling `CaptureService.create`.

- [ ] **Step 1: Failing tests** — AC9 (a)–(e) at service level:

```python
async def test_marker_match_confirms_without_duplicate(): ...          # (a) lost_after_create; 1 created issue total
async def test_preexisting_same_summary_not_confirmed(): ...           # (b) issue 30 s earlier, no marker -> asked, not auto
async def test_no_marker_support_multiple_candidates_user_decides(): ...  # (c)
async def test_nothing_created_stays_unknown_and_create_again_is_explicit(): ...  # (d)
async def test_sent_without_followup_is_unknown_on_next_start(): ...   # (e) log has only "sent" -> unresolved()
async def test_candidates_exclude_keys_of_other_ops(): ...
async def test_search_lag_polls_then_finds(): ...                      # FakeJira(search_lag=2), sleeps recorded
async def test_marked_issue_found_even_if_summary_changed(): ...
async def test_zero_candidates_offers_create_again(): ...
async def test_acked_op_retry_retrieval_confirms(): ...                # write-safety "retry retrieves the issue"
async def test_window_is_relative_not_absolute(): ...                  # JQL contains "created >= -" and no date literal
```
- [ ] **Step 2–4:** `uv run pytest tests/services/test_reconcile.py -q`.
- [ ] **Step 5: Commit** `feat: reconcile uncertain creates by marker; log pending and reconcile commands`

---

### Task 9: Working context — `context` command, prompt and header

**Files:**
- Modify: `src/jbench/requests.py`, `src/jbench/executor.py`, `src/jbench/cli/commands.py`, `src/jbench/tui/console.py`, `src/jbench/tui/app.py`
- Test: `tests/cli/test_context.py`, `tests/tui/test_context.py`

**Interfaces:**
- `ContextRequest(CommandRequest)`: `needs = "adapter"`, `key: str | None = None`, `clear: bool = False`. Result `ContextInfo(key: str | None, project_name: str | None, export_line: str | None)`.
- Workspace: sets/clears `ctx.working_context` (validated via `get_project`); console prompt becomes `jbench [DEMO] ›` (theme role `context`); header gains `· context DEMO`. Session-scoped, never written to config.
- Standalone: `jbench context` prints current `JBENCH_CONTEXT`; `jbench context DEMO` validates then prints `export JBENCH_CONTEXT=DEMO` (stdout, so `eval "$(jbench context DEMO)"` works); `--clear` prints `unset JBENCH_CONTEXT`. The console starts with `JBENCH_CONTEXT` if set and valid.
- Selection and filter never change `working_context` (§4.3).

- [ ] **Step 1: Failing tests** — standalone export/unset lines; invalid key exit 2; workspace prompt text after `context DEMO`; browsing OPS cards and filtering do not change `ctx.working_context`; `add "X"` in the console with context DEMO creates in DEMO (FakeJira).
- [ ] **Step 2–4:** `uv run pytest tests/cli/test_context.py tests/tui/test_context.py -q`.
- [ ] **Step 5: Commit** `feat: working context command, prompt and header`

---

### Task 10: TuiUi overlays — text and fields

**Files:**
- Modify: `src/jbench/tui/tui_ui.py`
- Test: `tests/tui/test_tui_ui.py` (create)

**Interfaces:**
- `TuiUi.ask_text(prompt, secret=False) -> str` via `TextPromptScreen` (Input; enter returns, esc → `Cancelled`, ctrl+c cancels the command — same bindings as `PromptScreen`).
- `TuiUi.ask_fields(title, specs, values) -> dict` via `FieldsScreen`: one modal, one row per spec (`Input` for text kinds, `Select` for option, `SelectionList` for multi, `Input` for labels split on spaces); pre-filled from `values`; enter on the last field or ctrl+s submits; validation errors (from `fields.serialize`) shown under the field without closing; esc → `Cancelled` with the typed values kept in `values` (mutated in place so the caller's cache keeps them).
- All labels/options built as `Text` (untrusted Jira names).

- [ ] **Step 1: Failing tests** (Pilot, 120×40): text overlay returns typed text; esc raises `Cancelled`; fields overlay with a text + option field returns both; a bad date shows the error and keeps the screen; option label `"[/x] evil"` renders literally.
- [ ] **Step 2–4:** `uv run pytest tests/tui/test_tui_ui.py -q`.
- [ ] **Step 5: Commit** `feat(tui): text and required-fields overlays`

---

### Task 11: Board capture — inline editors, `◌` cards, recovery keys

**Files:**
- Create: `src/jbench/tui/capture.py` (inline editor widget + draft store)
- Modify: `src/jbench/tui/board.py`, `src/jbench/tui/app.py`, `src/jbench/tui/console.py`, `src/jbench/tui/help.py`
- Test: `tests/tui/test_capture.py`

**Interfaces:**
- Keys (board focus only): `n` new task in the selected lane's project; `N` child of the selected card; `r` recover the selected pending card; `x` dismiss it. Lane header gains a clickable `[+]` (meta `new=<KEY>`), same as `n`.
- `CaptureEditor(Input)`: docked at the top of the lane's To Do column area (overlay row under the lane header); border title = `Destination.label()`-style preview computed locally: `NEW · Task in OPS Operations` / `NEW · Sub-task of DEMO-123` / `NEW · Task under epic DEMO-100` (from the store issue's `hierarchy_level`; final type name comes from resolution); subtitle `enter create · esc keep · ctrl+u clear` (no `tab` hint while D2 stands). `N` on a sub-task card is refused at keypress with a notice (`sub-tasks cannot have children`) — no editor opens. Drafts: `dict[str, str]` keyed `lane:KEY` / `card:KEY`, session-only, restored on reopen; `esc` closes and keeps; `ctrl+u` clears.
- Submit: `console.start(shlex.join(["add", "-p", KEY, "--", text]))` or `["sub", PARENT, "--", text]` (`--` so summaries starting with `-` are not options). If `console.start` returns False (busy), the editor stays open with its text and the footer says `console busy — try again when the current command finishes`., `typed=False` → echo `› add -p OPS 'Rotate prod certs'   (from board)`. Console gains `on_write_done(line, result: WriteResult | None, error: JbenchError | None)`; app: success → drop draft; rejected / needs-input / cancelled → reopen editor with the draft; unknown → keep draft, card shows `?`.
- Pending card rendering: `◌ creating…` (role `pending`), `? outcome unknown · r reconcile · x dismiss` (role `uncertain`), `✗ rejected · r edit · x dismiss` (role `failed`), `acked · r retry` for details-unavailable; text markers carry meaning without colour.
- `r`: rejected → reopen editor with text; unknown or acked → `console.start("reconcile OP")`. `x`: `store.drop_pending(op)` (op stays in the log).
- On mount: `ActionLog.unresolved()` → console notice `2 operations have an unknown outcome — log pending · reconcile OP`, and each becomes a `?` pending card.

- [ ] **Step 1: Failing tests** (FakeJira, 120×40):

```python
async def test_n_in_ops_lane_creates_in_ops_with_echo(): ...      # AC7: context DEMO set, browsing OPS, n -> OPS
async def test_N_on_epic_shows_task_under_epic_label(): ...
async def test_pending_card_then_real_card(): ...                  # fake.delay: ◌ visible, then DEMO-<n> card
async def test_rejected_reopens_editor_with_text(): ...
async def test_esc_keeps_draft_ctrl_u_clears(): ...
async def test_shortcuts_do_not_fire_while_typing_in_editor(): ... # typing "n", "x", "r" in the editor is text
async def test_pending_card_removed_when_assigned_elsewhere(): ...
async def test_quit_during_create_surfaces_on_restart(): ...       # second app on same data dir shows "?" card + notice
async def test_r_on_unknown_runs_reconcile(): ...
async def test_summary_starting_with_dash(): ...
async def test_busy_console_keeps_editor_open(): ...
async def test_N_on_subtask_refused_at_keypress(): ...
```
- [ ] **Step 2–4:** `uv run pytest tests/tui/test_capture.py -q`; full suite; manual run of `scripts/demo_workspace.py --interactive --readme` (FakeJira supports create) to sanity-check layout.
- [ ] **Step 5: Commit** `feat(tui): inline capture on the board with pending cards and recovery keys`

---

### Task 12: Acceptance, docs, register, tracker

**Files:**
- Create: `tests/acceptance/test_slice3.py`
- Modify: `README.md` (commands, workspace keys, Status), `docs/verification-register.md`, `docs/support-matrix.md`, `docs/troubleshooting.md` (unknown outcomes, unsupported fields), `openspec/changes/jbench-mvp/tasks.md` (4.1, 4.2), `docs/screenshots/` (regenerate `readme-*.png` only if layout changed)

- [ ] **Step 1: Acceptance tests** — one test per AC clause, named `test_ac7_*`, `test_ac8_*`, `test_ac9_a` … `test_ac9_f`, driving the CLI (`main`) and the workspace (Pilot) against FakeJira, reusing earlier helpers. AC8 permission error: `fake.fail_next("create_issue", JbenchError(PERMISSION, …))` → message visible, editor text kept.
- [ ] **Step 2: Run** `uv run pytest -q && uv run ruff check && openspec validate jbench-mvp` — all pass.
- [ ] **Step 3: Docs.** Register rows (status `assumed` unless noted): create payload `properties`; property read endpoint; createmeta paged endpoints and `hasDefaultValue`; 400 `errors` object keyed by field id; assignee omitted vs null; relative JQL `created >= -Nm`; a 400 on create persists nothing. Record decisions D2 (if accepted: slice-4 entry in `openspec/changes/jbench-mvp/tasks.md` and the carry-over), D7–D10 in the slice-3 carry-over doc, and add one sentence to the write-safety spec that a 400-rejected create may be resent as a new operation. README: `add`, `sub`, `context`, `log pending`, `reconcile`, keys `n N r x`, Status "capture works against a mock Jira; not yet used live". Tick tracker 4.1/4.2.
- [ ] **Step 4: Commit** `test: slice 3 acceptance (AC7–AC9); docs and register`
- [ ] **Step 5: Human gate** — stop. Report results, list anything unverified, and ask before any live-Jira check (target site, project and operations must be approved explicitly).
