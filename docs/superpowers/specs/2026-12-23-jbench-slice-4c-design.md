# jbench slice 4c — board-draft fix, acceptance test, 0.2.0

Status: approved by the maintainer 2026-12-23 (revision 4; adversarial review: approve with changes, applied). Builds on the approved design
`2026-12-13-jbench-design.md` and the slice 4b design and carry-over.

Revision 2 followed the adversarial review of revision 1 (verdict: rework); revision 3 followed the review of revision 2 (verdict: rework); revision 4 completes revision 3 after its review (approach kept, specification completed). The maintainer
decided on 2026-12-23 to **drop the `jb` shorthand** (see "Dropped"); the board-draft fix was
redesigned twice: revision 1 misread how drafts work today, and revision 2's draft ownership could not be attributed reliably.

## Intent

Slice 4c is the last part of slice 4 and closes the MVP tracker. After it the maintainer
expects to pause work on jbench for a while, so 4c must leave the project released, checked
by a person against a live Jira Cloud site, and resumable from the repository alone.

Three parts, in this order:

1. Fix the open known issue from 4b: board draft fields when a card has a pending create.
2. A hands-on acceptance test the maintainer runs against their own site (slices 3, 4a, 4b
   and the 4c fix); results recorded before the release.
3. Version 0.2.0: version bump, git tag `v0.2.0`, a GitHub release.

## Goals

- Input entered on the board is never lost silently: a submission that was certainly not sent
  comes back to its card (or is shown in the console if the card has a newer draft); one whose
  outcome is unknown stays viewable on its `?` card for the session and is shown again
  whenever a recovery step leaves something out (OpenSpec task-capture input preservation;
  base design §2.1).
- No create can clear, change or send a draft other than the one it was submitted from.
- Every claim in the release notes is backed by a test run or a recorded live check; what was
  not checked live is said plainly.
- A fresh session can resume from `AGENTS.md`, the 4c carry-over and the tracker.

## Non-goals

- The `jb` shorthand (dropped, below).
- PyPI and Homebrew distribution (base design §8.2): deferred; 0.2.0 is installed from GitHub
  as the README describes. The release notes say so.
- Multi-line board fields, templates and the other items deferred in the 4b carry-over.

## Anti-goals

- Field values from one create appearing on, or being sent with, another create.
- A draft the user typed being changed by an older create's outcome.
- A release note claiming a live verification that did not happen.

## Dropped: the `jb` shorthand (maintainer's decision, 2026-12-23)

