# jbench Slice 4a — Status transitions — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Change an issue's status from the CLI, the console and the board using only the transitions Jira offers at that moment, with required transition fields, conflict handling and duplicate-free recovery of uncertain outcomes.

**Architecture:** A transition is an *operation* like a create: one `TransitionService` behind the existing `Executor` (`StatusRequest`), so `jbench status`, the console and the board (`s`, card menu) share one path; the board composes `status KEY` and runs it through the console (slice 3 decision D1). It reuses capture's journal pattern (`sent` fsynced before the POST, `write_lock` from `sent` to the outcome line, `classify` outcome table, generation check). The board shows in-flight and uncertain transitions as a status *mark* on the existing card (overlay, never a replacement of Jira state). Reconciliation of an unknown transition is a read (§6.5): never an automatic resend.

**Tech Stack:** Python ≥3.12, Click (parse only), Textual 8.2.x (pinned `~=8.2.0`), httpx, Pydantic v2, pytest + pytest-asyncio + respx, ruff. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-13-jbench-design.md` — §3.7, §3.8, §4.5, §4.6 (stale-data conflicts), §4.7, §6.5 (Transitions), §6.6, §6.7, §6.8, §10 slice 4 (AC10). OpenSpec: `openspec/changes/jbench-mvp/specs/{workflow-transitions,write-safety,command-line-contract}/spec.md`. Entry conditions: `docs/superpowers/plans/2026-12-15-jbench-slice-3-carryover.md` ("Slice 4 entry conditions").

Branch: `jbench-slice-4` (from `main` at `192f125`).

**Scope (split approved by the human 2026-12-20):** slice 4 is delivered as three plans, each reviewed, approved and merged on its own: **4a transitions (this plan, AC10)**; 4b project selection (pins, aliases, recents ranking) and optional fields at capture (D2, with `--field`); 4c the `jb` shorthand (AC11). Carry-over items that belong to capture (assignee display name in the "not on your board" note) move to 4b.

## Global Constraints

- **No live Jira calls.** Every test uses `FakeJira` or `respx` (`assert_all_mocked=True`); the conftest network guard stays on.
- **Synthetic data only:** `example.atlassian.net`, projects `DEMO`/`OPS`/`WEB`, `user@example.com`. Statuses `To Do`, `In Progress`, `In Review`, `Done`; transitions `Start`, `Resolve`, `Close`, `Back to To Do`.
- **Untrusted Jira text:** transition names, status names, field names, allowed values and error messages pass `links.sanitize` and are rendered as `Text`, never markup.
- **Keys:** issue keys validated with `links.ISSUE_RE` after `strip().upper()` and an ASCII check, in the request validator — before any token lookup, log line or request. The typed target never goes into a URL, JQL or the log; only Jira's transition id and status names are logged.
- **Exit codes (public contract, §4.7):** 0 confirmed or observed · 2 usage · 3 input needed / ambiguous / unsupported field (nothing sent) · 4 auth/identity · 5 permission · 6 not found (issue, or no matching transition) · 7 changed in Jira · 8 rejected · 10 outcome unknown (message names `jbench reconcile <op>`) · 11 not sent / rate limited · 12 acknowledged, details unavailable · 130 interrupted (never after a transition was sent — that is 10).
- **Writes are never retried automatically.** `RestJira._request(..., idempotent=False)` for the POST; a transition is resent only after the user explicitly chose it again from fresh data.
- **Operation states (§4.5) for transitions:** `sent`, `rejected`, `unknown`, `acked`, `confirmed`, `acked-inaccessible`, `observed`, `abandoned`.
- **Action log lines (§6.7), exactly:** `op=… action=transition state=sent key=OPS-79 from="In Progress" transition=31 to=Done`; later lines `state=acked`, `state=confirmed status=Done`, `state=unknown reason=<reason>`, `state=observed status=<current>`, `state=rejected reason=<reason>` (`reason=conflict status=<current>` for changed-in-Jira), `state=abandoned reason=superseded`. `sent` is fsynced before the POST.
- **Lock scope:** `ctx.write_lock` is held only from the `sent` line through the POST to the outcome line — never across prompts or the follow-up read. `ActionLog.append` runs via `asyncio.to_thread` (existing `capture._append`, shielded against cancellation).
- **Identity:** record `ctx.generation` at the start; refuse to send if it changed (exit 4, nothing logged), and refuse while `ctx.identity_blocked` — exactly as `CaptureService._send`.
- **Ordering:** after Jira acknowledges a transition, `store.note_ack(issue.id)` happens before the re-read's `store.token()`, so an older background collection never moves the card back (§4.6).
- **Textual pinned `~=8.2.0`**; TUI tests via Pilot at 120×40 and 80×24; modal waits use `wait_for_screen` (tests/tui/test_board_render.py).
- Commits: small, conventional, ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; author identity is the repo-local `bcjdk` noreply (never change git config). Run `uv run pytest`, `uv run ruff check`, `openspec validate jbench-mvp` before each commit.

## Review Focus

1. **Target typed loosely** — `done`, ` in progress `, `IN REVIEW`, an NFD-encoded accent: matched case-insensitively (casefold + NFC, outer spaces ignored), exactly, never by prefix or fuzzy match. Test: Task 3 `test_match_casefold_nfc_exact_only`.
2. **An issue with no transitions available to you** (closed workflow end, or no Transition Issues permission — Jira returns an empty list) — exit 6 saying none are available and that permission may be the cause; nothing logged. Test: Task 5 `test_no_transitions_available_exit_6`.
3. **A transition whose screen requires a field jbench can't fill** (user picker, or `assignee`) — nothing sent, exit 3, message names the field and gives `jbench open KEY`. Test: Task 5 `test_unsupported_transition_field_nothing_sent`.
4. **A workflow post-function moves the issue on** (Resolve → Done, then automation → Closed) — the result is `confirmed` with the real status and a note; the card shows the real status, never the expected one. Test: Task 5 `test_post_function_moves_on_reports_real_status`.
5. **Quit or ctrl+c while a transition is in flight** — the op ends `unknown` (exit 10 / `?` mark), is surfaced on next start, and is never resent without the user choosing again. Test: Task 5 `test_cancel_after_send_is_unknown`, Task 8 `test_quit_during_transition_surfaces_on_restart`.

## Decisions made in this plan (builder calls)

Status: T1–T10 agreed by the human 2026-12-21. Adversarial review by an independent model (GPT Sol), 2026-12-21: six MAJOR findings, all accepted and fixed in this plan; second pass the same day: two MAJOR and one MINOR, all accepted and fixed; third pass: one MAJOR (cancellation in both interfaces), accepted and fixed, replacing the second-pass cancellation fix (record: `2026-12-20-jbench-slice-4a-adversarial-review.md`). T3, T5 and T7 below were amended accordingly. Approved by the human 2026-12-21 for implementation (subagent-driven).

- **T1 No matching transition → exit 6** (`no_such_transition`), message lists the available ones (`Resolve → Done, Close → Done`); an empty list says "no transitions are available to you for DEMO-123 (it may be at the end of its workflow, or you lack permission)". The design says "error naming available transitions" without a code; 6 ("not found") fits better than 2 (the input is well-formed) or 8 (Jira was never asked).
- **T2 JSON for `status`/`done` (public contract addition, §4.7):** `{op, state, key, url, project, from, to, status}` — the transition analogue of create's six keys; `status` is the status read back from Jira (or observed). `assignee` is omitted (not applicable).
- **T3 `done KEY`** = `status` restricted to transitions whose destination is in the Done status category: exactly one → executes; several → picker / exit 3; none → exit 6. If any available transition has an unrecognised status category, `done` never auto-runs (picker / exit 3) — even when it is the only transition — so data jbench can't read never narrows a choice to one (review finding 6, second-pass finding 1).
- **T4 Target matching:** exact match (casefold + NFC, outer spaces stripped) on the destination status name; only if none matches, on the transition name. `status DEMO-1 In Progress` joins unquoted words with one space. Several matches → picker (interactive) / exit 3 listing them.
- **T5 An earlier unresolved transition of the same issue is settled first, by a read:** before a new status change of KEY, each unresolved `transition` op for KEY is reconciled against the freshly read issue (status = its target → `observed`; other status ≠ its from → `observed`); if the issue is still in the op's from-status, the old op is marked `abandoned reason=superseded` only if the new op reached `sent` (slice-3 rule R9), and only after the new op's outcome line is durable, before the confirm read, outside the lock (Task 5 step 7a; review finding 1). No `--new-despite-unknown` for transitions: the user has just chosen from fresh data.
- **T6 No extra field round after a 400** (unlike create, §6.6 "incomplete createmeta"): transition screens come with their fields in the same response, so a 400 that is not a conflict is shown verbatim (sanitized), exit 8.
- **T7 Conflicts:** (a) the fresh read at the start differs from the card → the card is updated and the note `DEMO-123 changed in Jira: now Done` is shown; the picker is built from fresh data. (b) If any prompt was shown, the status is re-read just before sending; a change → conflict. (c) A 400/409 on the POST → the rejection is logged first, then a re-read outside the lock; status ≠ from → an extra `rejected reason=conflict status=<now>` line, card updated; a failed re-read keeps the original rejection (review finding 2). In (b)/(c): interactive → note and re-offer the picker from fresh data (always the picker, even if a target was given), at most 3 rounds; non-interactive → exit 7 listing the now-available transitions.
- **T8 Status marks:** in-flight and uncertain transitions are an overlay on the existing card's top-right badge: `◌ → Done` (sent), `? → Done` (unknown, bottom edge `r reconcile · x dismiss`), `→ Done unconfirmed` (acked), `≈ Done` (observed). A confirmed transition just updates the card. `≈` marks clear on the next complete collection or `x`; `x` never forgets the op (it stays in the log and `log pending`).
- **T9 Transition fields** are classified with the capture rules (§6.6) but without capture's "jbench sets this" exclusions: a required `assignee`/`reporter` on a transition screen is unsupported (jbench doesn't set them there).
- **T10 Carry-over decision (cross-process pending):** an operation in flight in another process shows as `?` in a newly started workspace until reconciled; jbench does not reconcile automatically on start (it would race the other process's own outcome line). Documented in troubleshooting.

## Requirement → task traceability

| Requirement | Task |
|---|---|
| Entry: `keys_of_other_ops` only counts creates; outcome lines carry the action; reconcile's `acked` append via `_logged`; unresolved transitions rendered in warnings and `log pending` | 1 |
| Adapter: list transitions with fields, perform a transition; fake workflow, stale ids, failure modes (V14, V32–V34) | 2 |
| §3.7 only Jira-available transitions; target / `done` matching; field classification for transitions | 3 |
| §3.8 overlay on confirmed state; status marks on cards | 4 |
| §4.5 lifecycle, §6.6 required fields, §6.7 log lines, §4.6 conflicts, T5 supersede | 5 |
| §4.7 `status`/`done` commands, JSON, exit codes, interrupt after send | 6 |
| §6.5 transition reconciliation (`observed`), `reconcile OP` for transitions | 7 |
| §3.7 board `s`, card menu, marks, `r`/`x`, recovery on start, help | 8 |
| AC10; docs, register, spec deltas, tracker | 9 |

---

### Task 1: Entry conditions and log plumbing for a second write action

**Files:**
- Modify: `src/jbench/actionlog.py`, `src/jbench/services/capture.py`, `src/jbench/services/reconcile.py`, `src/jbench/cli/main.py`, `src/jbench/cli/render.py`
- Test: `tests/test_actionlog.py`, `tests/services/test_reconcile.py`, `tests/cli/test_capture_commands.py`, `tests/cli/test_render.py`

**Interfaces:**
- Produces:
  ```python
  ActionLog.keys_of_other_ops(exclude_op: str) -> set[str]   # now: only lines with action=create
  async def capture._append(log, op, state, *, action: str = "create", **fields) -> None
  async def capture._outcome(log, op, state, *, action: str = "create", **fields) -> None
  def describe_op(r: OpRecord) -> str   # in cli/render.py; used by warnings and `log pending`
  #   create:     'create "Draft rollback" in DEMO'
  #   transition: 'transition DEMO-123 "In Progress" → Done'
  ```
- `reconcile.reconcile`: the two `_append(log, op, "acked", key=…, reason=…)` calls after a marker match or user pick go through a helper that, on `OSError`, still calls `confirm` and adds the warning `"<KEY> found; the action log could not be updated"` (carry-over item; today it exits 1 without naming the key).

- [ ] **Step 1: Failing tests**

```python
def test_keys_of_other_ops_ignores_transition_lines(tmp_path): ...   # create op A key=DEMO-1; transition op B key=DEMO-1 -> {"DEMO-1"} only via A; with only B -> set()
async def test_append_writes_given_action(tmp_path): ...             # action="transition" lands in the line
async def test_reconcile_marker_match_log_failure_keeps_key(): ...   # append raises OSError -> result has key, warning names it, exit 0/12 not 1
def test_unresolved_warning_describes_transition(): ...              # 'operation X (transition DEMO-123 "In Progress" → Done) has an unknown outcome — run jbench reconcile X'
def test_log_pending_human_shows_transition(): ...                   # line has op, unknown, transition, DEMO-123, "In Progress" → Done
```
- [ ] **Step 2: Run** `uv run pytest tests/test_actionlog.py tests/services/test_reconcile.py tests/cli -q` — the new tests fail.
- [ ] **Step 3: Implement** the interfaces above. `log pending --json` is unchanged (`OpRecord`s).
- [ ] **Step 4: Run** the same command, then the full suite — pass.
- [ ] **Step 5: Commit** `refactor: action log and warnings handle transition operations`

---

### Task 2: Adapter — list and perform transitions

**Files:**
- Modify: `src/jbench/models.py`, `src/jbench/jira/adapter.py`, `src/jbench/jira/rest.py`, `src/jbench/jira/fake.py`
- Test: `tests/jira/test_rest_client.py`, `tests/jira/test_contract.py` (both adapters), `tests/jira/test_fake.py`

**Interfaces:**
- Produces:
  ```python
  class TransitionMeta(_Frozen):          # models.py
      id: str; name: str; to_status: str
      to_category: Literal["new", "indeterminate", "done", "unknown"]
      fields: list[FieldMeta] = []
  # JiraAdapter
  async def transitions(self, key: str) -> list[TransitionMeta]
  async def transition_issue(self, key: str, transition_id: str, fields: dict) -> None
  ```
- REST: `GET /rest/api/3/issue/{quote(key)}/transitions?expand=transitions.fields` (idempotent). Each `fields` entry is keyed by field id → `field_from_json({**v, "fieldId": k})`. `to.statusCategory.key` outside the three known keys (or missing) → `"unknown"` (valid data; see `match` for `done`). **No partial lists:** a non-dict entry, a missing or non-string `id`, `name` or `to.name`, or a malformed `fields` value makes the whole response unreadable → `JbenchError(NETWORK, "bad_response", "Jira returned an unreadable response")` (exit 11, nothing sent), never a shorter choice set. `POST` same path (idempotent=False), body `{"transition": {"id": tid}}` plus `"fields": fields` only when non-empty. 204 → `None`. A 2xx with an unreadable body raises `ack_unreadable` in `_map`; for transitions that still means Jira applied it, so `transition_issue` catches `ACKED_DETAILS_UNAVAILABLE` and returns `None`.
- FakeJira:
  ```python
  FakeJira(..., workflow: dict[str, list[TransitionMeta]] | None = None)  # keyed by current status name
  fake.transition_outcome: Literal["ok", "lost_before", "lost_after"] = "ok"   # resets to "ok" after one call
  fake.transitioned: list[tuple[str, str, dict]]                            # (key, transition id, fields)
  def fake.move(key: str, status: str, category: str) -> None              # "another user" changed it
  fake.post_functions: dict[str, dict] = {}   # transition id -> Issue field overrides applied after it,
                                              # e.g. {"assignee_account_id": ME} or {"status": "Closed"}
  ```
  `transitions(key)` returns `workflow.get(issue.status, [])`; `transition_issue` with an id not in that list raises `JbenchError(REJECTED, "rejected", "Jira rejected the request: Transition id 'X' is not valid for this issue.", field_errors={})`; missing required fields → `REJECTED` with `field_errors={fid: "<name> is required"}`; otherwise sets `status`, `status_category`, `updated=now`. `lost_before` raises `unknown_outcome("?")` before applying, `lost_after` after applying. `fail_next`/`delay` apply as for every method.
- `DEFAULT_WORKFLOW` in `tests/helpers.py`: To Do → [Start → In Progress]; In Progress → [Resolve → Done (requires Resolution: Fixed/Won't Do), Close → Done, Back to To Do → To Do]; In Review → [Resolve → Done, Back to To Do → To Do]; Done → [].

- [ ] **Step 1: Failing tests** — REST: `transitions` parses id/name/to/category/fields from a docs-shaped fixture (incl. `resolution` with `allowedValues`), quotes the key; `test_malformed_transition_entry_makes_list_unreadable` (parametrised: non-dict entry, missing `id`, missing `to.name`, malformed `fields`) raises `bad_response` and returns no partial list; a missing `statusCategory` gives `"unknown"`; `transition_issue` sends exactly `{"transition": {"id": "31"}}` with no `fields` key when empty; 204 → None; 400 → `REJECTED` with `field_errors`; 409 → `CONFLICT`; connection drop after send → `UNKNOWN_OUTCOME` (no retry: one request recorded); 2xx with junk body → returns None. Contract (both adapters): listing reflects the current status; an id from another status is rejected and changes nothing; required field missing is rejected. Fake: `move` changes what `transitions` returns; `lost_after` applies then raises.
- [ ] **Step 2: Run** `uv run pytest tests/jira -q` — fail.
- [ ] **Step 3: Implement** as above.
- [ ] **Step 4: Run** `uv run pytest tests/jira -q`, then the full suite — pass.
- [ ] **Step 5: Commit** `feat(jira): list and perform transitions; fake workflow with stale ids and lost responses`

---

### Task 3: Transition selection — matching, labels, field classification

**Files:**
- Create: `src/jbench/services/transition.py` (pure part only in this task)
- Modify: `src/jbench/services/fields.py`
- Test: `tests/services/test_transition_match.py`, `tests/services/test_fields.py`

**Interfaces:**
- Produces:
  ```python
  def normalise_target(v: str) -> str                    # strip, NFC, casefold
  class Match(NamedTuple):
      cands: list[TransitionMeta]
      auto: bool          # may run cands[0] without asking; the ONLY gate for an unprompted write
  def match(transitions: list[TransitionMeta], target: str | None, done: bool) -> Match
  #   target None and not done -> all, auto False (always the picker / exit 3);
  #   done -> to_category == "done", auto = exactly one AND no transition has to_category "unknown";
  #   if ANY transition has to_category "unknown", done returns all of them with auto False
  #   (picker / exit 3 "jbench can't tell which transitions lead to Done for DEMO-123: …"),
  #   including when that is a single transition (second-pass finding 1);
  #   target -> exact on to_status, else exact on name (T4), auto = exactly one;
  #   done and target together are not allowed (request validator)
  def label(t: TransitionMeta, specs: list[FieldSpec]) -> str
  #   "Resolve → Done (needs: Resolution)" / "Close → Done"  (sanitized)
  def available_text(transitions: list[TransitionMeta]) -> str   # "Resolve → Done, Close → Done" or "none"
  fields.classify(fields: list[FieldMeta], skip: frozenset[str] = JBENCH_SET) -> tuple[list[FieldSpec], list[FieldMeta]]
  ```
- [ ] **Step 1: Failing tests**

```python
def test_match_by_destination_status(): ...          # "Done" -> [Resolve, Close]
def test_match_falls_back_to_transition_name(): ...  # "Resolve" -> [Resolve]
def test_match_casefold_nfc_exact_only(): ...        # " in progress " matches; "In Prog" doesn't; NFD "Re\u0301view" matches "Réview"
def test_done_selects_done_category(): ...
def test_done_refuses_when_a_category_is_unknown(): ...  # Resolve(done) + Close(unknown) -> both returned, auto False
def test_done_single_unknown_category_not_auto(): ...    # only Back to To Do (category missing) -> one cand, auto False
def test_auto_only_for_single_exact_match(): ...         # target one match -> auto; no target, one transition -> not auto
def test_label_lists_required_fields(): ...
def test_classify_without_skip_flags_assignee_unsupported(): ...   # T9
def test_label_is_literal_text(): ...                # name "[b]x[/b]" stays literal after sanitize
```
- [ ] **Step 2–4:** `uv run pytest tests/services/test_transition_match.py tests/services/test_fields.py -q` fail → implement → pass; full suite.
- [ ] **Step 5: Commit** `feat: transition matching by status or name, labels, field classification`

---

### Task 4: Store and board model — status marks

**Files:**
- Modify: `src/jbench/store.py`, `src/jbench/tui/board_model.py`
- Test: `tests/test_store.py`, `tests/tui/test_board_model.py`

**Interfaces:**
- Produces:
  ```python
  class StatusMark(BaseModel, frozen=True):          # store.py
      op: str; key: str
      state: Literal["sent", "unknown", "acked", "observed"]
      to_status: str; status: str | None = None      # status: the observed one
  BoardStore.set_mark(m: StatusMark) -> None          # keyed by issue key; notifies
  BoardStore.drop_mark(key: str) -> None
  # set_mark/drop_mark record _mark_changed[key] = self._token() (strictly increasing)
  BoardStore.recover_mark(token: float, m: StatusMark) -> bool
  #   startup recovery only: installs m only if m.key's mark has not changed at or after `token`
  #   (token taken before the log read); else does nothing and returns False (second-pass finding 2)
  BoardStore.marks() -> dict[str, StatusMark]
  # apply_collection: a complete collection drops marks in state "observed" (T8)
  CardModel.mark: StatusMark | None = None            # board_model.py
  build_lanes(issues, view, pending=(), names={}, marks: Mapping[str, StatusMark] = {}) -> list[LaneModel]
  # LaneModel.signature includes (mark.op, mark.state, mark.status) per visible card
  ```
- [ ] **Step 1: Failing tests** — set/drop/notify; complete collection clears `observed` but keeps `unknown`/`sent`; partial collection keeps all; `build_lanes` attaches the mark by key; signature changes when a mark's state changes; `test_recover_mark_skips_newer_change` (set_mark or drop_mark after the token -> recover_mark returns False, mark unchanged; no change -> installed).
- [ ] **Step 2–4:** `uv run pytest tests/test_store.py tests/tui/test_board_model.py -q` fail → implement → pass.
- [ ] **Step 5: Commit** `feat(store): status marks overlay for in-flight and uncertain transitions`

---

### Task 5: Transition service — lifecycle, fields, conflicts, supersede

**Files:**
- Modify: `src/jbench/services/transition.py`, `src/jbench/requests.py`, `src/jbench/results.py`
- Test: `tests/services/test_transition.py`

**Interfaces:**
- Consumes: Task 1 (`_append`/`_outcome` with `action=`), 2 (adapter), 3 (`match`, `label`, `classify(skip=frozenset())`), 4 (`StatusMark`); capture's `classify(exc)` outcome table (not `_acked_error`/`_rejected_on_cancel` themselves: their texts are create-specific; the transition service follows the same pattern with its own messages, see the cancellation rule in step 7).
- Produces:
  ```python
  class StatusRequest(CommandRequest):        # requests.py
      needs = "write"; key: str; target: str | None = None; done: bool = False
      # key: same validator as ShowRequest (extract `_issue_key`); target: strip, 1–255 chars, no control
      # characters -> USAGE "invalid_target"; done with a target -> USAGE
  class TransitionResult(BaseModel):          # results.py
      op: str; state: Literal["confirmed", "acked", "acked-inaccessible", "observed"]
      key: str; url: str | None; project: str
      from_status: str; to_status: str; status: str | None
      notes: list[str] = []; warnings: list[str] = []
  class TransitionService:
      def __init__(self, ctx: AppContext)
      async def change(self, req: StatusRequest, ui: Ui) -> TransitionResult
  async def confirm_transition(ctx: AppContext, op: str, key: str, from_status: str,
                               to_status: str) -> TransitionResult
  def place(ctx: AppContext, token: float, issue: Issue) -> None
  #   the one way a transition path puts a read issue on the board (rule of Syncer._reread,
  #   sync.py:185-201): no store -> nothing; issue.assignee_account_id == the configured account
  #   -> store.apply_issue(token, issue); else store.remove(issue.id).
  #   Every caller takes token = store.token() BEFORE the get_issue it passes in.
  ```
- Flow of `change`:
  1. `gen = ctx.generation`. `token = store.token()` (when there is a store), then read `issue = get_issue(key)` (404 → exit 6) and `ts = transitions(issue.key)`. If Jira returned a different key (moved issue), note `DEMO-1 is now OPS-7` and use `issue.key`. If the store holds a card for `issue.id` whose status differs → `store.update_issue(token, issue)` and note `changed in Jira: now <status>` (T7a).
  2. T5: settle unresolved `transition` ops for this key from `issue` (log `observed status=` where applicable, notes `earlier change <op>: now <status>`); remember the ones still at their from-status as `superseded`.
  3. `cands, auto = match(ts, req.target, req.done)`. Empty → `no_such_transition` exit 6 (T1, incl. the empty-list text). `auto` → `cands[0]` (the only path to a write without a choice). Otherwise (several, no target, or `done` with an unknown category — even a single candidate) → interactive `ui.choose(f"{key} · {issue.status} → ?", [label(...) …])`; non-interactive → `NEEDS_INPUT` exit 3 `ambiguous_transition`, message lists them, `extra["transitions"] = [{"id", "name", "to"}]`.
  4. Fields: `classify(t.fields, skip=frozenset())`; unsupported → exit 3 `unsupported_fields`: `the transition 'Resolve' of DEMO-123 needs fields jbench can't fill (Approver); change it in Jira: jbench open DEMO-123`. Supported required → one `ui.ask_fields(f"{key} → {t.to_status}", specs, values)` (values cached per `(key, t.id)` for the session); serialize.
  5. T7b: if step 3 or 4 prompted, re-read the status; changed → conflict handling (below).
  6. `_send` (same shape as `CaptureService._send`, `action="transition"`): under `write_lock`, generation/identity checks, log `sent key from transition to` (fsynced), `store.set_mark(StatusMark(state="sent"))`, `ctx.sent_ops.append(op)`, POST. **One rule:** `_send` writes exactly one outcome line for every result before it releases the lock — `acked`; `rejected reason=<category>` (`conflict` for a 409, `rejected` for a 400, the capture reasons otherwise; the `sent` mark is dropped); or `unknown reason=…` — exactly as `CaptureService._send` (`capture.py:319–333`). Everything in step 7 after that line runs outside `write_lock`.
  7. Outcomes via capture's `classify`, each already logged by `_send`: success → mark `acked`, then `confirm_transition` → `note_ack(issue.id)` → token → `get_issue` → log `confirmed status=<now>` → `place(ctx, token, issue)` (board membership follows the returned assignee: a post-function may assign it to me or away from me) → drop mark; status ≠ `to` → note `Jira moved it on to <status>`; not mine → note `DEMO-123 is now unassigned` / `… assigned to someone else, so it left your board`. Accepted edge: `place` decides by assignee only (as `Syncer._reread`), and `Issue` has no category-change date, so a change within the Done category of an issue finished more than 7 days ago shows it in DONE until the first complete refresh after ack retention (≤10 min). The first read in step 1 (T7a) stays `update_issue`, like `show`/preview: before a write, cards are refreshed, never added or removed. Re-read `PERMISSION`/`NOT_FOUND` → `acked-inaccessible`; other errors → stays `acked` + warning (exit 12). `REJECTED`/`CONFLICT` (rejection already logged by `_send`) → conflict check, a read outside the lock: `token = store.token()`, then `get_issue`. Status ≠ from → append `rejected reason=conflict status=<now>` (best-effort: an `OSError` is ignored, the rejection is already durable; last line wins, so the CLI's interrupt path then exits 7), `place(ctx, token, issue)`, conflict handling (step 8). Status = from → raise Jira's message sanitized (T6), exit 8 (7 for a 409). The read fails, is refused or times out → raise the original rejection (exit 7 for a 409, else 8) with the note `could not re-read DEMO-123 to check whether it changed: …`. The read is cancelled → the rejection stands (cancellation rule below: exit 7/8, never 10 or 130). Unknown (incl. `asyncio.CancelledError`) → (`unknown reason=…` logged by `_send`) mark `unknown`, raise `unknown_outcome(op)` with `op` in extra (never 130). Not sent / rate limited / auth → `rejected` with the capture reasons, mark dropped.
     **Cancellation rule (third-pass finding 1; replaces the second-pass rule):** `change` tracks `last`, the latest outcome this command wrote to the log (`None` until `_send` logs one; rounds after a conflict keep the earlier rejection until a new op logs its own). One `except (asyncio.CancelledError, Cancelled)` around the whole flow — Ctrl+C in either interface (task cancellation) and a dismissed prompt (TUI Escape, CLI Ctrl-C/click `Abort` → `errors.Cancelled`) alike — maps by `last`, `raise … from None`, as capture's `_acked_error`/`_rejected_on_cancel` do:
     - `None` (nothing sent) → re-raise unchanged (exit 130 / console "cancelled" and the line back, as today).
     - `acked` → `JbenchError(ACKED_DETAILS_UNAVAILABLE, "acked", "Jira accepted the change of DEMO-1 to Done; its new status was not read — don't change it again; check it with jbench show DEMO-1", op=op)`, exit 12; the mark stays `acked`.
     - `rejected` → the rejection (`REJECTED_EXIT`: 7 for `conflict`, else 8) with `Jira rejected the status change (<reason>); nothing changed` — includes cancelling the picker re-offered after a conflict.
     - `unknown` → `unknown_outcome(op)` with `op` in extra, exit 10 (a cancellation during the POST is this case, as for creates).
     Both interfaces already render a `JbenchError`; the board already treats 12 as "the write happened" and 10 as "don't reopen" (`board.py:736–740`). After `confirmed` is logged nothing in the service awaits, so "cancelled while confirmed" cannot arise inside it.
  7a. Supersede (T5): right after the new op's outcome line is durable — after `_send` returns or raises with an outcome logged, before the confirm read or the conflict check — outside `write_lock`, and only if the new op reached `sent`: log `abandoned reason=superseded` for each remembered old op (same shape as `reconcile._create_again`). Ordering after the outcome line is what finding 1 required; doing it before the confirm read leaves a single cancellable window after an ack (third-pass finding 1). An `OSError` there → warning `could not mark OP as superseded in the action log`, result unchanged, the old op stays unresolved (safe: its reconcile only reads). A cancellation there is mapped by the cancellation rule (`acked` → exit 12, etc.) and never changes the new op's logged outcome.
  8. Conflict handling (T7): interactive and fewer than 3 rounds → note `DEMO-123 changed in Jira: now <status>` and restart at step 1 forcing the picker; otherwise `JbenchError(CONFLICT, "changed_in_jira", "DEMO-123 changed in Jira (now Done); available: …")` exit 7.

