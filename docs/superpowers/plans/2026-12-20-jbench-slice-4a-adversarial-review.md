# jbench slice 4a — adversarial plan review

- Plan: `docs/superpowers/plans/2026-12-20-jbench-slice-4a-transitions.md`
- Reviewer: GPT Sol (independent model family), plan mode, 2026-12-21. Static review of the plan; the reviewer ran no tests, lint, OpenSpec validation or live Jira checks.
- Verdict: do not approve yet; fix findings 1–6 first.
- Line numbers below refer to the plan as reviewed (before the fixes recorded in the responses).

## Summary (reviewer)

The plan adds Jira status changes through the CLI, console and board. It introduces transition selection, required-field prompts, durable operation logging and recovery without automatic resubmission.

## Findings

### 1. Old-operation bookkeeping precedes the new acknowledgement — MAJOR

Location: plan lines 233–234.

- What this is: Step 6 sends the transition, then marks older operations abandoned. Step 7 records the new acknowledgement.
- Problem: If Jira returns success and cancellation occurs during the abandonment append, the new operation remains durably sent. Recovery reports an unknown outcome despite receiving acknowledgement.
- Fix: Record the new operation's outcome before older-operation bookkeeping. Test cancellation and append failure specifically during abandonment.
- If we skip it: An unrelated recovery update can hide the known outcome of a successful write.

**Response (2026-12-21): accepted, fixed in the plan.** Confirmed against the plan text: the abandonment append sat between the POST and the outcome line. Beyond the reviewer's cancellation case, an `OSError` on that append was unhandled and would have escaped as exit 1, leaving the same false `sent`. The existing `reconcile._create_again` (`src/jbench/services/reconcile.py:155–170`) already orders this correctly. Change: step 6 no longer writes the abandonment; a new step 7a writes it last, outside `write_lock`, after the new op's outcome line and confirmation, only if the new op reached `sent`; an `OSError` there is a warning and leaves the old op unresolved; a cancellation there cannot change the new op's durable outcome. Decision T5 (abandon only after the new `sent`, rule R9) still holds. Tests added to Task 5: `test_cancel_while_marking_superseded_keeps_new_outcome`, `test_superseded_log_failure_is_warning_only`.

### 2. A diagnostic read can hide a definitive rejection — MAJOR

Location: plan lines 27 and 234.

- What this is: After a rejected POST, the service reads the issue before recording whether the rejection was a conflict.
- Problem: If that read times out, returns 403, or is cancelled, the algorithm does not specify how the known rejection is preserved. Keeping this inside `_send` also conflicts with the explicit prohibition on holding `write_lock` across follow-up reads.
- Fix: Durably record the rejection and release the lock before diagnostic retrieval. Test failed and cancelled conflict reads without losing the rejection or leaving a sent mark.
- If we skip it: A refused write can appear unresolved, and a slow read can block other writes and identity reset.

**Response (2026-12-21): accepted, fixed in the plan.** Confirmed: the global lock-scope rule forbade follow-up reads under `write_lock`, but step 7 read the issue before writing the rejection, and step 6 said `_send` has the same shape as `CaptureService._send` (which writes the outcome under the lock) — either the read ran under the lock or before the rejection was durable. A lost rejection would also have made the CLI's interrupt path report exit 10 instead of 7/8. Change: step 6 now states that `_send` writes exactly one outcome line for every result before releasing the lock (`rejected reason=conflict` for a 409, `rejected` for a 400) and drops the `sent` mark; the conflict check is a read outside the lock with a token taken before it; a status change appends `rejected reason=conflict status=<now>` (best-effort); a failed, refused or cancelled read keeps the original rejection (exit 7/8) with a note. Tests added to Task 5: `test_conflict_read_fails_keeps_rejection`, `test_conflict_read_cancelled_keeps_rejection`, `test_lock_released_before_followup_reads`.

