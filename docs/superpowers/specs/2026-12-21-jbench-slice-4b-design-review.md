# jbench slice 4b — adversarial design review

- Design: `docs/superpowers/specs/2026-12-21-jbench-slice-4b-design.md`
- Reviewer: GPT Sol (independent model family), plan mode, 2026-12-21. Static review of the design, assuming ordinary single-user use with CLI and TUI processes running together. The reviewer ran no tests and made no live Jira calls.
- Verdict: fix 1 and 2 before approval; resolve the smaller command and draft-lifecycle gaps in the design.
- Line numbers refer to the design as reviewed (before the fixes recorded in the responses).

## Summary (reviewer)

The 4b design adds project pins/aliases and optional capture fields shared by the board, console and CLI. Two MAJOR issues and three smaller gaps.

## Findings

### 1. Board-selected option IDs can resolve to a different option — MAJOR

Location: design lines 51 and 61.

- What this is: The board emits option IDs when names contain commas or are ambiguous, but CLI resolution tries names first.
- Problem: Given option id=1, name="North, South" and another id=2, name="1", selecting the first produces Region=1. The CLI interprets that as the second option's name and submits ID 2.
- Fix: Define an unambiguous ID representation and make board-generated commands use it. Test that ID/name collisions preserve the selected option.
- If we skip it: A successful create can silently contain a value the user did not select.

**Response (2026-12-21): accepted, fixed in the design.** The mix-up came from the builder-check call "names first, then ids". Change: an id is written `id:<id>` and is never matched as a name; a plain value is only ever a name. The board composes `id:<id>` whenever the chosen option's name is ambiguous, contains a comma or itself starts with `id:`. The reviewer's case is named as a test.

### 2. Concurrent config updates can erase successful alias changes — MAJOR

Location: design lines 40–43; `src/jbench/config.py:141–153`; `src/jbench/tui/app.py:157–169`.

- What this is: Pins and aliases become persistent settings that affect write destinations.
- Problem: The design leaves concurrent-update handling unspecified. The existing config helper reads and replaces the whole file without locking: a TUI layout save can read the old config, then overwrite an alias saved successfully by another process.
- Fix: Require serialization of the complete config read-modify-write operation, including existing preference writers. Add a deterministic concurrent-update test.
- If we skip it: Pins or aliases can disappear after success; losing an alias can also make later input resolve to a different, same-named project.

**Response (2026-12-21): accepted, fixed in the design.** Confirmed: `update_config` loads, changes and saves with no lock (the same race can already lose a remembered issue type today). Change: `update_config` holds an exclusive inter-process lock (`config.toml.lock`, the action log's `_lock` mechanism) across load → change → save; every config writer goes through it, including `init`'s `save_config`, `doctor` and the TUI layout save. Test: two threads paused inside `change`, both changes survive.

### 3. Issue-shaped aliases conflict with open — MINOR

Location: design lines 42–43; `src/jbench/services/workload.py:114–120`.

- What this is: The alias grammar permits names such as demo-1 and promises alias lookup in open.
- Problem: Existing open demo-1 treats that input as an issue reference before project lookup. An accepted alias demo-1 → OPS therefore behaves differently in add -p and open.
- Fix: Reserve issue-key-shaped alias names to preserve the established issue-opening contract. Test this rejection explicitly.
- If we skip it: A valid alias can open an unrelated issue instead of its project.

**Response (2026-12-21): accepted, fixed in the design.** Alias names shaped like an issue key (`links.ISSUE_RE` after upper-casing) are refused.

### 4. Added optional fields have no defined removal path — MINOR

Location: design line 51; `src/jbench/services/fields.py:56–80`.

- What this is: Repeated Tab adds or edits fields, while Esc preserves the draft.
- Problem: After adding Description, there is no specified way to omit it again. Clearing its form value does not work with the reused serializer, which rejects blank values.
- Fix: Define a removal action for an already-added optional field. Test that it disappears from the composed command without losing the summary or other values.
- If we skip it: Users cannot undo an optional-field choice cleanly.

**Response (2026-12-21): accepted, fixed in the design.** Choosing an already-added field in the `tab` picker asks `Edit` / `Remove`; Remove drops it from the card and the composed command and leaves the summary and other fields untouched.

### 5. Stale pins cannot be removed — MINOR

Location: design line 41.

- What this is: unpin must resolve its project against Jira before saving.
- Problem: Once a pinned project is deleted or becomes inaccessible, unpin KEY fails and leaves the stale preference intact. It also cannot remove a known pin while offline.
- Fix: Remove an already-stored project key locally without requiring Jira resolution.
- If we skip it: Users must edit config manually to clean up stale pins.

**Response (2026-12-21): accepted, fixed in the design.** `unpin` and `alias --remove` match stored pin keys / alias names locally first, with no Jira call; only when nothing stored matches does `unpin` resolve a project name against Jira.

## Resolution summary (2026-12-21)

All five accepted and fixed; none rejected. Finding 1 corrects a builder-check call of the design author; finding 2 also fixes a latent race in existing code (remembered issue type, layout). Open at the time: a second pass on these fixes, then the human's approval of the design.

## Second pass (reviewer, 2026-12-21)

Narrow pass over the five amendments only (design and this file; no implementation, tests or live Jira). Findings 3–5 resolved. Verdict: strengthen finding 1 before approval; correct finding 2's test recipe.

### 2-1. Board-generated option names can still select a different ID — MAJOR

Location: design line 62; review response at line 23.

- What this is: `id:<id>` fixes the original numeric-name collision. However, the board may still emit plain names for ordinary, unambiguous options.
- Problem: Selection metadata could show ID 1 as Blue; after a metadata refresh, ID 1 is Azure and ID 2 is Blue. A board-generated Blue then resolves to ID 2, although the user selected ID 1.
- Fix: Require all board-generated option tokens to use `id:<id>`, including each multi-option selection. Keep name lookup for human-written commands; test changed metadata between selection and submission.
- If we skip it: The design still permits a successful write containing a different option from the one selected.

**Response (2026-12-21): accepted, fixed in the design.** The board now always composes `id:<id>` for every option and multi-option selection; names remain for typed commands. The card shows names, the echoed command ids. The reviewer's metadata-change case is named as a test.

### 2-2. The proposed concurrency test deadlocks with correct locking — MINOR

Location: design line 44; review response at line 34.

- What this is: The test puts two threads at a barrier inside their change callbacks.
- Problem: With the specified exclusive lock, the first callback waits at the barrier while the second cannot enter its callback. Both can never reach the barrier.
- Fix: Put start synchronization outside `update_config`. If the first callback is held, release it from the test controller — not from the second callback — and use bounded joins.
- If we skip it: Correct locking hangs the proposed test.

**Response (2026-12-21): accepted, fixed in the design.** The recipe now starts both threads with a barrier outside `update_config`, holds the first `change` on an event released by the test after checking the second has not entered, and uses bounded joins.

### Second-pass resolution (2026-12-21)

Both accepted and fixed. The human approved the design on 2026-12-21.
