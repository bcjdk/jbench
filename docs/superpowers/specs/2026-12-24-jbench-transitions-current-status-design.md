# jbench — transitions to the current status, and picker labels (design note)

Date: 2026-12-24 · Status: **draft for review** · Classification: **critical** (decides which
transition is sent to Jira). Found by the maintainer's functional test of the 0.2.0 release
candidate (steps 4A-02, 4A-04, 4A-05, 4A-06, 4A-09). Slice 4a behaviour; fixed before 0.2.0.

## Problem

1. **Transitions to the status the issue is already in are offered and sent.** Team-managed Jira
   projects let every status transition to every status, including itself. On an issue in Done,
   `jbench done KEY` finds exactly one Done-category transition (`Done → Done`) and sends it:
   exit 0, a real write that Jira records in the history and that can fire automations or reset
   the resolution date. The picker likewise offers `To Do → To Do` on an issue in To Do. The spec
   ("exactly one SHALL execute") allows this; a user does not expect it.
2. **Picker lines read like "from → to".** A line is `<transition name> → <destination status>`.
   Team-managed transitions are named after their destination, so lines read `To Do → To Do`,
   `In Progress → In Progress` — which looks like a from/to pair and is ambiguous.

## Decisions (maintainer, 2026-12-24)

D1. **Transitions whose destination is the issue's current status are not offered or used** —
in the picker, in `status KEY TARGET` matching (by status or by transition name), in `done`, on
the board (`s`, menu "Change status…") and in the re-offer after "changed in Jira". jbench sends
nothing for them. (Rationale: jbench moves work between statuses; a self-transition changes no
status and has side effects. Such transitions stay available in Jira: `jbench open KEY`.)

D2. **When a transition's name equals its destination**, the line shows the destination only:
`2. In Progress`. When it differs: `Start progress → In Progress` (unchanged). The same rule
applies to the "available: …" lists in error messages. `(needs: …)` is kept.

## Behaviour

- "Current status" = the issue status read in the same round as the transition list (the
  existing `get_issue` before `transitions`). A transition is hidden when
  `normalise_target(t.to_status) == normalise_target(issue.status)` (NFC, trimmed, casefold — the
  matcher jbench already uses). Status ids are not in the models; name equality is the
  assumption (status names are unique within one workflow). Recorded in the verification register
  as an assumption.
- Filtering happens once, right after the list is read, before `match`, the `force` re-offer, the
  non-interactive ambiguity error and `available_text`, so every path sees the same list.
- After filtering:
  - nothing left → the existing `no_such_transition` error, exit **6**; the message says the
    issue is already in that status, e.g. `DEMO-1 is already in Done; no other transition is
    available` (or, when others exist but none fits, the existing message with the filtered
    "available" list). For `done` on an issue already in a Done-category status:
    `DEMO-1 is already Done (Done); nothing was changed`, exit 6.
  - `status KEY TARGET` where TARGET is the current status → exit 6 `DEMO-1 is already in
    <status>; nothing was changed`.
- Exit codes, error `code`s (`no_such_transition`, `ambiguous_transition`), JSON shapes and the
  action-log format are unchanged. Nothing is logged or sent when the result is "already there".
- Reconcile of an unknown transition is unaffected (it compares the issue's status with the
  operation's target; it does not use the offered list).

## Spec delta (OpenSpec `workflow-transitions`)

- "Only Jira-available transitions": add — transitions whose destination is the issue's current
  status SHALL NOT be offered, matched or sent; a scenario for the picker and one for `status KEY
  <current status>` (exit 6, nothing sent).
- "Done shortcut": add a scenario — `done` on an issue already in a Done-category status exits 6
  and sends nothing, even when Jira offers a Done → Done transition.
- Picker label rule (D2) as a scenario under "Target resolution" or "Only Jira-available
  transitions".

## Tests (test first)

Service (`FakeJira` workflow with self-transitions, team-managed style): picker options exclude the
current status; labels are destination-only when name == destination and `name → destination`
otherwise; `(needs: …)` kept; `done` on Done → exit 6, no `sent` line, no request; `status KEY
<current>` → exit 6, nothing sent; matching by transition name that targets the current status →
exit 6; casefold/NFC equality; the "changed in Jira" re-offer uses the filtered list against the
**new** status; non-interactive ambiguity lists only filtered transitions; `available_text` uses
the label rule. Board: `s` picker without the current status. Existing tests that assume
self-transitions are offered: update with a reason each.

## Verification

Full suite, ruff, `openspec validate jbench-mvp`; Sol reviews this note, then the change. The
maintainer re-runs FUT 4A-02, 4A-04, 4A-05, 4A-06 and 4A-09 on the new build.

## Not in scope

Status ids in the models; offering self-transitions by explicit name; any other workflow change.