- [ ] **Step 1: Failing tests** (FakeJira with `DEFAULT_WORKFLOW`, `ScriptedUi`, tmp log)

```python
async def test_status_with_target_confirms_and_logs_in_order(): ...  # sent (with from/transition/to) before the fake saw the POST; acked; confirmed status=Done; project unchanged (spec: no implicit project moves)
async def test_picker_lists_only_available_transitions(): ...       # AC10: options == labels of workflow["In Progress"]
async def test_no_such_transition_lists_available_exit_6(): ...     # "Archived"; nothing logged
async def test_no_transitions_available_exit_6(): ...               # Done -> []; message mentions permission
async def test_ambiguous_non_interactive_exit_3_lists_both(): ...   # "Done" -> Resolve, Close
async def test_done_with_one_done_transition_executes(): ...
async def test_done_single_unknown_transition_needs_choice(): ...  # one transition, category missing: --no-input -> exit 3, no POST; interactive -> ui.choose called
async def test_malformed_metadata_never_turns_ambiguous_into_write(): ...  # RestJira + respx: two Done transitions, one without id; status KEY Done --no-input -> exit 11, no POST
async def test_required_resolution_asked_once_then_sent(): ...      # payload fields == {"resolution": {"id": "1"}}
async def test_unsupported_transition_field_nothing_sent(): ...     # exit 3, no "sent" line, message has "jbench open DEMO-123"
async def test_stale_card_updated_before_picker(): ...              # store says In Progress, Jira says In Review: note + picker from In Review
async def test_changed_between_prompt_and_send_reoffers(): ...      # fake.move during ask_fields; picker shown again; one POST total
async def test_rejected_by_jira_after_change_is_conflict_exit_7(): ...  # non-interactive; log rejected reason=conflict status=Done
async def test_plain_400_is_verbatim_exit_8(): ...
async def test_conflict_read_fails_keeps_rejection(): ...           # re-read times out / 403: exit 8 with the note; last logged state rejected; no mark left
async def test_conflict_read_cancelled_keeps_rejection(): ...       # CancelledError during the re-read -> JbenchError exit 7 (409) / 8; last logged state rejected
async def test_lock_released_before_followup_reads(): ...           # fake get_issue asserts not ctx.write_lock.locked() on the conflict, confirm and supersede paths
async def test_post_function_assigns_to_me_adds_card(): ...         # unassigned, off the board; Start assigns me -> card in IN PROGRESS
async def test_post_function_reassigns_elsewhere_removes_card(): ...  # on the board; Resolve assigns someone else -> card gone, "left your board" note
async def test_post_function_moves_on_reports_real_status(): ...    # fake applies Done then Closed
async def test_cancel_after_send_is_unknown(): ...                  # fake.delay + cancel -> exit 10, state unknown, mark "?"
async def test_lost_after_is_unknown_never_resent(): ...            # one POST recorded
async def test_ack_then_failed_read_is_acked_exit_12(): ...
async def test_outcome_rows(row): ...                               # parametrised over capture.classify's table
async def test_identity_changed_before_send(): ...                  # generation bump -> exit 4, nothing logged
async def test_earlier_unknown_transition_superseded_after_new_sent(): ...  # T5: abandoned line after the new op's outcome line
async def test_cancel_while_marking_superseded_keeps_new_outcome(): ...    # cancel during the abandoned append: JbenchError exit 12 with op; new op's last state acked, never sent
async def test_cancel_during_confirm_read_is_acked_exit_12(): ...         # CancelledError in the confirm get_issue -> exit 12, op in extra, mark stays acked, no further POST
async def test_cancelled_conflict_picker_keeps_rejection_exit_7(): ...    # 409, re-offered picker raises errors.Cancelled -> exit 7 "rejected the status change", not 130
async def test_cancel_before_send_propagates_unchanged(): ...             # Cancelled from the first picker / CancelledError before sent -> re-raised as is, no log line
async def test_superseded_log_failure_is_warning_only(): ...               # OSError on the abandoned append: result confirmed + warning; old op still in unresolved()
async def test_earlier_unknown_transition_observed_when_target_reached(): ...
async def test_moved_issue_uses_new_key_with_note(): ...
```
- [ ] **Step 2: Run** `uv run pytest tests/services/test_transition.py -q` — fail.
- [ ] **Step 3: Implement** as above.
- [ ] **Step 4: Run** it, then the full suite — pass.
- [ ] **Step 5: Commit** `feat: transition service with operation lifecycle, required fields and conflict handling`