### 3. Reconciliation does not update the board's issue record — MAJOR

Location: plan lines 302 and 308–311.

- What this is: Reconciliation reads the current issue, logs observed, and sets a status mark.
- Problem: Unlike confirmation, this algorithm never applies the retrieved issue to the store. A card cached as In Progress can remain in that column while reconciliation reports Done.
- Fix: Update the existing issue using a request token captured before retrieval, then attach the observed mark. Test the stored status, rendered column and protection against an older refresh.
- If we skip it: Recovery reports current Jira state while leaving the board in the wrong state.

**Response (2026-12-21): accepted, fixed in the plan.** Confirmed: only the `acked` path (via `confirm_transition`) wrote the read issue to the store; the observed, still-at-from and moved-elsewhere reads did not, so the card stayed in its old column (with a `≈` badge) until the next complete refresh, against §3.8. Change: a shared helper `place(ctx, token, issue)` in `services/transition.py` applies the ownership rule of `Syncer._reread` (`src/jbench/tui/sync.py:185–201`): assigned to the configured account → `apply_issue(token, issue)`, else `remove`. Every reconcile read takes the token before `get_issue` and calls `place` before setting the mark; a 403/404 leaves the card as is. The same helper is the fix for finding 5. Tests added to Task 7: `test_observed_updates_card_status_and_column`, `test_reconcile_read_beats_older_refresh`, `test_still_at_from_refreshes_card`.

### 4. The interruption caller cannot handle TransitionResult — MAJOR

Location: plan lines 279–283; `src/jbench/cli/main.py:140–147`.

- What this is: Task 6 changes `_interrupted_write` to return a transition result.
- Problem: Its caller accepts only `WriteResult` as a successful result. A reconstructed acknowledged or confirmed `TransitionResult` falls into `render_error`, which expects error attributes and raises another exception.
- Fix: Explicitly update that caller as well as `_exit_code`. Add interruption tests after acknowledgement and confirmation; the planned slow-POST test covers neither.
- If we skip it: Ctrl-C after a successful transition can produce a traceback instead of the promised result and exit code.

**Response (2026-12-21): accepted, fixed in the plan.** Confirmed: `main()` (`src/jbench/cli/main.py:142`) treats only `WriteResult` as a success; a `TransitionResult` would reach `render_error` and raise inside the `except KeyboardInterrupt` block itself, so the outer `except Exception` would not catch it (traceback). Also found: the rejected branch of `_interrupted_write` hard-codes "rejected the create … nothing was created", which after finding 2 is how a rejected status change is reported. Change (Task 6): `_interrupted_write` returns `WriteResult | TransitionResult | JbenchError | None` by the op's action; the caller renders both result types; the rejected wording depends on the action (exit codes from `REJECTED_EXIT`). Tests added: SIGINT after ack (human, exit 12; JSON eight keys), after confirmed (exit 0), during the conflict re-read (exit 7); the create interrupt tests remain as a guard.

### 5. Board membership follows previous presence, not returned ownership — MAJOR

Location: plan line 234.

- What this is: Confirmation chooses between `apply_issue` and `update_issue` based on whether the issue is already on the board.
- Problem: A workflow post-function can change ownership. An existing card reassigned elsewhere remains on the assigned board; an off-board issue assigned to the user is not inserted because `update_issue` never inserts.
- Fix: Decide membership from the retrieved issue's actual assignee. Reuse the ownership rule in `src/jbench/tui/sync.py:185–201`, and test both directions.
- If we skip it: A confirmed transition can immediately leave the personal workload incorrect until a later refresh.

