# jbench slice 2 — carry-over for slice 3+

Slice 2 (split workspace) is complete on branch `jbench-slice-2`: 603 tests, ruff clean, `openspec validate` valid; final whole-branch review approved after one fix wave. Human-approved visual refinement applied (`docs/screenshots/`). This file preserves what is not yet done.

## Slice 3 entry conditions (must be done before any write path)
- **Writes gated on a verified identity** (design §6.3): expose the verification state on `AppContext` (today private `Syncer._verified`); writes wait for or require it; refuse while the identity check is failing.
- **No adapter close under in-flight requests:** `Syncer._resume` calls `ctx.reset()`, closing the shared client while console/preview requests may run (for a POST this becomes an uncertain outcome). Wait for idle or refuse while busy; on an identity change after re-init require a restart or rebind console history to the new identity.
- **Ack re-read before removal** (design §4.6): add an accessor for ack-retained records and re-read them once before removal (deferred from Task 3).
- **Store/lane repaint for operation states:** `LaneModel.signature` must include any per-card pending/uncertain state.
- Validate issue/project keys with `links.ISSUE_RE`/`PROJECT_RE` before building any write path; action log dir fsync and `fchmod(0o600)`; cancellation during a sent write → `unknown` (exit 10), not 130 (from the slices 0–1 carry-over).
- Theme roles `context`, `pending`, `uncertain` exist but have no consumers yet; the `jbench ›` prompt slot is reserved for the working context.

## Before first public push
- Done 2026-12-15: GitHub Actions pinned to commit SHAs (latest patch of the majors in use). Still open: run the pending manual checks in `docs/support-matrix.md` (real terminals, tmux, mouse, link clicks, F-keys, browser launch on Linux/Windows).

## Deferred minors (task reviews; final reviewer triaged as "can wait")
- Task 1: minor (deferred): EINVAL→141 on all platforms (limit to win32?); vacuous assertion in test_reset_clears_state_when_close_fails.
- Task 2: minor (deferred): ui.console_height no lower bound; history tests for trailing-whitespace dup / oversized file.
- Task 3: minor (deferred): synced_at set at apply not run start; subscriber exception stops others; _acks growth; duplicate ids keep first; overclaiming test name.
- Task 4: minor (deferred): move() with selection in a now-collapsed lane (caller must reselect after collapse — Task 5 must do so); redundant min(row,n).
- Task 5: minor (deferred): _reveal ignores header/+N more offsets; summary chunk join cosmetic; tests lack resize/CJK/column-move/unmount coverage beyond what fix round adds.
- Task 6: minor (deferred): spans over ellipsis (truncated parent label opens full key — acceptable); linear lane-index scan on click; slow test has no latency budget (Task 13 perf covers targets).
- Task 6: minor (deferred): header count may be cut below ~12 columns.
- Task 7: minor (deferred): compact expand while small not saved; _refresh_header query during teardown; store subscription never unsubscribed.
- Task 8: minor (deferred): ActionLog lazy build race at startup (to_thread from syncer and console); snapshot-vs-early-R start race (self-repairing); 429 Retry-After is handled inside RestJira for idempotent reads (design §4.6 satisfied at client level).
- Task 9: minor (deferred): `refresh/mode/quit --json` give Click "no such option" instead of workspace_only; launch cleanup untested / _launch doesn't close ctx if run() raises before mount; echo test reaches into private _segments; _do_quit returns Message after exit().
- Task 10: minor (deferred): BROWSER on macOS prints URL (conservative, documented; doc overstates for Linux); echo "(from board)" wording for preview/menu/console opens; launched GUI browsers inherit stdout/stderr (may scribble on TUI) — note for Task 14 visual gate.
- Task 10: minor (deferred): opener._launch doesn't catch arbitrary Exception from controller.open (fails safe, exit 1, URL not printed); plan text still names tui/open.py.
- Task 11: minor (deferred): load-vs-early-append window at mount; history write failures silent; tests for modal up/down, empty ctrl+r, enter on empty match.
- Task 11: minor (deferred): lock test is a weak guard (race timing-dependent).
- Task 12: minor (deferred): global help lists context-inapplicable keys; mid-word completion leaves tail; tab while busy ungated/untested.
- Task 14: minor (deferred): board_render tests dropped count assertion; Lane link_style properties maybe redundant; priority span offset assumes untruncated edge label.
- Final re-review: opener no longer raises sys.audit('webbrowser.open'); Console constructor registers the history-clear handler as a side effect; conftest browser guard now fails quietly (launched=False); action_set_mode('split') applies layout twice.