---

### Task 6: `status` and `done` commands, rendering, exit codes

**Files:**
- Modify: `src/jbench/cli/commands.py`, `src/jbench/executor.py`, `src/jbench/cli/render.py`, `src/jbench/cli/main.py`, `src/jbench/tui/rich_render.py`
- Test: `tests/cli/test_status_commands.py` (create), `tests/cli/test_render.py`

**Interfaces:**
- CLI: `status KEY [TARGET]...` (argument named `key` so console completion offers issue keys; TARGET words joined with one space) and `done KEY`; both with `--json`, `--links`, `--no-input`. Executor registers `StatusRequest → TransitionService(ctx).change`.
- Human output: `DEMO-123  In Progress → Done` (key linked via the resolver), then notes; `(acked)` / `(acked-inaccessible)` suffix as for creates; observed: `DEMO-123 is Done (observed — jbench cannot prove its own change did it)`.
- JSON (T2): exactly `{op, state, key, url, project, from, to, status}`.
- `_exit_code`: `TransitionResult` in `acked`/`acked-inaccessible` → 12; `confirmed`/`observed` → 0.
- `_interrupted_write` only runs for a `KeyboardInterrupt` that escapes the service (the service maps its own cancellations, Task 5 cancellation rule) — in practice a Ctrl-C during `_close` after the command finished. `_interrupted_write(ctx) -> WriteResult | TransitionResult | JbenchError | None`, by the op's `action`: for `transition`, a `TransitionResult` from the log (`confirmed`/`acked*`; `from`/`to` from the `sent` line, `status` from the `confirmed` line) or the unknown-outcome error; `rejected reason=not_sent` → None (130); other rejections → `JbenchError(REJECTED_EXIT.get(reason, 8), "rejected", "Jira rejected the status change (<reason>); nothing changed")` (creates keep today's wording). Its caller in `main()` (`cli/main.py:141–147`) renders both result types: `isinstance(outcome, (WriteResult, TransitionResult))` — anything else would reach `render_error`, which needs error attributes.
- Console: `status`/`done` run in the console unchanged (parity); add both to `help` output order next to `add`/`sub`.