**Response (2026-12-21): accepted, fixed in the plan.** Confirmed: step 7's "`apply_issue` (or `update_issue` when the issue isn't on the board)" made membership follow prior presence, and `update_issue` never inserts (`src/jbench/store.py:129–132`). Realistic in Jira: "assign to current user" on Start, or reassign on Resolve. Change: `confirm_transition` and the conflict re-read use `place(ctx, token, issue)` (finding 3), which follows the returned assignee; a "left your board" note mirrors capture's. The pre-write read (T7a) stays `update_issue`, like `show`/preview. Accepted edge, recorded in the plan: `place` decides by assignee only, so an old issue changed within the Done category shows in DONE until the first complete refresh after ack retention (≤10 min); closing it needs the category-change date on `Issue`. Tests added to Task 5: `test_post_function_assigns_to_me_adds_card`, `test_post_function_reassigns_elsewhere_removes_card`.

### 6. Dropping malformed transitions can remove ambiguity — MAJOR

Location: plan lines 121, 132 and 230.

- What this is: The adapter silently skips entries missing an ID or destination name.
- Problem: Suppose two transitions lead to Done, but one entry lacks its ID. Dropping it leaves one match, so `status KEY Done --no-input` executes instead of refusing an ambiguous choice.
- Fix: Treat incomplete transition metadata as an unreadable response rather than a complete choice set. Test that malformed metadata cannot turn an ambiguous command into an unattended write.
- If we skip it: A damaged response can change which write jbench performs without user confirmation.

**Response (2026-12-21): accepted, fixed in the plan.** Confirmed, and a second path with the same effect: an unrecognised or missing `statusCategory` mapped to `"unknown"` would drop a Done transition from `done`'s candidates (T3), turning two choices into one unattended write. Change: (Task 2) any malformed entry — non-dict, missing `id`/`name`/`to.name`, malformed `fields` — makes the whole list unreadable (`bad_response`, exit 11, nothing sent); no partial lists. (Task 3) if any available transition has category `"unknown"`, `done` returns all of them, so it never auto-runs (picker / exit 3). Tests added: `test_malformed_transition_entry_makes_list_unreadable` (Task 2), `test_done_refuses_when_a_category_is_unknown` (Task 3), `test_malformed_metadata_never_turns_ambiguous_into_write` (Task 5, through `RestJira` + `respx`).

## Resolution summary (2026-12-21)

All six findings accepted and fixed in the plan; none rejected. Beyond the findings as reported, three related gaps were found and fixed while verifying them: an unhandled `OSError` on the supersede append (1), the "rejected the create" wording on the interrupt path (4), and the unknown-category route to an unattended `done` (6). One edge accepted and recorded in the plan (5: an old issue changed within the Done category shows in DONE until a complete refresh after ack retention). Open at the time: the human's approval of the revised plan; the human asked for a second pass.

## Second pass (reviewer, 2026-12-21)

Static review of the revised plan, again in plan mode (no files written, no tests, lint, OpenSpec validation or live Jira). The reviewer confirmed that the six original fixes are explicit in the plan, with regression cases, and reported two MAJOR findings and one MINOR. Verdict: fix 1 and 2 before approval; align 3 in the same revision. Line numbers refer to the plan as reviewed.

### 2-1. The unknown-category guard still permits a singleton write — MAJOR

Location: plan lines 47, 155–158, 172 and 242.

- What this is: When any category is unknown, `done` returns every available transition rather than filtering them.
- Problem: If the entire list contains one transition — say Back to To Do, with its category missing — the returned list still has one element. Step 3 selects it directly. The new two-transition test misses this boundary.
- Fix: Explicitly guard the service's singleton fast path when `done` encounters an unknown category. Test one unknown-category transition: non-interactive execution must exit 3 without a POST; interactive execution must require a choice.
- If we skip it: `done` can automatically perform a transition that jbench cannot establish leads to Done.

**Response (2026-12-21): accepted, fixed in the plan.** Confirmed: step 3 ran any single candidate. Change: `match` returns `Match(cands, auto)`, and `auto` is the only gate for a write without a choice — a target with exactly one match; `done` with exactly one Done-category match and no unknown category anywhere; never without a target. Step 3 runs `cands[0]` only when `auto`. Tests: `test_done_single_unknown_category_not_auto`, `test_auto_only_for_single_exact_match` (Task 3); `test_done_single_unknown_transition_needs_choice` (Task 5).

