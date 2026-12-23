# jbench slice 4c Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix the board's draft handling around pending creates (a submitted draft leaves the
card), withdraw the dropped `jb` shorthand from every document, and prepare the FUT and the
0.2.0 release.

**Architecture:** Capture and reconcile report what actually happened to each console
execution through a per-execution report held in a `ContextVar` (never in `JbenchError.extra`,
whose keys reach the public JSON error — `cli/render.py:337–344`). The console gives every run
a unique `Execution`; the board keeps a snapshot per accepted submit, settles it once from the
report, and keeps uncertain snapshots per operation for preview and recovery notes. Nothing
changes a card's draft after submit except putting a not-created submission back on an empty
card.

**Tech Stack:** Python 3.12/3.13, Textual 8.2.x, pydantic, pytest (+ pytest-asyncio), respx,
uv, ruff, OpenSpec 2.4.1.

**Spec:** `docs/superpowers/specs/2026-12-23-jbench-slice-4c-design.md` (approved revision 4).
Read it first; its Part 1 tables are binding.

Revision 3 (after a second plan review: F1a buffered-reconcile finality, F1b execution lookup, F3 terminal-only failure, F5 completion seam). Revision 2 applied the first adversarial plan review (verdict rework: F1 cancelled-worker
overlap, F2 empty reports, F3 exception-aware recreate classification, F4 Task 2 test
migration, F5 barrier seam, F6 the two "unreadable" fixtures, F7 note op ids, F8 closeout
gates, plus the coverage table).

## Global Constraints

- Public contracts unchanged: exit codes (base design §4.7), JSON shapes of every command
  (`add`/`sub` six keys; the JSON error object), the action-log format. No new keys in
  `JbenchError.extra` (they are serialized into JSON errors).
- No live Jira calls. Tests use `FakeJira` / respx fixtures.
- Synthetic data only in code, tests and docs: `example.atlassian.net`, projects
  `DEMO`/`OPS`/`WEB`, `user@example.com`. No real hosts, names, emails, keys or local paths.