- [ ] **Step 1: Failing tests** — `jbench status DEMO-1 Done --json` stdout is exactly the eight keys; `jbench status DEMO-1 In Progress` (unquoted) matches; `jbench status demo-1 done` normalises; `jbench status DEMO-1 --no-input` exits 3 and lists transitions on stderr; `jbench done DEMO-1` with two Done transitions and `--no-input` exits 3; `jbench status "DEMO-1;x"` exits 2 before any token lookup; `jbench status DEMO-1 $'Do\x01ne'` exits 2; a SIGINT during a slow POST (`fake.delay`, real `asyncio.run`) exits 10; SIGINT during the confirm read (fake delays it) exits 12 with the acked message on stderr (`test_sigint_during_confirm_read_exit_12`), and with `--json` the error object carries `op` (`test_sigint_during_confirm_read_json_error_has_op`); SIGINT during the conflict re-read after a 409 exits 7 with "rejected the status change" (`test_sigint_after_conflict_rejection_exit_7`); Ctrl-C at the CLI's re-offered conflict picker (click `Abort`) exits 7, not 130 (`test_ctrl_c_in_conflict_picker_exit_7`); Ctrl-C at the first picker, before anything is sent, exits 130 (`test_ctrl_c_in_picker_before_send_exit_130`); SIGINT during close after `confirmed` prints the result on stdout and exits 0 (`test_sigint_during_close_after_confirmed_prints_result`, the `_interrupted_write` path); the existing create interrupt tests stay green; console `status DEMO-1 Done` gives the same `TransitionResult` as the CLI (AC4 pattern); no ESC bytes in `--json`.
- [ ] **Step 2–4:** `uv run pytest tests/cli -q` fail → implement → pass; full suite.
- [ ] **Step 5: Commit** `feat(cli): status and done commands with JSON and exit codes`

