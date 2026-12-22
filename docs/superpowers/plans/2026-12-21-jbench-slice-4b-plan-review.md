# Slice 4b plan — adversarial review record

Plan: `2026-12-21-jbench-slice-4b-selection-fields.md`. Design (settled): `../specs/2026-12-21-jbench-slice-4b-design.md`.
Reviewer: Sol (independent model family), read-only, one pass on 2026-12-22. Scope: design coverage,
task interfaces, tests for the risky cases. Not checked by the reviewer: runtime behaviour, post-4a
integration, pytest/ruff/OpenSpec, live Jira. Each finding below was checked against the code on
`main` at `57cff61` (slice 4a merged) before it was answered.

Verdict: fix 1–3 before approval; resolve 4–7 in the plan. No design decision reopened.

## Findings and responses

### 1. Adding fields breaks the board's child-capture route — MAJOR — accepted
Task 8 composed `add -p ref` for every draft with fields; for a child card `ref` is an issue key.
Confirmed: the board sends `sub PARENT` for child cards (`src/jbench/tui/board.py:755`).
**Change:** compose keeps today's split (`add -p PROJECT` for lanes, `sub PARENT` for child cards)
and appends `--type`/`--field`. New tests `test_child_card_fields_use_sub` (standard parent,
subtask type) and `test_epic_child_card_fields_use_sub` (epic, type Task) assert parent and type in
the FakeJira payload.

### 2. Removing all fields drops the resolved issue type — MAJOR — accepted
`--type` was attached only when fields remained; the design passes it whenever `tab` resolved a type.
**Change:** `--type` is appended whenever the draft has a resolved `FieldList` (`key in
draft_meta`), even with no field left; the card shows the type. New test
`test_type_kept_after_last_field_removed`.

### 3. Alias fixtures bypass alias lookup or need a forbidden alias — MAJOR — accepted
Confirmed: `-p web` is upper-cased to the key `WEB` before aliases are consulted
(`destination.normalise_project`), and Task 3 refuses `alias web WEB` while WEB exists.
**Change:** fixtures use `front → WEB` (no project FRONT), with project OPS named "front" to prove
alias-over-name; `front` is exercised through `add`, `open`, `list` and `context`. Task 3 adds
`alias web WEB` → exit 2. The design's config example (`web = "WEB"`) had the same flaw and now
reads `front = "WEB"`, marked as corrected.

### 4. Label decoding conflated with option decoding — MINOR — accepted
Labels are free text (`fields.serialize` splits on commas and refuses spaces).
**Change:** separate branches: multi-option items resolve by the option rule; labels are never
matched against options (`id:1` is the label `id:1`). Fixture gains a multi-option field (Teams).
New test `test_labels_literal_multi_option_resolved`.

### 5. Board picker needs an explicit optional-only filter — MINOR — accepted
**Change:** the picker lists exactly the `FieldList` entries with `required=False`; required fields
without a default stay with the existing prompt on `enter`. New test
`test_picker_lists_exactly_optional_fields` (OPS requires Due date without a default; exact list
asserted).

### 6. Stale-option test exercised the opposite cache condition — MINOR — accepted
Confirmed: the createmeta cache is per process and lives as long as the console
(`context.field_cache`), so a removed option still resolves and is sent.
**Change:** Review Focus 2 now separates the cases. Removed in Jira → sent, Jira rejects → existing
rejected-create path (exit 8, logged, never resent); on the board the card reopens with summary and
fields. Added since caching → one refetch, then resolve again (now for names as well as ids, since a
new option can be typed either way); still unknown → exit 2, nothing sent. Tests
`test_removed_option_rejected_by_jira_not_resent`, `test_new_option_refetches_once_then_exit_2`,
and Task 8 `test_failed_create_reopens_with_fields` uses the removed-option case.

### 7. Concurrency test assumed thread A wins the lock — MINOR — accepted
**Change:** no barrier. Start A, wait (bounded) until A has entered its change, then start B and
assert B has not entered; the test releases A; bounded joins. The design's test sentence carried
the same race and is corrected, marked as such.

## Other changes in the same edit
- Plan header: the branch is rebased onto `main` at `57cff61`; 4a's `on_write_done` hook and the
  board's create split are named as the base Task 8 extends.
