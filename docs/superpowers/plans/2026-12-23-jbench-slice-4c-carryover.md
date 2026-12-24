# jbench slice 4c — carry-over

Slice 4c (board-draft fix, acceptance test, 0.2.0) is in progress on branch
`jbench-slice-4c`: plan tasks 1–6 (the code and these documents) are done and
await the whole-branch review; the hands-on acceptance test (FUT), the
recorded results and the release (plan tasks 7–9) remain. Design:
`docs/superpowers/specs/2026-12-23-jbench-slice-4c-design.md` (approved
revision 4); plan: `docs/superpowers/plans/2026-12-23-jbench-slice-4c.md`
(review records are in those two files). Everything is tested against the mock
Jira only; register rows V14 and V32–V37 are still `assumed`.

## What was built

- Per-execution outcome reports (`src/jbench/outcome.py`): capture reports
  not created / created / uncertain; reconcile reports its structured result;
  carried in a `ContextVar` (`REPORT`), never in `JbenchError.extra`, JSON or
  the action log.
- Console executions: each run has a unique `Execution` id and settles once;
  busy refusals change nothing.
- Board: a submitted draft leaves the card; a definitely not-created submission
  returns to the card only if it is empty (no text, fields, issue type, open
  editor, field form or fields request in flight), otherwise it is printed in
  the console scrollback; a created outcome drops the snapshot; an uncertain
  outcome keeps it per operation for the session (`_kept`), read-only.
- Reconcile (`r` and typed `reconcile OP`) applies the design's table to the
  kept snapshot: found / already created drop silently; unresolved, create
  again not sent, and any other error keep; create again created notes "not
  carried over automatically to KEY" then drops; create again uncertain notes
  once at A and drops; create again rejected and already failed note then
  drop. Results arriving before the `?` card settles are buffered (`_early`);
  `x` before the outcome is remembered (`_dismissed`) and the kept snapshot is
  printed when the outcome arrives; preview before the outcome shows the log
  body and re-checks the snapshot after the log read.
- Console notes and the `?` preview: plain `Text` only, scrollback only (also
  with command echo off), never in history, the action log, the cache or any
  file; control and bidi characters escaped through `links.visible()`, `\n`
  kept. Preview on a `?` card shows "What you entered (this session)" with a
  kept snapshot, else "From the action log" (summary and field ids only, never
  values). Pending cards in other states (sent, acknowledged) also open the
  preview. `x` on a `?` card prints the snapshot before hiding it.