---

### Task 7: Reconcile uncertain transitions

**Files:**
- Modify: `src/jbench/services/transition.py`, `src/jbench/services/reconcile.py`
- Test: `tests/services/test_transition_reconcile.py` (create)

**Interfaces:**
- Produces:
  ```python
  async def reconcile_transition(op: OpRecord, *, ctx: AppContext, ui: Ui) -> TransitionResult
  # reconcile.run(op_id, ctx, ui): action "transition" -> reconcile_transition; "create" as today;
  # anything else -> USAGE as today
  ```
- Algorithm (§6.5): `acked` → retrieval only (`confirm_transition`). `sent`/`unknown` → `token = store.token()`, then `get_issue(key)` (404/403 → card untouched, stays unknown, exit 10 with the reason); every successful read is first put on the board with `place(ctx, token, issue)` (Task 5), then marked: status = `to` → log `observed status=`, mark `observed`, result `observed` (exit 0). Status = `from` → stays unknown: interactive `ui.choose("DEMO-123 is still In Progress. Change its status now?", ["Choose from the current transitions", "Decide later"])` → first runs `TransitionService.change(StatusRequest(key=…), ui)` (T5: the old op is marked `superseded` in step 7a, after the new op's outcome is logged); non-interactive → exit 10 `still in "In Progress" — run jbench status DEMO-123 to choose again`. Anything else → log `observed status=<now>`, mark `observed`, result `observed`; interactive also offers `["Choose a new status", "Leave it"]`.
- `reconcile` never holds `write_lock` while calling `TransitionService.change`.

- [ ] **Step 1: Failing tests**

```python
async def test_unknown_reached_target_is_observed_not_confirmed(): ...   # write-safety scenario; log state=observed
async def test_unknown_still_at_from_stays_unknown_non_interactive(): ... # exit 10, no POST
async def test_unknown_still_at_from_user_resubmits_explicitly(): ...    # picker shown; new op sent; old op abandoned after it
async def test_unknown_elsewhere_is_observed_and_reoffers(): ...
async def test_acked_retry_retrieval_confirms(): ...
async def test_never_auto_retried(): ...                                  # every path: fake.transitioned grows only after a user choice
async def test_reconcile_dispatches_by_action(): ...
async def test_observed_updates_card_status_and_column(): ...            # store In Progress, Jira Done -> stored status Done, card drawn in DONE with "≈ Done"
async def test_reconcile_read_beats_older_refresh(): ...                 # begin_collection, reconcile read, then stale In Progress collection applied -> card stays Done
async def test_still_at_from_refreshes_card(): ...                       # stale summary in the store is replaced by the read
```
- [ ] **Step 2–4:** `uv run pytest tests/services/test_transition_reconcile.py tests/services/test_reconcile.py -q` fail → implement → pass; full suite.
- [ ] **Step 5: Commit** `feat: reconcile uncertain transitions by reading the issue (observed state)`

---

### Task 8: Board — `s`, card menu, marks, recovery

**Files:**
- Modify: `src/jbench/tui/board.py`, `src/jbench/tui/preview.py` (ContextMenu), `src/jbench/tui/app.py`, `src/jbench/tui/help.py`, `src/jbench/tui/console.py`
- Test: `tests/tui/test_transitions.py` (create)

**Interfaces:**
- Keys (board focus only): `s` on an issue card → `run_line(shlex.join(["status", KEY]))`, echoed `› status DEMO-123   (from board)`; busy console → the existing `BUSY_NOTE`; `s` on a pending create card → notice `not created yet`. ContextMenu: `Change status…` (id `status`) and `New subtask…` (id `child`, same as `N`) are enabled; the app routes them to the board actions.
- Marks: `status_badge(card)` returns the mark label first (T8 texts, `sanitize`d), role `pending` for sent, `uncertain` for unknown/acked, `muted` for observed; an `unknown` mark puts `r reconcile · x dismiss` on the bottom edge. Compact cards show the same badge. Board passes `store.marks()` to `build_lanes`.
- `r` on a card with an `unknown`/`acked` mark → `run_line("reconcile OP")`; `x` on a marked card → `store.drop_mark(key)` (not for `sent`). Existing `r`/`x` on pending create cards unchanged.
- App `_recover`: `token = store.token()` before the log is read; unresolved `transition` ops become `unknown` marks via `store.recover_mark(token, …)`, so a status change made while recovery was reading is never overwritten by an older op's mark (second-pass finding 2). Their keys need not be on the board yet (the mark shows once the card arrives); the start notice counts them with the creates, skipped or not (a skipped op is still listed by `log pending`).
- Help (`F1` on the board) lists `s`.
- Console `_fail` (third-pass finding 1): never puts the line back in the input when the error's code is `UNKNOWN_OUTCOME` (10) or `ACKED_DETAILS_UNAVAILABLE` (12) — the write may have happened or did, so offering it again invites a repeat. Same rule as the board's drafts (`board.py:736–740`). Applies to creates too (a cancelled acked `add` today refills the input): a small console UX change to existing behaviour, approved by the human 2026-12-21; no public contract changes.

- [ ] **Step 1: Failing tests** (FakeJira + `DEFAULT_WORKFLOW`, 120×40 unless noted)

```python
async def test_s_opens_picker_with_jira_transitions_and_echo(): ...   # PromptScreen options == labels; echo line
async def test_picking_moves_card_to_done_column(): ...
async def test_recovery_does_not_overwrite_newer_mark(): ...  # log has unknown op A on DEMO-1; recovery's log read held on an event while
                                                            # status DEMO-1 runs op B (supersedes A): B ends unknown -> after release the
                                                            # mark is B's and r reconciles B; B confirmed -> after release no mark
async def test_in_flight_mark_then_confirmed(): ...                   # fake.delay: badge "◌ → Done" then card in DONE, no mark
async def test_unknown_mark_r_reconciles_x_dismisses(): ...
async def test_quit_during_transition_surfaces_on_restart(): ...      # second app on same data dir: "? → Done" + notice
async def test_menu_change_status_and_new_subtask(): ...
async def test_s_does_not_fire_while_typing(): ...                    # AC6 for the new key
async def test_marks_readable_at_80x24(): ...                         # compact badge keeps the key and "?"
async def test_s_on_pending_create_card_refused(): ...
async def test_console_cancel_during_confirm_read_shows_acked(): ...  # Ctrl+C while the confirm read is delayed: acked message logged, input not refilled, mark stays acked
async def test_console_escape_on_conflict_picker_reports_rejection(): ...  # 409, Escape on the re-offered picker: "rejected the status change", not "cancelled"
async def test_console_cancel_before_send_restores_line(): ...      # Escape on the first picker: "cancelled" and the line back, as today
async def test_console_cancelled_acked_create_not_refilled(): ...   # create regression: Ctrl+C during the create's confirm read -> exit-12 message, input stays empty
```
- [ ] **Step 2–4:** `uv run pytest tests/tui/test_transitions.py -q` fail → implement → pass; full suite; manual run of `uv run python scripts/demo_workspace.py --interactive --readme` (give the demo `FakeJira` the default workflow) to check the picker and marks by eye.
- [ ] **Step 5: Commit** `feat(tui): change status from the board with in-flight and uncertain marks`

---

### Task 9: Acceptance, docs, register, specs, tracker

**Files:**
- Create: `tests/acceptance/test_slice4a.py`, `docs/superpowers/plans/2026-12-20-jbench-slice-4a-carryover.md`
- Modify: `README.md`, `docs/troubleshooting.md`, `docs/verification-register.md`, `docs/support-matrix.md` (Jira row: transitions mock-only), `openspec/changes/jbench-mvp/specs/workflow-transitions/spec.md`, `openspec/changes/jbench-mvp/specs/command-line-contract/spec.md`, `openspec/changes/jbench-mvp/tasks.md`, `scripts/demo_workspace.py` (workflow for the demo data), `docs/screenshots/readme-*.png` (only if the board's look changed)

- [ ] **Step 1: Acceptance tests** — one per AC10 clause, driving the CLI (`main`) and the workspace (Pilot) against FakeJira: `test_ac10_only_available_transitions_offered`, `test_ac10_invalid_target_lists_valid_ones`, `test_ac10_changed_in_jira_rejected_refreshed_reoffered`, `test_ac10_uncertain_observed`, `test_ac10_uncertain_still_unknown_never_auto_retried`.
- [ ] **Step 2: Run** `uv run pytest -q && uv run ruff check && openspec validate jbench-mvp` — all pass.
- [ ] **Step 3: Docs and specs.**
  - Register (status `assumed`): V14 (already listed) now used by `transitions`; new V32 "a successful transition returns 204 with no body"; V33 "a transition id that is no longer available is rejected with 400 (`errorMessages`), not 409, and changes nothing"; V34 "transition `fields` (with `expand=transitions.fields`) is a map keyed by field id with `required`, `schema`, `allowedValues`, `hasDefaultValue` as in createmeta".
  - Specs (OpenSpec deltas, after the human approved T1–T5): workflow-transitions gains scenarios for `done`, "no transitions available" (exit 6) and the stale-card note; command-line-contract gains the `status`/`done` JSON keys (T2). Keep each requirement under 500 characters (OpenSpec 2.4.1 warns above that).
  - README: `status`, `done`, board `s`, `r`/`x` on marked cards, Status section ("status changes work against a mock Jira; not yet used live"), roadmap minus transitions. Troubleshooting: "A status change says outcome unknown", "changed in Jira", T10.
  - Tracker `openspec/changes/jbench-mvp/tasks.md`: tick 5.2 (5.1 is ticked when the human approves this plan). Carry-over doc: decisions T1–T10 as accepted/changed at review, anything deferred.
- [ ] **Step 4: Commit** `test: slice 4a acceptance (AC10); docs, register and specs`
- [ ] **Step 5: Human gate** — stop. Report results, list anything unverified, and ask before any live-Jira check (target site, project, issue and transition must be approved explicitly; V32–V34 stay `assumed` until then).
