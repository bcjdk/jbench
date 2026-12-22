# jbench slice 4a — carry-over for slice 4b/4c

Slice 4a (status transitions, AC10) is complete on its branch and awaiting the human
gate before any live-Jira check. Acceptance: `tests/acceptance/test_slice4a.py` (AC10),
driving the CLI (`main`) and the workspace (Pilot) against `FakeJira` with
`DEFAULT_WORKFLOW`. Everything here was tested against the mock Jira only; the
register rows V14, V32–V34 are still `assumed`.

## What was built

- Adapter: `transitions(key)` (with `expand=transitions.fields`) and
  `transition_issue(key, id, fields)`; malformed transition metadata makes the whole
  list unreadable (`bad_response`, exit 11, nothing sent); `FakeJira` workflow,
  `move`, `post_functions`, `transition_outcome` (`lost_before`/`lost_after`).
- Selection: exact target matching (casefold + NFC, outer spaces stripped) on the
  destination status name, falling back to the transition name; `done` restricted to
  the Done status category; labels and literal `Text` rendering; transition field
  classification without capture's `JBENCH_SET` exclusions.
- Service: one `TransitionService.change` behind `status`/`done`/board `s`; `sent`
  line fsynced before the POST, `write_lock` only from `sent` through the POST to
  the outcome line; required-field prompts; stale-card note; conflict handling and
  re-prompting; superseding earlier unresolved transitions of the same issue; durable
  outcomes `acked`/`confirmed`/`acked-inaccessible`/`rejected`/`unknown`; cancellation
  mapped by the latest durable outcome.
- Reconciliation: `reconcile OP` for a `transition` op reads the issue (never
  resends), places it on the board by returned assignee, marks `observed` when the
  target was reached or the issue moved elsewhere, and keeps `unknown` when it is
  still at the from-status.
- CLI: `jbench status KEY [TARGET]...` and `jbench done KEY`, `--json` with eight
  keys, exit codes 0/3/6/7/8/10/12/130, interrupt reconstruction for a transition
  result; console runs the same commands and no longer refills the input after exit
  10 or 12 (also for creates; approved by the human).
- Board: `s` on a selected card, card menu `Change status…`/`New subtask…`, status
  marks (`◌ → Done`, `? → Done` with `r reconcile · x dismiss`, `→ Done unconfirmed`,
  `≈ Done`), `r`/`x` on marked cards, startup recovery installs marks without
  overwriting a newer status change (`recover_mark` token guard), help lists `s`.
- Docs: README, troubleshooting, verification register (V14 used by `transitions`,
  V32–V34), support matrix (transitions mock-only), OpenSpec deltas
  (`workflow-transitions`, `command-line-contract`), tracker 5.2 ticked.
- `scripts/demo_workspace.py` got the demo workflow in Task 8 (already committed);
  no further change was needed in Task 9.

## Decisions T1–T10 (accepted 2026-12-21; amendments from the adversarial review)

Adversarial plan review by an independent model (GPT Sol), 2026-12-21: first pass six
MAJOR findings, second pass two MAJOR and one MINOR, third pass one MAJOR; all
accepted and fixed in the approved plan (record:
`docs/superpowers/plans/2026-12-20-jbench-slice-4a-adversarial-review.md`).

- **T1 accepted:** no matching transition → exit 6 (`no_such_transition`), message
  lists the available transitions; an empty list says no transitions are available
  to the user (end of workflow, or lacking permission).
- **T2 accepted:** `status`/`done` JSON is exactly
  `{op, state, key, url, project, from, to, status}`; `assignee` omitted; `status`
  is the status read back from Jira (or observed).
- **T3 accepted, amended:** `done KEY` only considers Done-category destinations:
  exactly one executes, several picker / exit 3, none exit 6. If any available
  transition has an unrecognised status category, `done` never auto-runs — it offers
  the transitions even when only one exists (first-pass finding 6, second-pass
  finding 2-1). Separately, a malformed transition entry makes the whole list
  unreadable (`bad_response`, exit 11, nothing sent), never a shorter choice set
  (first-pass finding 6).