Revision 1 designed `jbench shell install|uninstall` editing shell startup files. The review
found that doing this safely needs much more than §8.3 allowed for (concurrent edits, login-
only startup files, the effective startup path, byte/encoding/permission preservation, probe
containment and secrecy, test isolation). A launcher file on PATH was offered as a simpler
alternative. The maintainer chose to drop the feature: users who want `jb` add
`alias jb=jbench` (or their shell's equivalent) themselves.

What changes in the repository (complete list, from the review of revision 2):

- **Withdrawn, not marked:** the OpenSpec change `jbench-mvp` has no main specs yet
  (`openspec/specs/` is empty), so the `jb` requirement is an unimplemented addition. It is
  removed from the change's `ADDED Requirements` (onboarding-identity "Safe optional jb
  shorthand" and its scenarios), and the `jb` wording leaves the purposes and clauses of
  onboarding-identity (purpose, optional-init clause) and command-line-contract (purpose,
  parity clause, standalone-only list). No `REMOVED` delta (there is no main requirement to
  remove). `openspec validate jbench-mvp` keeps passing.
- **Amended with a dated note** ("`jb` dropped 2026-12-23, see the 4c design"): `CLAUDE.md`
  (the `jb` sentences in the product description and console parity — the maintainer's
  requirements file, changed by their decision), the OpenSpec `proposal.md` (scope, capability
  list, data on the user's machine), base design §4 command list, §8.1 step 6, §8.3, slice 4
  description, test strategy (`jb` detection, shell matrix) and AC11 (marked **dropped**, not
  passed), `docs/support-matrix.md` (shell rows), tracker 5.5/5.6.
- **Left as they are:** historical review and plan records, and unrelated `jb` strings (theme
  variables, the defensive console-history filter).
- **README:** a short tip under installation: add `alias jb=jbench` (zsh/bash),
  `alias jb jbench` (fish) or `Set-Alias jb jbench` (PowerShell) to your own shell setup; you
  manage any conflict with an existing `jb` yourself. Nothing in jbench reads or writes shell
  files.

## Part 1 — board drafts and pending creates (4b known issue)

### How drafts work today (checked against the code)

- A capture draft is kept per card key (`lane:KEY` / `card:KEY`): text in `Board.drafts`
  (while the editor is open, the live text is the editor's value; `drafts` is updated when it
  closes), fields in `draft_fields`, the resolved `FieldList` in `draft_meta`.
- Submit sends the composed line and records it in `_inflight`, **keyed by the line text**,
  with the fields and meta popped from the draft; `close_editor()` then stores the text back.
  So after a submit the text stays and the fields leave.
- A created outcome deletes the text if equal to the submitted text. Any failure, including
  unknown, puts the fields back if the generation is unchanged and the key has neither fields
  nor meta; definite failures also re-store the text (`setdefault`).
- `r` pops the card's **current** fields into the reconcile line and clears them when it
  settles — even if they belong to a newer draft (the known issue).
- The duplicate guard ("Create another anyway?" answered no) raises exit 10 naming an
  **older** operation from the action log; nothing was sent, but the board cannot tell.
- `ctrl+u` clears the text only.

### Approaches considered

1. **A submitted draft leaves the card (picked, revision 3).** At submit, text and fields
   leave the card together with the command; the card is free for a new draft. Later events
   never change a card's draft, except putting back a submission that was certainly not sent
   when the card is empty. A submission whose outcome is unknown keeps its content with its
   operation for the session, shown read-only on the `?` card and in recovery notes. No
   ownership or revision tracking of drafts at all.
2. Drafts stay until their create is confirmed, protected by a revision counter (revision 2).
   Rejected after review: clearing a draft on a later, asynchronous event needs exact
   attribution through cancellations, identical command lines, recreation chains, typed
   reconciles, startup recovery and the live editor; each was a reproduced hole.
3. "Fields follow the text" (revision 1). Rejected: based on a misreading, and discards input.

### Visible changes (accepted by the maintainer, 2026-12-23)

- `n`/`N` on a card while its create is in flight, or after an unknown outcome, opens an
  empty editor (today it shows the submitted text).
- After an unknown outcome the submitted input is shown on the `?` card (preview), not put
  back into the editor.
- A definite failure while the card already has a newer draft shows the failed submission in
  the console instead of reopening it in the editor (an exception to the 4b design's "reopens
  with all entered values", which still holds when the card is empty).

### Behaviour after the fix

**Executions.** Each board submit is one execution with a unique id. Detachment happens only
after the console has accepted the line and the execution is tracked; a busy refusal (Enter
or `tab`) changes nothing — text, fields, `FieldList` and focus stay. Each execution settles
exactly once (a duplicate or late notification does nothing); a cancel before the worker
starts settles the right execution. Command text is only for the echo.

**Outcome per execution** (internal, structured, reported for every completion including
exceptions and cancellation; not part of any JSON or exit-code contract). Capture reports one
of:

- **not created** — no create could have happened: nothing was sent (validation, the
  duplicate guard answered no, cancelled before sending), or every request sent was
  definitively rejected or certainly not applied (including a cancel between a rejected
  attempt and its retry);
- **created** — operation X was acknowledged or confirmed (exit 0, or 12 acknowledged but
  details unavailable);
- **uncertain** — operation X (the attempt actually in doubt) may or may not exist.

Exit status alone is never used to decide this, and the board never infers it from the
pending list.

**Submit.** The command is composed from the draft (text, fields, `FieldList`); once the line
is accepted, the card's draft is emptied and the editor closed without storing its text back.
The execution keeps a complete snapshot: destination (project or parent, issue type), summary,
field names, ids and values.

**Settling a board execution:**

- created → the snapshot is dropped;
- not created → the snapshot goes back to the card **only if the card is empty**: no stored
  draft text, no fields, no `FieldList` (a chosen issue type counts as content), no `fields`
  request or field form open for that card, and **no editor open on it, even a blank one**.
  Then the editor reopens as today (only where the user already is, as today: never pulling
  focus from the console, the filter or a hidden board).
  Otherwise the card is left as it is and the console prints the returned submission (see
  "Console notes");
- uncertain → the snapshot is kept with operation X for this session; the card is untouched.

**Seeing what you entered (uncertain).** Preview on a `?` card (the key that previews an
issue) shows, read-only, "What you entered (this session)": destination, summary, each field
with its value. Without a kept snapshot (after a restart) it shows the summary and the field
ids from the action log. `x` on a `?` card with a kept snapshot prints the snapshot to the
console before hiding the card, so it stays reachable in scrollback. A kept snapshot is never
put back into a draft.

**Reconcile of operation A** (board `r` and typed `reconcile A`, one handler), using a
structured result from the reconcile service (not message text or exit status):

| Result | Kept snapshot of A |
|---|---|
| found (marker match, or the user picked a candidate) | dropped |
| unresolved ("Decide later", nothing found yet) | kept |
| create again cancelled before sending (A stays unknown) | kept |
| create again acknowledged or confirmed (new issue B) | note "not carried over to B" with the fields, then dropped |
| create again uncertain (new operation B) | note at A naming A and B, then dropped; B keeps nothing |
| create again rejected (A abandoned) | note "the replacement was rejected; nothing was created by that attempt — what you entered", then dropped (A itself may still exist) |
| already confirmed or acknowledged | dropped |
| already abandoned or rejected (e.g. by another process) | note "what you entered", then dropped |
| any other error (authentication, destination or metadata failure, unsupported required fields, a read or action-log error) | kept — nothing is assumed without a positive result |

"Not carried over" notes say "not carried over automatically" (Jira defaults or
required-field prompts may still have set some values).

**Ordering.** Capture shows the `?` card before the execution reports its outcome. A `?` card
dismissed (or previewed) in that window must still lead to the snapshot being reachable: the
dismissal is remembered and the snapshot is printed when the outcome arrives (or the snapshot
is attached before the card can be dismissed). A late completion never brings recovery content
back after the operation was already settled by a reconcile.

**Unchanged:** `x` never touches drafts; `ctrl+u` clears the text only; Escape/reopen of an
unsubmitted draft; everything kept is session-only (after a restart "create it again" names
the field ids from the action log, as in 4b).

### Console notes

- Every note identifies the submission: destination (project, or parent key), the operation
  id(s) when there are any (A and B for a recreate), and the summary; never inferred from
  the current selection, and never assuming a replacement key exists.
- Shown only in the console's scrollback; never in command history, the action log or any
  file. Shown also with `echo_commands = false` (they answer an action the user took).
- Rendered as plain `Text`, never markup; control and bidi characters are made visible
  (escaped), and the note says "control characters shown escaped" when it did so.

### Cases this must get right (regression tests, lane and child cards)

- Unknown → reconcile found → the next capture on that card starts empty (4b F1).
- A new draft with fields made before `r`: every reconcile result above leaves it intact.
- Two pending creates on one card; settling either touches no draft.
- `n` after submit and after an unknown outcome opens empty; closing changes nothing.
- Unknown submission inspectable without another write: preview, with echo off, and after
  `x` (scrollback).
- Busy Enter and busy `tab`: input and focus unchanged; cancel before the worker starts.
- Cancel, resubmit an identical line, then the older completion: each settles its own
  execution, once.
- Direct rejection after sending (e.g. permission): not created → restored to an empty card.
- Cancel between a rejected attempt and its retry: not created.
- Duplicate guard answered no (with the older operation dismissed, recovered at startup, or
  recorded by another process): not created; no snapshot for the older operation.
- Restoration blocked by a newer draft that is text-only, fields-only, type-only
  (`FieldList`), an open editor, or an open field form → console note instead.
- Recreate: cancelled before send, acknowledged, uncertain (note once at A), rejected.
- Another process recreates or abandons A before this workspace reconciles it → note before
  dropping.
- Typed `reconcile A` behaves like `r`, including after `x`.
- Notes identify the right submission when two summaries are equal.
- Acknowledged-but-unreadable: created.
- Field values with markup-looking text, control and bidi characters; echo off; the same
  escaping in the `?` preview.
- `x` or preview between the `?` card appearing and the execution's outcome (a barrier in the
  test, no sleeps): the snapshot stays reachable; a reconcile settled before the late outcome
  is not undone.
- Any other reconcile error keeps the snapshot.

Tests that encode the old pop/restore behaviour are updated to the new rules; each change is
named in the task report.

### Docs

README, AGENTS.md and the 4b carry-over drop the known issue; the 4b design gets a note that
4c replaced the draft handling; the OpenSpec capture requirement's input-preservation text is
amended (input stays available: on the card until submitted; then back on the card if not
created and the card is empty, otherwise in the console's scrollback; viewable on the `?` card
if uncertain, and in scrollback after `x`) with scenarios for each.

## Part 2 — hands-on acceptance test

- A functional user test (FUT) script, "do this / expect / pass-fail", **kept outside the
  repository** (maintainer's decision, 2026-12-23): one file handed to the maintainer when 4c
  is done, Parts A–D together (Part A slice 3 subset, Part B slice 4a, Part C slice 4b, Part D
  the 4c draft fix plus a short re-run list). The whole FUT runs on the final release
  candidate. Only the recorded results enter the repository.
- **Traceability:** each step names the exact verification-register claim it exercises; a row
  moves from `assumed` to `verified-live` only when a step exercising **that** condition
  passed (e.g. a one-line Description does not verify V37's several-paragraph claim; V33
  cannot be provoked by hand and stays `assumed`). Partial checks are recorded as partial.
- **What is recorded** (in the register and support matrix): date, the commit or version
  tested, OS and terminal, and per checked claim the condition actually exercised and what was
  observed (e.g. "a Description with two paragraphs and a line break read back intact"),
  pass / fail / partial / not run, with synthetic names only — understandable without the
  FUT file, which stays outside the repository.
- **Reporting:** the doc ends with a reporting form (step id, pass/fail/n-a, a short note in
  the maintainer's words) to send back. It asks for no credentials, startup files, raw Jira
  transcripts or identifiable screenshots; anything identifying is replaced before it enters
  the repository.
- **Final candidate:** the FUT runs after 4c's last code change; if a fix follows a failure,
  the affected steps are re-run on the new candidate before the version bump. A functional
  change made while merging needs the affected checks again; green CI alone does not extend
  an earlier live result to changed behaviour.
- The assistant makes no live Jira calls; the maintainer runs everything.

## Part 3 — 0.2.0

- Version `0.2.0` in `pyproject.toml`, `src/jbench/__init__.py` and `uv.lock`, in the 4c PR,
  after the acceptance results are recorded.
- After the PR merges and the merged commit's CI is green (Linux, Windows, and the macOS job
  that runs on `main`): an annotated tag `v0.2.0` on that commit (tagger: the repository's
  noreply identity), pushed alone (`git push origin v0.2.0`), and a GitHub release from it.
  The assistant asks the maintainer immediately before pushing the tag.
- Release notes: what jbench does (slices 0–4), what was verified live and when, what is still
  `assumed`, known limitations, install from GitHub; PyPI/Homebrew and `jb` explicitly not
  part of it.
- Pause handover: `AGENTS.md` "Where things stand" says the MVP tracker is complete and 0.2.0
  released, lists what is unverified and the deferred items as the starting point for future
  work. Whether to archive the OpenSpec change `jbench-mvp` is asked at that point.

## Decisions in this revision (for approval)

- **D1 — `jb` shorthand dropped** (maintainer, 2026-12-23).
- **D2 — A submitted draft leaves the card** once the console accepts it; not created →
  back to an empty card (else a console note); uncertain → a read-only snapshot on the `?`
  card for the session, with the reconcile table deciding when it is shown and dropped. The
  three visible changes were accepted by the maintainer.
- **D3 — Console notes may show field values** (recovery notes, a returned submission when the
  card has a newer draft, `x` on a `?` card), in scrollback only, also with command echo off,
  plain text with control characters escaped, always naming the submission.
- **D4 — Release is a GitHub tag and release; PyPI/Homebrew deferred.**

## Left to the plan / builder

How the console carries the execution id to the board; the internal structured outcome that
capture reports (not created / created X / uncertain X) and the structured reconcile result
(the table in Part 1); routing preview for a `?` card (`Board.action_preview` handles issues
only today) and where it is rendered; exact note wording; test
placement.

## Verification

- Full suite, ruff, `openspec validate jbench-mvp` on every task; CI on the PR (Linux,
  Windows); macOS by the local run and after merge (CI change in PR #9).
- Independent review of this revision, of the plan, of each task and of the whole branch.
- The maintainer's acceptance test, with the final-candidate re-run, before the version bump.

## Review record

Independent adversarial review by a different model family (OpenAI), four rounds on
2026-12-23; a builder check on revision 1.

- Revision 1 — rework. Shell startup-file safety (concurrent edits, login-only files,
  effective paths, byte/permission preservation, probe containment and secrecy, test
  isolation); the board-draft fix misread the code (text stays in the draft after submit),
  discarded input, and mishandled the duplicate guard. → The maintainer dropped `jb`.
- Revision 2 — rework. Draft ownership by revision could not be attributed reliably
  (dismissed/recovered operations, identical command lines, recreation chains, typed
  reconcile, live editor); incomplete `jb` withdrawal list; console-note privacy; FUT results
  must be self-contained.
- Revision 3 — rework, architecture kept. Input after an unknown outcome must be viewable;
  outcome classes (not created / created / uncertain); full recreate table; empty-card
  predicate; busy ordering; note identity. The maintainer accepted the three visible changes.
- Revision 4 — approve with changes: an open editor blocks restoration; scoped wording for a
  rejected replacement; other reconcile errors keep the snapshot; preview routing and escaping;
  the dismiss-before-outcome window. All applied above; the window, routing and error cases are
  plan requirements with tests.