## Rulings made during slice 2 execution
- Ruling: carry Task 1 minors into Task 7 dispatch (Task 7 rewrites app.py/console wiring): (1) restore old line only if self._worker is still the cancelled worker; (2) suppress exceptions in TuiUi._close; (3) JbenchApp.check_action returns False on NoMatches; (5) make test_cancel_running_logs_once_after_unwind deterministic via asyncio.Event; (7) on_unmount suppresses aclose errors — cost: small.
- Ruling: carry Task 2 minors into Task 11 dispatch (history in console): atomic history write (temp+os.replace), sanitize on load, also exclude lines starting with `jbench init`/`jb init` — cost: small.
- Ruling: design §4.6 "re-read once before removal" of ack-retained issues deferred to slice 3 (acks only arise from writes) — slice 3 adds an accessor for ack-retained records — cost: none in slice 2.
- Ruling: include "blocked is sticky against fail()/collections until clear('empty')" in fix round (same security path) — cost: trivial.
- Ruling: cards do not show subtask progress ("1/2 subtasks" in design mock) — search results carry no subtasks (list fields), so the board can't know them; preview shows subtasks — cost: less info on cards.
- Ruling: include casefold() filtering and docstring notes (reselect may return hidden rows → caller expands) in this fix round — cheap.
- Task 5: implementer DONE_WITH_CONCERNS 294be6c (434 passed). Ruling: '+N more' is reached by moving down (auto-expand) rather than enter; its text should say how ('+N more (↓ to expand)'); Task 6 adds click-to-expand on that line — cost: trivial. → review (sonnet)
- Ruling: a collapsed lane is navigable as one header position (Selection row = -1, column 0); up/down step through it like a card row; `z` or `enter` on it expands; selected header shows `»` before the lane key; board_model.move/_selectable/selected_issue updated accordingly (selected_issue returns None on a header) — keyboard-only users must reach every lane — cost: small change to Task 4 model.
- Ruling: context menu on right button (3) only; middle/other buttons do nothing (prevent default) — design says right-click — cost: trivial. Include in fix round.
- Task 7: implementer DONE_WITH_CONCERNS 695f758, 9466fb4 (471 passed). Ruling: tiny (<80x24) and too-small (<60x15) thresholds apply when BOTH dimensions are below (AND) — the plan's own 100x20 test requires split+compact; narrow-but-tall terminals get split with auto-compact — cost: a 70x40 terminal shows split with compact cards. Board loading moves to Task 8 (PoC loader removed). → review (sonnet)
- Ruling: carry to Task 9 (touches app.py): ctrl+t does nothing in too-small mode (don't overwrite mode); add tests for F-keys/ctrl+t with a modal open and escape in console while busy. Carry to Task 13: AC6 test types every board single key incl. h, l, :, and all others — cost: small.
- Ruling: carry to Task 9: (a) console `init` rejection is load-bearing for identity safety (outside ctx.reset() not observed by Syncer) — test that a rejected init never calls ctx.reset(); (b) Syncer status shows "retrying…" when the retry is in flight (left <= 0); (c) capability-save warnings from the Syncer path logged to the console — cost: small.
- Ruling: carry to Task 10 (reworks board open path): skip the `open KEY` echo when the console is busy (or echo only when the command starts); test that a failed `show` does not call on_issue — cost: trivial.
- Ruling: `--links never` does not disable in-app click spans in the workspace (it controls terminal OSC 8 only) — document in README in Task 13 — cost: none.
- Ruling: include in fix round: move tui/open.py → src/jbench/opener.py (CLI service must not import tui); toast with the URL when Opened.launched is False (feedback when console hidden) — cost: small.
- Ruling: include serialized history appends (in-process overlapping load-then-rewrite loses entries) in the fix round — data loss — cost: small.
- Task 12: implementer DONE e7eb9fe (564 passed). Ruling: Tab on an empty console lists commands (focus moves via ctrl+t/escape instead); F1 opens contextual help from any pane — keeps console help reachable — cost: Tab never leaves an empty console. → review (sonnet)
- Ruling: include in fix round: Click Choice argument completion (`mode b<tab>`), issue-key completion for every command taking an issue key, consistent whitespace word splitting — cheap and requested — cost: small.
- Task 14 step 3: HUMAN approved ALL 10 styling proposals (2026-12-14). Ruling: #6 ragged borders — implementer applies the 'drop right border' fallback only if a cell-width check in Pilot reproduces the raggedness; otherwise leaves borders and notes it — cost: none. #8 disables Textual command palette (ENABLE_COMMAND_PALETTE=False) per design §3.4. Dispatching implementer (sonnet).
- Ruling: T9 ruling revised — console show/preview only update issues already on the board (store.get); slice 3 inserts via its own ack path — cost: none.
- Ruling: one fix wave covers Critical 1, Important 2,3,4,5,8,9 + README --links wording, opener catch-all, AC6a through real console path, _launch return_code, close screenshot item 4. Important 6 and 7 become slice-3 entry conditions (writes don't exist yet) recorded in the carry-over doc — cost: slice 3 must start with them.

## Human functional test (2026-12-15) — findings and fixes

- Right-click (iTerm2, two-finger click) shows the terminal's own menu: the terminal keeps the button. Fixed: `m` opens the card menu from the keyboard; troubleshooting note.
- `?` typed in the console was an unknown command. Fixed: a bare `?` runs `help`.
- Console output could not be selected/copied (Textual's RichLog has no selection). Fixed: ConsoleLog supports drag-select + ctrl+c (OSC 52), with a toast and an F1/troubleshooting tip (iTerm2 clipboard setting; Option/Shift-drag fallback). Known ceiling: wide (CJK) glyphs skew the selection, as in Textual's Log.
- No way to remove credentials. Added (approved by the product owner): `jbench logout` (token only, identity event logged) and `jbench logout --purge` (all jbench dirs, confirm or `--yes`, refuses with unresolved ops unless `--force`). Standalone-only. Spec: onboarding-identity "Sign-out and local data removal"; design §4 command list.
- Noted, not fixed: `jbench show <malformed key>` reports the missing token before the invalid key (no request is sent). Folded into the slice-3 entry condition "validate keys before writes" — validate before the token lookup.
- Independent review (fresh Opus subagent) of the logout + TUI fixes: approve with fixes. Fixed: logout/purge work without a keychain (headless Linux/CI/containers); ctrl+c cancels a busy command even with console text selected; purge confirmation says to quit open workspaces; partial-failure message; empty Windows appauthor folder removed; cache-key invariant documented; tests for nested/shared folder layouts, exit 9, CLI exit codes 3/2, sanitized display name. Accepted risk: a workspace left open during purge can recreate its board/history (documented, not locked).
- Card titles now wrap at word boundaries (found while making README screenshots); words wider than the card are still chopped.