- **T4 accepted:** exact match on destination status name (casefold + NFC, outer
  spaces stripped); only if none matches, exact match on transition name; unquoted
  words joined with one space; several matches → picker / exit 3.
- **T5 accepted, amended:** before a new status change of KEY, earlier unresolved
  transition ops for KEY are settled by the fresh read (target reached or other
  status ≠ from → `observed`); old ops still at their from-status are marked
  `abandoned reason=superseded` only if the new op reached `sent`, after the new
  op's outcome line is durable, before the confirm read, outside the lock
  (first-pass finding 1; third-pass finding 3-1 moved it before the confirm read).
  No `--new-despite-unknown` for transitions.
- **T6 accepted:** no extra field round after a 400; transition fields arrive with
  the transitions list, so a non-conflict 400 is shown verbatim (sanitized), exit 8.
- **T7 accepted, amended:** (a) the start read differs from the card → card updated
  and note `KEY changed in Jira: now <status>`, picker from fresh data; (b) after any
  prompt the status is re-read before sending, a change → conflict; (c) a 400/409 is
  logged first under the lock, then the issue is re-read outside the lock
  (first-pass finding 2); status ≠ from → extra `rejected reason=conflict
  status=<now>`, card updated; a failed, refused or cancelled re-read keeps the
  original rejection. Interactive re-offers the picker from fresh data, at most 3
  rounds; non-interactive exits 7 listing now-available transitions. Confirmation
  and conflict reads place the issue by returned assignee (`place`), not by prior
  board presence (first-pass findings 3 and 5). Accepted edge: `place` decides by
  assignee only, so an old issue changed within Done shows in DONE until the first
  complete refresh after ack retention (≤10 min).
- **T8 accepted, amended:** marks overlay the card badge: `◌ → Done` (sent),
  `? → Done` (unknown, bottom edge `r reconcile · x dismiss`), `→ Done unconfirmed`
  (acked), `≈ Done` (observed). A confirmed transition just updates the card; `≈`
  clears on the next complete collection or `x`, and `x` never forgets the op.
  Startup recovery uses `recover_mark` with a token taken before the log read so a
  newer status change's mark is never overwritten (second-pass finding 2-2). Console
  `_fail` never refills the input for exit 10 or 12 (third-pass finding 3-1),
  applying to creates too (approved by the human 2026-12-21).
- **T9 accepted:** transition fields use the capture classification rules without
  `JBENCH_SET` exclusions; a required `assignee`/`reporter` on a transition screen is
  unsupported (exit 3, field named, `jbench open KEY`).
- **T10 accepted:** an operation in flight in another process shows as `?` in a
  newly started workspace until reconciled; jbench does not reconcile automatically
  on start (it would race the other process's own outcome line). Documented in
  troubleshooting.

Cancellation rule (third-pass finding 3-1, accepted): one rule in
`TransitionService.change` maps a `CancelledError` or `Cancelled` by the latest
outcome this command logged — nothing sent → re-raised (130 / "cancelled"); `acked`
→ exit 12 (`op`, mark stays `acked`); rejected → 7 for conflict else 8, including a
cancelled re-offered picker; unknown → exit 10.

## Rulings (one line each)

- R1 (amended): `confirm_transition` gains optional `issue_id`; on the no-card
  reconcile `acked` path it takes `ack_at = store.token()` before the read token and
  calls `note_ack(issue.id, at=ack_at)` after the read, so `place` accepts the ack.
- R2: REST POST tests live in `tests/jira/test_rest_writes.py`, list tests in
  `tests/jira/test_rest_client.py`, following the repo's existing split.
- R3: `fields.classify(fields, skip=frozenset(JBENCH_SET))` with the default
  preserving existing behaviour exactly.
- R4: reconcile still-at-from plus interactive "Decide later" behaves like
  non-interactive: exit 10 with `still in "<from>" — run jbench status KEY to choose
  again`.
- R5: the "unassigned / left your board" note is shown only when the issue had a
  card on the board before the status change.
- R6: on `acked-inaccessible` the service drops the status mark (final state per
  design §4.5, nothing worth reconciling).
- R7: the plan's `rich_render.py` edit was waived — the existing renderer already
  renders literal `Text`, and Task 6 added the hostile-markup test.
- R8: the reviewer's minor (no direct test that `main()`'s `KeyboardInterrupt`
  branch renders a `TransitionResult`) was raised to must-fix and covered, guarding
  first-pass finding 4.