### 2-2. Delayed startup recovery can overwrite a newer operation's mark — MAJOR

Location: plan lines 195, 247 and 355; `src/jbench/tui/app.py:126–146, 404–428`.

- What this is: Startup recovery runs independently, reads an operation snapshot in a thread, then installs marks keyed by issue key.
- Problem: Recovery can capture old unknown operation A, then return after a new operation B has superseded A and itself become unknown. Installing A's stale mark overwrites B's mark. Pressing r now targets abandoned A rather than unresolved B.
- Fix: Complete startup recovery before allowing mutations, or explicitly prevent stale recovery snapshots from replacing newer local operation state. Add a deterministic test that delays recovery while a replacement write runs.
- If we skip it: The board can display the wrong recovery operation and leave its actual unknown write inaccessible through r.

This is an in-process startup race, separate from the accepted cross-process uncertainty in T10.

**Response (2026-12-21): accepted, fixed in the plan (second option).** Confirmed: `_recover` reads the log via `asyncio.to_thread` while the board already accepts input, and marks are keyed by issue key (create recovery is unaffected: pending cards are keyed by op). Change: the store records when each key's mark last changed (`set_mark`/`drop_mark`, strictly increasing tokens, `store.py:67–70`); `_recover` takes a token before the log read and installs through `recover_mark(token, m)`, which does nothing if the key's mark changed since. A skipped op stays in the log, counts in the start notice and is listed by `log pending`. Gating mutations until recovery finishes was not chosen: larger, and it delays every start for a rare race. Tests: `test_recover_mark_skips_newer_change` (Task 4), `test_recovery_does_not_overwrite_newer_mark` (Task 8; B ends unknown, and B confirmed).

### 2-3. Post-ack cancellation handling contradicts the new output tests — MINOR

Location: plan lines 216 and 304; `src/jbench/services/capture.py:344–348`.

- What this is: The plan consumes capture's `_acked_error`, but now requires post-ack SIGINT to print a human result or the eight-key JSON result.
- Problem: `_acked_error` returns `JbenchError`, which `main()` renders to stderr — not through the corrected successful-result branch. Its message also incorrectly says the issue "was created."
- Fix: Specify transition-specific post-ack cancellation handling that returns the promised acknowledged result, rather than reusing the create-only error helper unchanged. Keep the new stdout assertions.
- If we skip it: The implementation instructions and acceptance tests disagree about the public output contract.

**Response (2026-12-21): accepted, fixed in the plan.** Confirmed: a converted `JbenchError` reaches `main()`'s `except JbenchError` branch (stderr), never `_interrupted_write`. Change: one cancellation rule in Task 5 step 7 — a cancellation during the POST stays the unknown case (exit 10, as for creates); once the new op's outcome line is durable, a cancellation anywhere later (confirm read, conflict re-read, the step-8 conflict picker, step 7a) propagates unchanged, so `asyncio.run` raises `KeyboardInterrupt` and `_interrupted_write` renders the logged outcome (stdout for acked/confirmed). `_acked_error` is removed from Task 5's consumed interfaces. The Task 6 stdout/JSON assertions stay.

### Second-pass resolution (2026-12-21)

All three accepted and fixed; none rejected. Open at the time: the human's approval; the human asked for a third pass. (The fix for 2-3 was later replaced; see the third pass.)

## Third pass (reviewer, 2026-12-21)

Static review of the second revision, plan mode (no files written, no tests, lint, OpenSpec validation or live Jira). The reviewer confirmed the singleton-selection (2-1) and stale-recovery (2-2) fixes and found no further concrete issues in them. Verdict: fix 3-1 before approval.