- Untrusted text is rendered as `rich.text.Text`, never markup. Console notes and the `?`
  preview escape control and bidi characters visibly (Task 4's `visible()`), keep `\n`.
- Snapshot and recovery output (console notes, the `?` preview) appears only in the console
  scrollback and the preview — never in command history, the action log, the cache or any
  file. (Typed console lines, including `--field` values, stay in history as today; that
  established behaviour is not changed.)
- The approved overlapping-cancellation behaviour stays: a cancelled worker stops counting as
  busy before it unwinds (`console.py:235–239`, `tests/tui/test_poc.py:421–445`).
- Test first: show each new test failing before the fix (paste the RED output in the report).
  Ordering tests use explicit barriers (`asyncio.Event`), never sleeps.
- Commits authored by the repo-local identity (do not change git config); messages end with
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. No push, no stash.
- Every task ends with `uv run pytest -q` (~3.5 min), `uv run ruff check`,
  `openspec validate jbench-mvp` (only the three existing length warnings).

## Review Focus

1. A late completion arriving after the board was unmounted or the app is quitting: no crash,
   no note, no restore (`write_done` keeps its `is_attached` guard) — test in Task 3.
2. A long multi-paragraph field value in a console note and in the `?` preview: shown whole,
   wrapped, newlines kept, the end reachable — tests in Tasks 4 and 5.
3. Console-only mode or a focused filter when a not-created submission returns: the card is
   restored but the editor does not steal focus (existing guard kept) — test in Task 3.
4. Two `?` cards with the same summary in one lane: preview and notes follow the operation id,
   never the summary or the selection — tests in Tasks 4 and 5.
5. Typed console `add` (not from the board) and typed `reconcile OP` for an operation the board
   never submitted: no snapshot for the first; nothing printed or dropped for the second —
   tests in Tasks 3 and 4.

## Shared test seams (used by Tasks 4 and 5)

No production synchronization is added; both seams are test-only monkeypatches with bounded
waits (`asyncio.wait_for(..., 5)`) and barriers released in `finally`.

- **Outcome seam** (dismiss / preview before the outcome): `capture._outcome` journals a
  create's outcome **after** the `?` card was set to `unknown` (`capture.py:331–339`).
  Monkeypatch `jbench.services.capture._outcome` with a wrapper that awaits an
  `asyncio.Event` before calling the original. Not usable for cancellation tests: a cancel
  interrupts the wait, and `_outcome` runs under `ctx.write_lock`, which a replacement create
  needs.
- **Completion seam** (cancel, then reconcile, then the late outcome): wrap the console's
  `Executor.run` for the first `add` so that, **after** the service returned or raised (the
  write lock is released), it waits on an `asyncio.Event` in a loop that swallows
  `CancelledError` until the event is set. If a cancellation arrived meanwhile, the
  cancellation wins (re-raise `CancelledError`; the execution's report still holds the service
  outcome, which is what the board settles from); otherwise return or re-raise the original
  outcome. Each test asserts exactly one completion. Tests assert the order explicitly: the old completion has not
  reached the board, the reconcile has completed, then the event is set.

---

### Task 1: Execution reports from capture and reconcile

**Files:**
- Create: `src/jbench/outcome.py`
- Modify: `src/jbench/services/capture.py` (`CaptureService.create`, `_send`)
- Modify: `src/jbench/services/reconcile.py` (`run`, `reconcile`, `_found`, `_create_again`)
- Test: `tests/services/test_outcome_reports.py`

**Interfaces:**
- Produces (`src/jbench/outcome.py`):
  - `class CreateReport` (dataclass): `attempts: dict[str, str]` (op → `"sent" | "rejected" |
    "unknown" | "created"`, insertion-ordered), `key: str | None = None`,
    `failure: Literal["rejected", "cancelled", "other"] | None = None`;
    methods `sent(op)`, `rejected(op)`, `unknown(op)`, `created(op, key)`.
    Property `kind -> Literal["not_created", "created", "uncertain"]`: `created` if any
    attempt is `created`; else `uncertain` if any attempt is `unknown` or still `sent`; else
    `not_created`. Property `op -> str | None`: the created op, else the last uncertain op,
    else None.
  - `ReconcileKind = Literal["found", "unresolved", "again_not_sent", "again_created",
    "again_uncertain", "again_rejected", "already_created", "already_failed"]`.
  - `class ReconcileReport` (dataclass): `op: str`, `kind: ReconcileKind | None = None`
    (None = no positive result, e.g. any error), `new_op: str | None = None`,
    `new_key: str | None = None`.
  - `class ExecReport` (dataclass): `create: CreateReport | None = None`,
    `reconcile: ReconcileReport | None = None`.
  - `REPORT: ContextVar[ExecReport | None]` (default None); `def current() -> ExecReport | None`.
- Capture (`create` sets `current().create = CreateReport()` at its start when a report
  exists; nothing when none) records facts as they happen in `_send`: `sent(op)` right after
  the `sent` line is appended; `created(op, key)` as soon as `create_issue` returned (before
  confirming or logging, which may still raise); `rejected(op)` / `unknown(op)` when
  `classify` decides. The duplicate guard records nothing. `failure` describes only the
  exception that finally **escapes** `create()`, decided once in an outer `except` from that
  exception object: `cancelled` for `Cancelled`, `CancelledError` and the error
  `_rejected_on_cancel` produces; `rejected` if that object is a Jira rejection of a sent
  attempt — `_send` registers the rejection it re-raises in a per-call list of the exception
  **objects** (compared by identity with `is`; bare `id()`s can be reused after release), and `_verbatim` registers its result when it wraps a registered one; `other` for
  anything else (metadata lookup, `unsupported_fields`, usage, identity, internal).
  Rejections the retry loop handled leave no mark.
- Reconcile sets `current().reconcile = ReconcileReport(op=...)` at the start of `run` and
  fills `kind`: terminal `confirmed` / `acked-inaccessible` → `already_created`; `abandoned` /
  `rejected` → `already_failed`; `_found` and the raw-`acked` retrieval retry → `found`
  (`new_key`); "Decide later", still unknown, truncated, nothing found (interactive or not) →
  `unresolved`. `_create_again` runs `CaptureService.create` under a **child** `ExecReport`
  (`REPORT.set(child)`, reset in `finally`) and maps the child's `create`: `created` →
  `again_created` (`new_op`, `new_key`); `uncertain` → `again_uncertain` (`new_op`); no attempt
  → `again_not_sent`; attempts sent, none created/uncertain, `failure` in (`rejected`,
  `cancelled`) → `again_rejected`; `failure == "other"` → `kind` stays None. Exceptions still
  propagate exactly as today.

- [ ] **Step 1: Write the failing tests** in `tests/services/test_outcome_reports.py`, each
  under `REPORT.set(ExecReport())` with `FakeJira` (reconcile tests go through
  `reconcile.run(op_id, ...)`, which initializes the report — not the inner `reconcile()`
  helper the existing tests call):
  - create: `test_create_ok_is_created`;
    `test_create_retrieval_failed_after_key_is_created` (POST returns id/key, the follow-up
    read fails — existing exit 12, the fixture of `tests/services/test_capture.py:292–303`);
    `test_create_unreadable_post_response_is_uncertain` (`create_outcome="ack_unreadable"`,
    no usable key — existing exit 10, `tests/services/test_capture.py:344–354`);
    `test_create_acked_log_failure_is_created` (POST returns a key, the `acked` append fails:
    public exit 10 unchanged, report `created`); `test_create_lost_response_is_uncertain`
    (`lost_after_create`; `op` = the logged op); `test_create_permission_rejected_is_not_created`
    (`failure == "rejected"`); `test_validation_error_has_no_attempt`;
    `test_duplicate_guard_declined_is_not_created` (exit 10 names the older op;
    `attempts == {}`); `test_cancel_before_send_is_not_created`;
    `test_rejected_then_cancelled_retry_is_not_created` (field-error rejection, then the
    follow-up prompt cancelled: `failure == "cancelled"`); `test_cancel_during_post_is_uncertain`;
    `test_no_report_outside_execution`;
  - reconcile: `test_reconcile_marker_found`, `test_reconcile_user_pick_found`,
    `test_reconcile_acked_retry_found`, `test_reconcile_decide_later_unresolved`,
    `test_reconcile_truncated_unresolved`, `test_reconcile_nothing_found_noninteractive_unresolved`,
    `test_reconcile_again_created`, `test_reconcile_again_uncertain`,
    `test_reconcile_again_rejected`, `test_reconcile_again_cancelled_before_send` (required-field
    prompt cancelled: `again_not_sent`, A still `unknown`),
    `test_reconcile_again_rejected_then_metadata_error_has_no_kind` and
    `..._then_unsupported_fields_has_no_kind` (cf. `tests/services/test_reconcile.py:317–322`),
    `test_reconcile_already_confirmed`, `..._already_acked_inaccessible` (`already_created`),
    `test_reconcile_already_abandoned`, `..._already_rejected` (`already_failed`),
    `test_reconcile_read_error_has_no_kind`;
  - contract: `test_error_json_has_no_report_keys` (a JSON error rendered while a report is
    active has exactly today's keys).
- [ ] **Step 2: Run** `uv run pytest tests/services/test_outcome_reports.py -q` → fail.
- [ ] **Step 3: Implement** `src/jbench/outcome.py` and the recording above.
- [ ] **Step 4: Run** the file, then the full suite, ruff, openspec → pass.
- [ ] **Step 5: Commit** `feat(capture): per-execution outcome reports for create and reconcile`.

### Task 2: Console executions

**Files:**
- Modify: `src/jbench/tui/console.py` (`Console.start`, `_run`, `_write_done`, `_fail`, `cancel`)
- Modify: `src/jbench/tui/app.py` (`_run_from_board`)
- Modify: `src/jbench/tui/board.py` (`run_line` type and `write_done` signature only; it reads
  `execution.line` where it read `line`; behaviour unchanged until Task 3; import `Execution`
  under `TYPE_CHECKING` only — `console.py` already imports from `board.py`)
- Modify (mechanical, assertions unchanged): `tests/tui/test_capture_fields.py` (direct
  `write_done("…", …)` calls ~419, 435, 446, 466, 479, 571 and fake `run_line`s returning
  `True` ~385–394, 562–571), `tests/tui/test_poc.py` (~312–318 if `_run`'s signature changes),
  and every other test found by `git grep -n "write_done\|run_line\|\.start(" tests`
- Test: `tests/tui/test_console_exec.py`

**Interfaces:**
- Consumes: `ExecReport`, `REPORT` (Task 1).
- Produces:
  - `@dataclass(eq=False) class Execution` in `console.py`: `id: int` (session counter),
    `line: str`, `typed: bool`, `report: ExecReport`, `settled: bool = False`.
  - `Console.start(line, typed=False, exact_project=False) -> Execution | None` (None when busy).
  - `Console.on_write_done: Callable[[Execution, WriteResult | None, JbenchError | None], None]`
    — called once per execution whose verb is in `WRITES`, typed or not; `settled` guards
    against a second call.
  - `JbenchApp._run_from_board(line) -> Execution | None`; `Board.run_line` has that type.
  - `_run` sets `REPORT` to the execution's report before running the request (the worker's
    task runs `_run` directly, so the context is per execution). `cancel()` before the first
    step settles that execution with `Cancelled()` and its (empty) report.
  - `on_fields_done` keeps its signature.

- [ ] **Step 1: Write the failing tests:** `test_identical_lines_are_distinct_executions`
  (start `add -p DEMO -- X`, cancel it while it unwinds, start the identical line; each
  `on_write_done` call carries its own `Execution`, distinct ids, each exactly once),
  `test_cancel_before_start_settles_that_execution` (empty report),
  `test_report_reaches_the_service` (board-started `add` over a lost response:
  `execution.report.create.kind == "uncertain"`), `test_typed_reconcile_reports`,
  `test_busy_start_returns_none`.
- [ ] **Step 2: Run** → fail.
- [ ] **Step 3: Implement**, and migrate the listed tests mechanically.
- [ ] **Step 4: Run** the file and the full suite → pass (no behaviour change yet).
- [ ] **Step 5: Commit** `feat(console): one Execution per run; completions carry it`.

### Task 3: Board — a submitted draft leaves the card

**Files:**
- Modify: `src/jbench/tui/board.py` (`on_input_submitted`, `close_editor`, `write_done`,
  `action_recover`, `_open`; remove `_Sent`, `_draft_gen`, `_inflight`)
- Test: `tests/tui/test_capture_detach.py`; update `tests/tui/test_capture.py` and
  `tests/tui/test_capture_fields.py` where they encode the old pop/restore behaviour (name
  each changed test and why in the report)

**Interfaces:**
- Consumes: `Execution` (Task 2), `CreateReport.kind/op/attempts` (Task 1).
- Produces (used by Tasks 4–5):
  - `@dataclass(frozen=True) class Snapshot` in `board.py`: `key: str` (draft key),
    `where: str` (`"DEMO"` or `"under DEMO-1"`), `type: str | None` (`FieldList.type` if
    resolved), `summary: str`, `fields: FieldValues`, `meta: FieldList | None`.
  - `Board._submitted: dict[int, tuple[Execution, Snapshot]]` (execution id → the accepted
    execution and its snapshot, until it settles; the execution's `report.create.attempts`
    is how Task 4 finds the unsettled execution that may produce op A — never by summary or
    destination), `Board._kept: dict[str, Snapshot]` (op → snapshot, uncertain only).
  - `Board._card_empty(key: str) -> bool`: no stored text, no `draft_fields[key]`, no
    `draft_meta[key]`, no `_fields_inflight` entry for `key`, no field form open for `key`,
    and no editor open on `key` (even blank).
  - `close_editor(focus=True, keep=True)`: `keep=False` closes without storing the text.
  - `Board._returned(snapshot: Snapshot, ops: tuple[str, ...]) -> None`: in this task a
    placeholder printing `returned: <summary>`; Task 4 replaces the body.
  - `Board._settle_uncertain(op: str, snapshot: Snapshot) -> None`: in this task
    `self._kept[op] = snapshot`; Task 4 extends it.

Rules (design Part 1): after `run_line` returns an `Execution`, store `(execution, snapshot)`
under its id, clear `drafts`/`draft_fields`/`draft_meta` for the key and close the editor with
`keep=False`. A `None` return changes nothing (text, fields, meta, focus). In `write_done`,
only executions in `_submitted` are settled (pop once). `report.create is None` (cancelled
before start, parse/validation failure such as a summary over 255 characters, executor
preflight such as identity) is `not_created`. `created` → drop. `not_created` → restore
text/fields/meta if `_card_empty`, then reopen as today (same focus guard); else
`_returned(snapshot, tuple(report.create.attempts) if report.create else ())`.
`uncertain` → `_settle_uncertain(report.create.op, snapshot)`. `action_recover` only runs the
reconcile line (no draft access).

- [ ] **Step 1: Write the failing tests** (lane and child cards):
  `test_submit_empties_the_card` (after Enter, `n` opens empty, info row empty),
  `test_busy_submit_keeps_everything` and `test_busy_tab_keeps_text_fields_meta_focus`,
  `test_created_drops_the_snapshot`, `test_retrieval_failed_after_key_counts_as_created`,
  `test_not_created_restores_to_empty_card` (permission rejection: text+fields+meta back,
  editor reopens), `test_not_created_before_capture_restores` (parametrized: cancel in the same
  tick; a 300-character summary; an identity/authentication failure in `Executor.run` before
  capture starts — each through the board → console path, asserting summary, fields and
  `FieldList` are all back on the card),
  `test_not_created_never_overwrites` parametrized over a text-only, fields-only and type-only
  (`FieldList`, no fields) draft, an open blank editor, an open field form, and a `fields`
  request in flight with nothing else set,
  `test_duplicate_guard_declined_restores` (parametrized: older op dismissed, recovered at
  startup, appended to the log by "another process"; no `_kept` entry for it),
  `test_uncertain_keeps_snapshot_by_op` (card empty), `test_unknown_then_reconcile_found_next_capture_empty`
  (4b F1), `test_two_pending_creates_one_card_touch_no_draft`,
  `test_duplicate_notification_settles_once` (a repeat for one execution and one for another
  leave the other's snapshot untouched), `test_typed_unknown_add_makes_no_snapshot`
  (Review Focus 5), `test_late_completion_after_unmount_is_ignored` (Review Focus 1),
  `test_restore_does_not_steal_focus_from_console` (Review Focus 3).
- [ ] **Step 2: Run** → fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the new file, the two updated files, the full suite → pass.
- [ ] **Step 5: Commit** `fix(tui): a submitted draft leaves the card; outcomes never change a newer draft`.

### Task 4: Reconcile settlement, `x`, and console notes

**Files:**
- Modify: `src/jbench/links.py` (add `visible`)
- Modify: `src/jbench/tui/board.py` (`write_done` for reconcile executions, `action_dismiss`,
  `_returned`, `_settle_uncertain`, new `_note`, `_apply_reconcile`)
- Test: `tests/test_visible.py`, `tests/tui/test_capture_recovery.py`

**Interfaces:**
- Consumes: `ReconcileReport` (Task 1), `Execution` (Task 2), `Snapshot`, `_kept`,
  `_submitted`, `_returned`, `_settle_uncertain` (Task 3).
- Produces:
  - `links.visible(text: str) -> tuple[str, bool]`: `\n` kept; every other `Cc` character and
    every `_DROP` character (bidi, BOM) replaced by `\xNN` / `\uNNNN`; the bool says whether
    anything was replaced.
  - `Board._note(title: str, snap: Snapshot, ops: tuple[str, ...]) -> None`: writes to the
    console with `Console.log_line(Text)` (never history): a header
    `"{title} — {snap.where}{' · ' + snap.type if snap.type else ''}"` plus `" · op …"` only
    when `ops` is non-empty; then `summary: …` and one `Name: value` line per field (options by
    name from `meta`, multi-values joined with `, `), each through `visible()`; a final
    `(control characters shown escaped)` if anything was escaped. Shown regardless of
    `echo_commands`.
  - `Board._apply_reconcile(op: str, rep: ReconcileReport, snap: Snapshot) -> bool`: applies
    the table to one snapshot; returns True when the snapshot is to be kept.
  - `Board._dismissed: set[str]`; `Board._early: dict[str, ReconcileReport]`.

Rules (design's reconcile table): for **any** execution (typed or board) whose
`report.reconcile` names op A:
- if `_kept` has A: `_apply_reconcile` — `found`, `already_created` → drop silently;
  `unresolved`, `again_not_sent`, `kind is None` → keep; `again_created` → note
  `"not carried over automatically to {new_key}"`, drop; `again_uncertain` → note
  `"not carried over automatically (replacement {new_op}: outcome unknown)"` with ops (A, B),
  drop; `again_rejected` → note `"the replacement was rejected; nothing was created by that
  attempt — what you entered"`, drop; `already_failed` → note `"what you entered"`, drop;
- else if an entry in `_submitted` has A in its execution's `report.create.attempts` (an
  unsettled board execution; a cancelled worker stops counting as busy before it unwinds, so
  a reconcile of A can finish first): buffer the result in `_early[A]`. A buffered result
  that would drop the snapshot (every row except `unresolved`, `again_not_sent` and
  `kind is None`) is final: later reports for A never replace it; a buffered keep-result is
  replaced by a later one;
- else nothing.
`_settle_uncertain(A, snap)`: if `_early` has A → pop it (consumed once) and
`_apply_reconcile`; keep the snapshot only if that says so. Only if the snapshot is kept and
A is in `_dismissed`: `_note("what you entered", snap, (A,))`. A dropped snapshot is never
printed again by the dismissal fallback.
`x` on a `?` card: if `_kept` has its op, `_note("what you entered", …)` before hiding; always
add the op to `_dismissed`. `_returned(snap, ops)` becomes `_note("not restored — this card has
a newer draft", snap, ops)`.

- [ ] **Step 1: Write the failing tests:** `test_visible_escapes_controls_keeps_newlines`,
  `test_visible_escapes_bidi`; in `test_capture_recovery.py`: one test per table row
  (`test_reconcile_found_drops`, `..._unresolved_keeps`, `..._again_not_sent_keeps`,
  `..._again_created_notes_then_drops`, `..._again_uncertain_notes_once_at_a`,
  `..._again_rejected_notes`, `..._already_created_drops_silently`,
  `..._already_failed_notes`, `..._error_keeps`),
  `test_again_rejected_then_metadata_error_keeps` and `..._then_unsupported_fields_keeps` (board
  level: the replacement POST is rejected for a field, the follow-up fails; A's snapshot stays
  kept, no note),
  `test_newer_draft_survives_every_reconcile_row` (parametrized over the table),
  `test_typed_reconcile_same_as_r`, `test_typed_reconcile_after_x`,
  `test_typed_reconcile_of_unknown_op_does_nothing` (Review Focus 5),
  `test_x_prints_snapshot_then_hides`, `test_x_before_outcome_still_reaches_snapshot`
  (outcome seam: press `x` while the barrier holds; release; the note appears once),
  `test_cancelled_create_then_reconcile_settles_before_outcome` (completion seam; cancel the
  console command, run `reconcile A` to found and, separately, to create-again; release the old
  completion: no snapshot kept; for create-again the not-carried-over note appears once),
  `test_early_found_then_failed_reconcile_stays_settled` (completion seam: found, then a second
  reconcile of A hits an action-log read error, then the late outcome: nothing kept, nothing
  printed), `test_early_keep_result_replaced_by_later_drop`,
  `test_dismissed_then_early_found_prints_nothing` and
  `test_dismissed_then_early_create_again_prints_once` (completion seam + `x`),
  `test_returned_note_without_ops_has_no_op_label`, `test_notes_identify_by_op` (two equal
  summaries; Review Focus 4), `test_note_long_multiparagraph_value` (Review Focus 2),
  `test_note_shown_with_echo_off`, `test_note_markup_and_controls_literal`,
  `test_notes_never_persisted` (console history file and entries, the action log and the
  cache files contain none of the values).
- [ ] **Step 2: Run** → fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** both files and the full suite → pass.
- [ ] **Step 5: Commit** `feat(tui): reconcile settles kept submissions; recovery notes`.

### Task 5: Preview of a `?` card

**Files:**
- Modify: `src/jbench/tui/board.py` (`action_preview`, new message `PendingPreviewRequested`)
- Modify: `src/jbench/tui/app.py` (handler)
- Modify: `src/jbench/tui/preview.py` (new `PendingPreviewScreen`)
- Test: `tests/tui/test_pending_preview.py`

**Interfaces:**
- Consumes: `_kept`, `Snapshot`, `visible()` (Tasks 3–4).
- Produces: `Board.PendingPreviewRequested(op: str)`; `PendingPreviewScreen(title: str,
  body: Text)` (modal, scrollable, `escape` closes, focus returns to the board, no links).

Body: with a kept snapshot, "What you entered (this session)" — where, type, summary, each
field with its value (as in `_note`, via `visible()`); without one (after a restart, or before
the outcome arrived), "From the action log": the pending card's summary and the field ids of
the `sent` line (read off the event loop).

- [ ] **Step 1: Write the failing tests:** `test_preview_on_pending_shows_snapshot`,
  `test_preview_after_restart_shows_log_ids` (no values on screen),
  `test_preview_before_outcome` (shared seam: log-based body), `test_preview_escapes_and_keeps_paragraphs`,
  `test_preview_two_equal_summaries_by_op`, `test_preview_long_value_scrolls` (the end of a long
  value is reachable by pressing keys — `pagedown`/`end` — and is then in the visible region), `test_preview_escape_returns_focus_no_links`, `test_preview_with_echo_off`,
  `test_preview_issue_card_unchanged`; at 120×40 and 80×24.
- [ ] **Step 2: Run** → fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** and the full suite → pass.
- [ ] **Step 5: Commit** `feat(tui): preview what you entered on a pending create`.

### Task 6: Documents — known issue, input preservation, `jb` withdrawal, carry-over

**Files:**
- Modify: `README.md` (status: remove the known issue; capture section: the three visible
  changes and the `?` preview; installation: the alias tip — `alias jb=jbench` (zsh/bash),
  `alias jb jbench` (fish), `Set-Alias jb jbench` (PowerShell); "you manage any conflict with
  an existing `jb` yourself")
- Modify: `AGENTS.md` ("Where things stand": 4c state; remove the known issue)
- Modify: `CLAUDE.md:25,36` (dated note: `jb` dropped 2026-12-23 by the maintainer, see the
  4c design; the parity sentence keeps `jbench list` ↔ `list`)
- Modify: `openspec/changes/jbench-mvp/proposal.md` (lines 9, 23, 40)
- Modify: `openspec/changes/jbench-mvp/specs/onboarding-identity/spec.md` (remove the
  requirement "Safe optional jb shorthand" and its scenarios from `ADDED Requirements`; purpose
  and the optional-init clause without `jb`)
- Modify: `openspec/changes/jbench-mvp/specs/command-line-contract/spec.md` (purpose, parity
  clause, standalone-only list without `jb`/`shell`)
- Modify: `openspec/changes/jbench-mvp/specs/task-capture/spec.md` (input preservation amended:
  on the card until submitted; then back on the card if not created and the card is empty,
  otherwise in the console's scrollback; viewable on the `?` card if uncertain, and in
  scrollback after `x`; a scenario for each)
- Modify: `openspec/changes/jbench-mvp/tasks.md` (5.5/5.6 reworded to this plan; 5.7 FUT and
  release added)
- Modify: `docs/superpowers/specs/2026-12-13-jbench-design.md` (dated notes at the §4 command
  list, §8.1 step 6, §8.3, the slice 4 description, the test-strategy `jb` lines; AC11 marked
  **dropped**)
- Modify: `docs/superpowers/specs/2026-12-21-jbench-slice-4b-design.md` (note: 4c replaced the
  board's draft handling)
- Modify: `docs/superpowers/plans/2026-12-21-jbench-slice-4b-carryover.md` (known issue →
  resolved in 4c)
- Modify: `docs/support-matrix.md` (`jb` shell rows removed, with a dated note)
- Create: `docs/superpowers/plans/2026-12-23-jbench-slice-4c-carryover.md` (decisions, rulings,
  deferred items, what the FUT must cover)

- Modify: `tests/test_hygiene.py` (also reject absolute home-directory paths in committed
  files: `/Users/<name>/`, `/home/<name>/`, `C:\Users\<name>\`; synthetic placeholders such as
  `<name>` or `example` allowed; test first — a fixture string must fail before the pattern
  exists)

Leave historical review/plan records and unrelated `jb` strings (theme variables, the
console-history filter) unchanged.

- [ ] **Step 1:** Make the edits. Each OpenSpec requirement stays under 500 characters.
- [ ] **Step 2: Run** `git grep -nwI jb -- ':!uv.lock'` and classify every hit in the report: a
  dated "dropped" note, the README tip, a historical record left as is (plans, reviews, earlier
  carry-overs), or an unrelated identifier. Any other hit is a missed edit.
- [ ] **Step 3: Run** the full suite (hygiene), ruff, `openspec validate jbench-mvp` → pass.
- [ ] **Step 4: Commit** `docs: 4c draft handling; withdraw the jb shorthand; carry-over`.

### Task 7: FUT script, Part D (controller, outside the repository)

Not a subagent task and not committed. The controller completes
the FUT script `jbench-fut-0.2.0.md`, kept outside every checkout at a location the maintainer
chose (never committed, never referenced by path). Part D covers the 4c behaviour
(submit empties the card; definite failure back on an empty card, or in scrollback with a newer
draft; unknown outcome → `?` preview "What you entered"; `x` prints it; reconcile found / create
again with the not-carried-over note), each step mapped to the claim it checks. The whole FUT
runs on the final branch build. The reporting form records step, pass / fail / partial / n-a
and the condition observed, and says plainly: no credentials, startup files, raw Jira
transcripts or identifiable screenshots. Hand it to the maintainer.

### Task 8: Results, version, PR (after the maintainer's FUT)

**Files:**
- Modify: `docs/verification-register.md`, `docs/support-matrix.md` (date, commit, OS/terminal,
  the condition exercised and observed, synthetic names; only rows a step actually exercised
  move to `verified-live`; partial stays partial)
- Modify: `pyproject.toml`, `src/jbench/__init__.py` (`0.2.0`), `uv.lock` (`uv lock`)
- Modify: `AGENTS.md`, the 4c carry-over (pre-release state)

- [ ] **Step 1:** Record the results; a failure goes back through a fix task (test first) and
  the affected FUT steps are re-run on the new build before continuing.
- [ ] **Step 2:** Bump the version; `uv run jbench --version` prints `0.2.0`; full suite, ruff,
  openspec → pass.
- [ ] **Step 3: Commit** `release: 0.2.0`; whole-branch review; open the PR (after asking).
- [ ] **Step 4:** A functional change needed while merging (conflict resolution, a review fix)
  means re-running the affected FUT steps on that build first; green CI alone does not extend a
  live result to changed behaviour.

### Task 9: Tag, release and handover (controller, after merge)

- [ ] After the PR merges and the merged commit's CI is green on Linux, Windows and the macOS
  job on `main`: ask the maintainer; annotated tag `v0.2.0` on the merge commit (tagger: the
  repository's noreply identity), `git push origin v0.2.0` only.
- [ ] `gh release create v0.2.0` with notes: what jbench does (slices 0–4), what was verified
  live and when, what is still `assumed`, known limitations, install from GitHub; PyPI,
  Homebrew and `jb` explicitly not part of it.
- [ ] A short docs PR updating `AGENTS.md` "Where things stand" after the release (released, MVP
  tracker complete, what is still unverified, the deferred items as the start for future work)
  and the 4c carry-over.
- [ ] Ask whether to archive the OpenSpec change `jbench-mvp`.

## Plan review record

Independent adversarial review by Sol (OpenAI), three rounds on 2026-12-23:
revision 1 — rework (F1 cancelled-worker overlap BLOCKER; F2 missing reports; F3 recreate
classification; F4 Task 2 migration; F5 barrier seam; F6 unreadable fixtures; F7 note op ids;
F8 closeout gates; coverage table); revision 2 — rework (F1a buffered-result finality BLOCKER;
F1b execution lookup; F3 sticky failure; F5 cancellation seam); revision 3 — approve with
changes (exception objects, not ids; one terminal outcome in the completion seam) — applied.
A second review of revision 1 by the maintainer (five findings) was checked against revision 3:
findings 1–4 were already resolved; two tests were made stricter (board-path restoration of
summary, fields and type; board-level rejection followed by an unrelated error). Finding 5
(a local path in Task 7) was fixed, and Task 6 now extends the hygiene test to home paths.