- Docs: README (status, capture behaviour, alias tip, roadmap), AGENTS.md,
  CLAUDE.md, the OpenSpec change, base design dated notes and AC11 **dropped**,
  the 4b design/carry-over and support matrix; `tests/test_hygiene.py` now also
  rejects absolute home-directory paths (`/Users/<name>/`, `/home/<name>/`,
  `C:\Users\<name>\`; placeholders `<name>`, `example`, `you`, `user` allowed).

## Decisions and rulings

- **D1 — `jb` shorthand dropped** (maintainer, 2026-12-23): withdrawn from
  OpenSpec (no `REMOVED` delta; `openspec/specs/` is empty), dated notes in
  CLAUDE.md, the proposal, the base design and the support matrix, AC11 marked
  **dropped**, README gets a self-setup alias tip. Users manage conflicts
  themselves; nothing in jbench reads or writes shell files.
- **D2 — a submitted draft leaves the card** once the console accepts the line;
  not created → back to an empty card else a console note; uncertain → a
  read-only snapshot on the `?` card for the session. Visible changes accepted
  by the maintainer: `n` opens an empty editor after a submit; unknown input
  is on the `?` preview, not the editor; a definite failure with a newer draft
  goes to the console.
- **D3 — console notes may show field values** (returned submission with a
  newer draft, recovery notes, `x` on a `?` card): scrollback only, also with
  echo off, plain text with control/bidi characters escaped, always naming the
  submission.
- **D4 — release is a GitHub tag and release**; PyPI and Homebrew deferred.
- Design review: independent adversarial review (OpenAI), four rounds on
  2026-12-23; revision 4 approved with changes applied.
- Plan review: independent adversarial review (Sol, OpenAI), three rounds on
  2026-12-23; revision 3 approved with changes applied. A second review of
  revision 1 by the maintainer (five findings): 1–4 already resolved (two
  tests made stricter); finding 5 fixed by extending the hygiene test to home
  paths.
- **Task 1 ruling:** the design's table keeps the snapshot on cancel-before-send
  and on any action-log error; the plan's child-only mapping missed both edges.
  Cost if wrong: a snapshot kept slightly longer (safe direction). A cancel
  while journaling `sent` records no attempt at all (even if the
  `rejected/not_sent` line cannot be written); public errors, JSON and the
  action log are unchanged. Non-blocking observations: kind precedes failure;
  transitions have no board snapshot; log-write failure becomes uncertain
  (conservative).
- **Task 2 ruling:** RED evidence for the already-implemented tests was taken
  by per-test mutation (break the guarded behaviour, show failure, restore).
  `_write_done` marks `settled` for every verb; `add --help` settles once.
- **Task 3 ruling:** keep "missing create report + a `WriteResult` + no error
  = created" — a returned result proves an issue exists and restoring would
  invite a duplicate; pinned with a test and a comment. A restore in the same
  tick as the close waits a tick before reopening (`_reopen`) to avoid
  duplicate widget ids. "Field form open" counts as an open editor on that
  card.
- **Task 4:** the persistence test was rewritten after review to scan the real
  action-log and history files (the first version scanned an empty directory);
  a buffered drop in `_early` is final while a buffered keep is replaceable; a
  note header with two operations reads `op opA, opB`.
- **Task 5:** a card in the sent state also previews with the log body —
  consistent with "before the outcome".
- **Task 6:** README, AGENTS.md, CLAUDE.md, OpenSpec, design docs and support
  matrix updated; every remaining `jb` hit is a dated dropped note, the README
  tip, a historical record or an unrelated identifier (theme variables, the
  console-history filter).

## Deferred, to triage in the final review

- Editor-removal handles accumulate on normal close (`board.py`; only
  `_reopen` clears them).
- `visible()` leaves U+2028/U+2029 unescaped while `sanitize` maps them to
  space (`links.py`).
- The `again_uncertain` note title would read "replacement None" if `new_op`
  were missing (`board.py`).
- `_dismissed` and `_early` are never trimmed (session-only, operation ids).
- Preview opens for any pending card (sent/acked too), while the design names
  the `?` card (`board.py`).
- A stale pending card across the preview's off-loop action-log read
  (`app.py`).

## Final whole-branch review (2026-12-23)

Verdict: **with fixes**. Three findings, all fixed on the branch:

1. *Important — quoted commands bypassed board settlement.* Completion routing
   re-split the raw line, so `"reconcile" OP` ran but was not delivered as a
   reconcile. Routing now uses the command the console parsed (`command_kind`,
   the same `split_line` + `parse_line` that decide what runs; malformed input
   yields no kind instead of crashing). Regression: quoted and plain
   `reconcile` settle identically with `echo_commands` off; quoted `add` leaves
   the board alone; an unbalanced line does not crash routing.
2. *Minor — recreate notes omitted the replacement operation.* Notes for
   create-again now name both operations (`op A, B`); `again_rejected` takes
   `new_op` from the replacement's last attempt. Public output, JSON, exit codes
   and the action log are unchanged.
3. *Minor — the privacy test checked formatted notes only.* It now enters a
   distinctive text-field value and asserts its raw bytes appear in no file
   under the data, cache or config directories (non-vacuous checks kept).

## What the FUT must cover (Part D of the acceptance test)

The FUT is kept outside the repository (maintainer's decision, 2026-12-23) and
runs on the final release candidate; only recorded results enter the
repository (design Part 2). Part D covers the 4c draft behaviour:

- submitting a capture empties the card (`n` afterwards opens an empty editor);
- a definite failure comes back on an empty card, or is printed in the console
  scrollback when the card has a newer draft;
- an unknown outcome shows the `?` card and `enter` previews "What you entered
  (this session)";
- `x` on a `?` card prints what you entered to the scrollback;
- `r` / `reconcile` when found, and create again with the "not carried over"
  note.

Each step must name the verification-register claim it exercises, and the
whole FUT (Parts A–D) runs on the final candidate before the version bump.
