# jbench slice 3 — carry-over for slice 4+

Slice 3 (task capture) is complete and merged to `main` (PR #1). Acceptance: `tests/acceptance/test_slice3.py` (AC7, AC8, AC9 a–f), against the mock Jira. After the merge, capture was checked by hand against one live Jira Cloud site (2026-12-16); `docs/verification-register.md` records which rows that moved to `verified-live` and which are still `assumed`. This file preserves decisions and what is not yet done.

## What was built
- Write gate and identity: `AppContext.generation`, `ensure_verified()`, `write_lock`; `reset()` waits for in-flight writes.
- Action log operations (`sent`, `rejected`, `unknown`, `acked`, `confirmed`, `acked-inaccessible`, `abandoned`), fsynced `sent` line, recovery scan, `jbench log pending`.
- `add`, `sub`, `context` (CLI and console, one request/service path), destination resolution, assignee modes, required-field dialog, unsupported-field refusal with `jbench open KEY`, loop guard.
- Reconciliation (`jbench reconcile OP`): entity-property marker, relative-window JQL, candidates, explicit "create again".
- Board capture: `n`/`N`, inline editor, pending/unknown/acked cards, `r`/`x`, `[+]` lane header.
- Task 13 (approved 2026-12-16): a project NAME is accepted wherever a project is named (`add -p`, `context`, `list -p`, `open`), via `resolve_project` in `services/destination.py`. Exact whole-name match (casefold + NFC, outer spaces ignored); no match → exit 6 with up to 5 similar `KEY  Name`; duplicate names (incl. Unicode twins like `Straße`/`STRASSE`, NFC/NFD) → exit 2 listing them. Key wins (revised rule 3, 2026-12-16): key-shaped input goes to `get_project` first (404 falls through to the name); for write destinations one query notes a different project named like the key (warning, not refusal). Board lanes and reconcile create-again pass `project_is_key` and make no name lookup. Listing more than 100 pages refuses (pass the key) instead of returning a partial list. The name travels only as the `project/search` `query` parameter (register V31), never JQL or a path; malformed input (empty, >255, Cc/Cf/Zl/Zp) is rejected before any request. Writes, the log, the context and its export line carry the key. An issue-key-shaped input that no project is named stays a usage error (exit 2), keeping the slice-3 contract.

## Decisions
- D2 (accepted by the user 2026-12-15): `tab` optional fields at capture time are deferred to slice 4 (needs a CLI `--field` for parity). Required fields are fully supported.
- D7: identity change while running: `generation` bumps on every `reset()`; a capture refuses to send if it changed (exit 4); a different account blocks the workspace ("identity changed — restart jbench").
- D8: reads are not guarded against `reset()`; a read interrupted by one fails with a network-class error and is safe to repeat.
- D9: the CLI warns about unresolved operations before write commands and on `doctor`/`log`; read commands stay quiet.
- D10: an ack-retained issue omitted by a complete collection is re-read once on its first omission, not at expiry.

## Rulings (one line each)
- R1: T1 sets `ctx.store` and clears it on identity mismatch; dropping pending in `clear()` is T2.
- R2: T4 adds the metadata caches and clears them in `ctx.reset()`.
- R3: `confirm(...)` is a module-level function in `services/capture.py`, reused by reconcile.
- R4: T7 touches `context.py` only if needed.
- R5: createmeta list key accepts `values` as a fallback.
- R6: `resolve()` takes `recent` (project keys, newest first) from the action log.
- R7: datetimes serialize as `yyyy-MM-dd'T'HH:mm:ss.SSSZ` (offset without colon); register V28.
- R8/R10: an interrupt after a sent-then-rejected create exits with the code `classify` maps its reason to (auth 4, rate_limited/network 11, others 8), never 130; `not_sent` stays 130.
- R9: the old op is marked `abandoned` only after the new op's `sent` line is written, so a failed create-again never drops a capture.
- R11: README PNG screenshots were not regenerated in slice 3 (needs a headless-Chrome render); regenerate if the layout is judged to have changed.
- R12: the final-review fix wave also took the cheap minors (interrupt exit codes match `classify`; cancelling a follow-up prompt after a rejected create exits 8; `_send` refuses when identity is blocked).
- Project names (user-approved 2026-12-16): a key always wins over a same-named project, with a note naming the other project (Jira's own precedence; decided by the user after review showed the original "refuse on clash" rule made such a project unreachable). Board and reconcile pass exact keys and skip the name lookup.
- R13: an issue-key-shaped `-p` value (e.g. `DEMO-1`) with no project of that name stays a usage error (exit 2).
- R14: `open` treats issue-key-shaped input as an issue; a project named like `Migration-2024` opens by key.
- R15: an exact ASCII name (`STRASSE`) with a casefold twin (`Straße`) that Jira's search does not return is not detected (see deferred findings).

## Deferred minor findings
- An ASCII project name typed exactly (e.g. STRASSE) does not detect a casefold twin (Straße) that Jira's search doesn't return; closing it needs a full project listing per name-based write.
- Capture service: `_choose_type` lacks annotations; pre-fill test would hang rather than fail if defaults broke; datetime truncates sub-ms, no test for negative offset or fractional seconds; `MARKER_WARNING` lost on the error path; summary-rejection service test only checks request construction; cancel during the confirmed append exits 12 (safe); the `sent_ops` growth check has a false positive if a TUI capture runs concurrently (console is busy-gated, so unlikely).
- Store/sync: reappearance re-arm untested (test uses `note_ack`); `take_rereads` returns keys so `_id_of` scans; `store.remove` has no token guard (race harmless, add a ponytail comment); a pending-only lane uses `Project(id="")` (links resolve by key); `names={}` noqa B006; token-before-`get_issue` order unpinned.
- Fake/contract: `search_lag` counts every search; contract test on the REST side only checks mock wiring.
- Reconcile/CLI: a cross-process race between CLI `reconcile` and a TUI in-flight POST plus explicit create-again is an accepted risk (documented); `seen` skips the re-check after NOT_FOUND (deliberate); `--json` stderr warnings mention other ops; cross-test import of the `fm`/`ScriptedUi` override.
- TUI: `FieldsScreen.on_mount` crashes on empty specs (guarded by the caller); successful-create field values pre-fill the next add for the same project/type (by design); the subtitle warning is not refreshed until a keystroke; `on_input_changed` has no `event.stop()`; 80×24 truncates the pending-card hint.
- Tests: the acceptance suite reuses helpers from the capture test modules (cross-test imports).

## After the merge (2026-12-16)
- Board columns: the user saw a project's Jira board with a REVIEW/QA column that jbench folds into IN PROGRESS. Decision (user): keep the three status-category columns so every project row lines up; a card whose real status is not its column's name shows it top right, opposite the key, in the `status` theme colour (design §6.8 "card shows the real status name"). Per-project column mapping and copying Jira board columns were both offered and declined for now.
- Operation ids are unique within a process (Windows clock tick exposed repeats in CI); TUI shutdown ignores late focus events.

## Slice 4 entry conditions
- `ActionLog.keys_of_other_ops` must filter `action=create` once transitions log `key=` too (today every line with a key counts as another operation's key).
- Show the assignee's display name in the "not on your board" note (today it only says the issue was assigned elsewhere).
- A live create from another process shows as `?` in a newly started TUI until reconciled (no cross-process pending state); decide whether to reconcile on start or leave it explicit.
- Flaky `tests/tui/test_tui_ui.py::test_fields_overlay_returns_text_and_option`: fixed 2026-12-20 (PR #2). Root cause was not Select timing: tests waited for `app.screen` to be the modal, which happens on push, before it mounts and focuses its field, so a first key could be lost (CI: "core" arrived as "ore"). All modal waits now use `wait_for_screen` (mounted and focused); regression test `test_wait_for_screen_means_ready_for_the_first_key`. Not a user-facing bug: the gap closes before the dialog is drawn.
- 80×24: the pending-card hint is truncated; check readability when slice 4 adds more card states.
- README screenshots (`docs/screenshots/readme-*.png`): regenerated 2026-12-20 (lanes show `[+]`, a card shows its real status `In Review`); regenerate again when slice 4 changes the board.
- `reconcile`: an OSError writing the `acked` line after a marker match or user pick still exits 1 without naming the key (op stays unresolved, so the duplicate guard fires and a rerun finds it again); route those appends through `_logged` like `confirm`. If both the replacement create and the `abandoned` append fail, the abandon warning is dropped (old op stays unresolved — safe).
- Operation ids are unique per process (counter within a millisecond); two separate jbench processes creating in the same millisecond still rely on 19+ random bits.
- Optional fields at capture time (D2), with a CLI `--field` for parity.
- Before any claim in release notes: a human-approved live check of capture (create, unknown-outcome reconcile, required fields) must move V09, V10, V13, V26–V30 from `assumed` to `verified-live`.
  - In that check, verify how Jira Cloud rejects an unsupported `properties` payload on create (`errors["properties"]` vs `errorMessages`); FakeJira assumes `errors["properties"]` (register V09).