### 3-1. Cancellation recovery covers the CLI, but not both interfaces and cancellation types — MAJOR

Locations: plan lines 259 and 315–318; `src/jbench/tui/console.py:285–315`; `src/jbench/tui/tui_ui.py:184–188`; `src/jbench/ui.py:26–39`.

- What this is: After a durable outcome, the service now propagates `CancelledError`, relying on the CLI to reconstruct the logged result.
- Problem: In the TUI, Ctrl+C during the post-ack read instead reaches `_fail("cancelled", …)`, which reports cancellation and restores the submitted command despite Jira's acknowledgement. Also, cancelling a re-offered picker raises `errors.Cancelled`, not `asyncio.CancelledError`; an aborted CLI prompt therefore bypasses reconstruction and returns 130 instead of the durable rejection's 7/8.
- Fix: Define outcome-aware cancellation handling for both interfaces and both exception types, scoped to the current command. Add tests for TUI cancellation after acknowledgement and cancelling a conflict picker: acknowledged results must remain visible, rejected outcomes must retain 7/8, and cancellation before sending must retain 130.
- If we skip it: A completed write can be presented as cancelled and offered for repetition, while equivalent CLI and console interactions report different outcomes.

**Response (2026-12-21): accepted, fixed in the plan; replaces the second-pass fix for 2-3.** Confirmed in the code: the console catches the worker's `CancelledError` in `_fail("cancelled", …)` and refills the input (`console.py:285–289, 302–315`); a dismissed prompt raises `errors.Cancelled` (`tui_ui.py:184–188`, click `Abort` in `ui.py:38`), which the CLI's `KeyboardInterrupt` path never sees. The 2-3 fix had strayed from capture's own pattern (`_acked_error`, `_rejected_on_cancel`), which maps a cancellation to an error describing what the log already holds and works in both interfaces. Change:
- Task 5, one cancellation rule in `TransitionService.change`: it tracks the latest outcome this command logged; a `CancelledError` or `Cancelled` maps by it — nothing sent → re-raised unchanged (130 / "cancelled"); `acked` → exit 12 with `op`, mark stays `acked`; rejected → 7 (conflict) / 8, including a cancelled re-offered conflict picker; unknown → 10.
- Task 5 step 7a (supersede) moves to right after the new op's outcome line, before the confirm read (still satisfies finding 1); after `confirmed` nothing in the service awaits, so only one cancellable window follows an ack.
- Task 6: a post-ack Ctrl-C is exit 12 on stderr (JSON error with `op`), as creates are today; `_interrupted_write` remains for a `KeyboardInterrupt` outside the service (during close), which prints the stdout result. The Task 6 tests from finding 4 were revised to match.
- Task 8: the console's `_fail` never refills the input for exit 10 or 12, the board's existing draft rule (`board.py:736–740`). This also changes existing create behaviour (a cancelled acked `add` no longer refills the input); approved by the human 2026-12-21.
- Tests: Task 5 `test_cancel_during_confirm_read_is_acked_exit_12`, `test_cancelled_conflict_picker_keeps_rejection_exit_7`, `test_cancel_before_send_propagates_unchanged`, revised `test_cancel_while_marking_superseded_keeps_new_outcome` and `test_conflict_read_cancelled_keeps_rejection`; Task 6 `test_sigint_during_confirm_read_exit_12`, `test_sigint_during_confirm_read_json_error_has_op`, `test_ctrl_c_in_conflict_picker_exit_7`, `test_ctrl_c_in_picker_before_send_exit_130`, `test_sigint_during_close_after_confirmed_prints_result`; Task 8 `test_console_cancel_during_confirm_read_shows_acked`, `test_console_escape_on_conflict_picker_reports_rejection`, `test_console_cancel_before_send_restores_line`, `test_console_cancelled_acked_create_not_refilled`.

### Third-pass resolution (2026-12-21)

Accepted and fixed. The human approved the plan on 2026-12-21.