## Deferred minor findings

- Pre-existing OpenSpec >500-character warnings in `command-line-contract` ("Stable
  exit codes"), `onboarding-identity` ("Sign-out and local data removal") and
  `task-capture` ("Projects named by key or exact name"): still present, not
  introduced by 4a; keep quoting them in reports until a docs pass splits them.
- `tests/tui/test_board_model.py:257–258` uses statuses "Observed"/"Closed" outside
  the global synthetic example list (synthetic, not a privacy issue; the plan itself
  uses Closed).
- Slice-3 carry-over still open for 4b/4c: at 80×24 the pending-create card hint is
  truncated (status-mark readability at 80×24 is tested); show the assignee's display
  name in the "not on your board" note; optional fields at capture (D2) with a CLI
  `--field`; rejected-create wording and other slice-3 deferred items remain in
  `2026-12-15-jbench-slice-3-carryover.md`.
- An old issue changed within the Done category shows in DONE until the first
  complete refresh after ack retention (≤10 min): `place` decides by assignee only
  and `Issue` has no category-change date (accepted edge, first-pass finding 5).
- Cross-process pending transitions are documented (T10), not reconciled on startup:
  accepted behavior.

## Documentation and screenshots

- `docs/screenshots/readme-*.png` were **not** regenerated in slice 4a. `s` is a
  hidden binding (`show=False`, so the footer is unchanged), the `F1` help is not in
  any README screenshot, the demo data has no status marks or unresolved operations,
  and none of the README screenshots shows the changed card menu or marks; the
  board's default look did not change. Regenerate if 4b/4c changes the default look
  or adds a README screenshot showing help/marks.
- README notes the console change: after exit 10 or 12 the line is not put back in
  the input.

## Slice 4b and 4c entry conditions

- **4b plan branch:** `jbench-slice-4b`; rebase it on `main` after 4a merges before
  executing 4b. 4b covers project selection (pins, aliases, recents ranking) and
  optional fields at capture (D2, with `--field`), plus the slice-3 carry-over
  assignee display-name note if still open. Review and approve the rebased plan if it
  changed.
- **4c (`jb` shorthand, AC11):** write and approve the 4c plan from design §8.3;
  record the manual shell matrix in `docs/support-matrix.md`.
- **Live verification before any release-note claim:** a human-approved live check
  must move V14, V32–V34 (transitions) from `assumed` to `verified-live` for an
  explicitly approved site, project, issue and transition. The slice-3 capture rows
  V10, V13, V27–V30 still await the same kind of approved live check. V09 and V26
  are `verified-live` only for what the register records (V09: creates with
  `properties` succeeded; V26: issue types and fields were read, required-field
  prompts were not exercised). Still open for V09: how Jira Cloud rejects an unsupported
  `properties` payload on create (`errors["properties"]` vs `errorMessages`; FakeJira
  assumes `errors["properties"]`), carried from the slice-3 entry conditions.
- **README screenshots:** regenerate when the default board look or a shown screen
  changes (see above); the demo workflow in `scripts/demo_workspace.py` already has
  Start/Close/Back to To Do for `s`.
- **Deferred items above** are safe to carry into 4b/4c planning; none blocks the
  human gate.
