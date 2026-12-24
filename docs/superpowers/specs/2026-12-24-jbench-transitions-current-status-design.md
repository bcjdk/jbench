# jbench — transitions to the current status, and picker labels (design note)

Date: 2026-12-24 · Status: **approved, revision 3** (maintainer, 2026-12-24; rev 1 rework; rev 2 approve with changes;
this revision applies those changes) ·
Classification: **critical** (decides which transition is sent to Jira). Found by the
maintainer's functional test of the 0.2.0 release candidate (steps 4A-02, 4A-04, 4A-05, 4A-06,
4A-09). Slice 4a behaviour; fixed before 0.2.0.

## Problem

1. **Transitions to the status the issue is already in are offered and sent.** Team-managed Jira
   projects let every status transition to every status, including itself. On an issue in Done,
   `jbench done KEY` finds exactly one Done-category transition (`Done → Done`) and sends it:
   exit 0, a real write that Jira records in the history and that can fire automations or reset
   the resolution date. The picker likewise offers `To Do → To Do` on an issue in To Do. The spec
   ("exactly one SHALL execute") allows this; a user does not expect it.
2. **Picker lines read like "from → to".** A line is `<transition name> → <destination status>`.
   Team-managed transitions are named after their destination, so lines read `To Do → To Do` —
   which looks like a from/to pair.

## Decisions (maintainer, 2026-12-24)

D1. **Transitions whose destination is the issue's current status are not offered or used** —
picker, `status KEY TARGET` matching (by status or by transition name), `done`, the board (`s`,
menu "Change status…", which run `status KEY`), the re-offer after "changed in Jira", and the
"available: …" lists in errors. Consequence, documented publicly: deliberate self-transitions
(e.g. a company-managed "Log work" loop, with or without a screen) are not reachable from jbench;
use Jira (`jbench open KEY`).

D2. **When a transition's name equals its destination**, its line shows the destination only
(`2. In Progress`); otherwise `Start progress → In Progress` as today. `(needs: …)` is kept. The
same rule applies to "available: …" lists.

D3. **`done` on an issue whose own status category is Done** sends nothing and exits 6 —
whatever Done-category transitions Jira offers (Done → Done, Done → Closed). Maintainer's choice
over an idempotent exit 0.

## Identity: status ids

"Same status" is decided by **status id**: `Issue.status_id` (REST `fields.status.id`) and
`TransitionMeta.to_status_id` (REST `transitions[].to.id`). Both come in responses jbench already
requests (no extra calls); the adapter currently discards them (`jira/rest.py` issue and
transition parsing). Both are optional model fields (default `None`). No public output changes:
every `--json`/CSV/human output is an explicit projection (`cli/render.py`), not a model dump.
The board cache (`cache.py`) serializes the model, so cached issues keep `status_id`; cache
entries written before this change load with `None`. Cached ids are never used to decide a
send: the service reads the issue and its transitions fresh each round. The fake adapter keeps
ids coherent through construction, `move()`, successful transitions and post-functions.

**One comparison rule, used everywhere "same status" is decided** — issue vs transition
destination (filtering) *and* issue read vs issue re-read (freshness): if both ids are present,
compare ids; otherwise compare names with `normalise_target`, and mark the result
**uncertain**. An uncertain comparison never permits an unattended send: interactive → the
picker; non-interactive → exit 3, `ambiguous_transition`, with its own message (not the
"several possible transitions" text): `jbench could not verify DEMO-1's status identity; choose
the transition interactively or in Jira (jbench open DEMO-1)`.

Verification register: a new row (V38, `assumed`) — `fields.status.id` and `transitions[].to.id`
are present on a live site. Observable live: a successful unattended `jbench status KEY
"<other status>" --no-input` (exit 0) is only possible when both ids were present (otherwise
exit 3 with the message above). The FUT re-run adds that step; V38 stays `assumed` until it
passes.

## Freshness

The issue and its transition list come from two requests and are not one snapshot. Rules:

- Filtering uses the status id of the issue read in the same round.
- **Before every send — prompted or unattended — jbench re-reads the issue** (today only the
  prompted path does, `services/transition.py` T7b); this generalizes T7b, it is not a second
  read. If the comparison rule says the status differs (or is uncertain and the path is
  unattended), the round ends and the existing "changed in Jira" handling runs (note, new
  round; re-offer if interactive; the existing conflict error, exit 7, if not). A store token is
  taken before the re-read, as T7b does today; confirmation keeps its own
  acknowledgement-before-read ordering.
- **Exit 6 vs 7:** a restarted interactive round that finds the target already reached → exit 6
  ("already there"). Non-interactive, or the final round exhausted → exit 7 (conflict),
  unchanged.
- **Request counts:** an unattended success goes from two issue reads to three (initial,
  pre-send, confirmation). An unknown-outcome POST gets the pre-send read but still no
  confirmation read; it stays exit 10 with one POST and `sent → unknown` — the pre-send read is
  never evidence about the POST. Hooks keyed on the POST (`after_post`, CLI confirmation hooks)
  are not triggered by the extra read.
- **Pre-send read failures** (before the POST): network error → exit 11, cancellation → 130; no
  new operation and no mark; never exit 10.
- Residual risk, stated plainly: a change between that last re-read and the POST, or an A → B →
  A change between the reads, can still make the sent transition a self-transition. Jira's
  transition API has no compare-and-set; this window exists for every transition jbench sends.

## Order of checks in each round

1. Read issue (status id S, category C); read transitions (raw list R); settle earlier
   unresolved operations for this issue as today (`_settle` may append `observed`).
2. **Already there** (before matching and before any re-offer):
   - `done` and C is `done` → exit 6, `no_such_transition`: `DEMO-1 is already Done (<status>);
     nothing was changed`.
   - TARGET given and it names the current status (`normalise_target(TARGET) ==
     normalise_target(status)`) → exit 6, same code: `DEMO-1 is already in <status>; nothing was
     changed`. This runs before the transition-name fallback, so a transition *named* like the
     current status but leading elsewhere is not executed by accident.
   - In a restarted interactive round (after "changed in Jira"), the same checks apply to the
     new status: if another actor already reached the target, exit 6 with that message.
3. **Unknown-category veto on the raw list:** for `done`, if any transition in R has an unknown
   category, `done` never runs unattended (unchanged rule; computed on R, not on the filtered
   list).
4. Filter: E = R without transitions that lead to the current status (comparison rule above;
   an uncertain comparison also blocks an unattended send).
5. Match / picker / ambiguity error on E, as today. R empty → today's "no transitions are
   available to you…" message; R non-empty but E empty → `DEMO-1 is already in <status>; no
   other transition is available`; exit 6 both.
6. Re-read before send (Freshness), then send.

`_changed()` (the terminal/non-interactive conflict path, which fetches transitions itself)
applies the same filter against the status it just observed.

Logging: an "already there" or filtered-empty result creates **no new operation and no `sent`
line**; settlement of earlier operations (step 1) is unchanged. Exit codes and the error
envelope are unchanged in schema (§4.7: exit 6, category `no_such_transition`; exit 3
`ambiguous_transition`); observable behaviour changes as described (a former exit-0
self-transition is now an exit-6 error on stderr with empty stdout; picker and "available"
lists are shorter).

## Spec delta (OpenSpec `workflow-transitions`)

- "Only Jira-available transitions": transitions whose destination is the issue's current
  status (by status id) SHALL NOT be offered, matched or sent; scenarios for the picker and for
  `status KEY <current status>` (exit 6, nothing sent).
- "Done shortcut": `done` on an issue already in a Done-category status SHALL exit 6 and send
  nothing; the unknown-category veto is evaluated on Jira's full list.
- "Target resolution": a TARGET naming the current status SHALL exit 6 before the
  transition-name fallback; picker lines show the destination only when the transition's name
  equals it.
- "Conflicts with changed issues": jbench SHALL re-read the issue before every send.

## Tests (test first)

Service (`FakeJira` team-managed style with self-transitions and status ids):
- picker excludes the current status (by id); labels destination-only vs `name → destination`;
  `(needs: …)` kept;
- `done` on Done (with Done → Done, and with Done → Closed in the Done category) → exit 6, no
  request, no new op / `sent` line;
- `status KEY <current>` → exit 6; TARGET equals current status while a transition *named* that
  leads elsewhere → exit 6, nothing sent;
- unknown-category self-transition plus one Done transition → `done` does not run unattended
  (regression for the veto);
- already Done with unknown-category transitions → exit 6 (already-Done precedence);
- renamed status between reads (issue says "In Progress" id 3, transition to "Doing" id 3) →
  filtered by id; missing ids → name fallback and no unattended send (exit 3, the identity
  message, not the "several possible transitions" text);
- freshness by the comparison rule: status id changed with the name unchanged → changed;
  prompted path with both issue reads missing ids and the status name changed → changed
  (regression for `None == None`);
- status moved between the transitions read and the pre-send re-read → nothing sent in the
  stale round; interactive with the other actor having reached the target → new round → exit 6;
  non-interactive → exit 7;
- forced re-offer where the original TARGET is now current → exit 6;
- pre-send re-read: network failure → exit 11, cancellation → 130, no new op/mark; unattended
  success makes three issue reads; `lost_after` still exit 10, one POST, `sent → unknown`, no
  confirmation read; POST-keyed hooks unaffected;
- cache: `status_id` round-trips; a cache entry without it loads with `None` (the exact
  round-trip test adjusted with a reason);
- R empty vs E empty messages; `_changed()` lists only eligible transitions;
- an earlier unknown operation whose target has been reached is still settled (`observed`)
  before an "already there" exit;
- CLI `--json`: exit 6, the JSON error object with category `no_such_transition`, empty stdout,
  no new operation; `show --json` and `list --json` keys unchanged.
Board: `s` picker without the current status. Existing tests that assume self-transitions are
offered: update each with a reason.

## Verification

Full suite, ruff, `openspec validate jbench-mvp`; Sol reviews this note, then the change. The
maintainer re-runs FUT 4A-02 (picker labels, no current status), 4A-04 (available list), 4A-05
(`done` on Done → exit 6), 4A-06 (board `s`) and 4A-09 (changed in Jira) on the new build,
plus a new step for V38 (an unattended `status … --no-input` to another status → exit 0).
Part of the implementation, not of this note: the V38 register row and the README "known
limitations" entry (self-transitions are not offered).

## Not in scope

Offering self-transitions by explicit name; reading the issue and its transitions in one request
(`expand=transitions`); any other workflow change.
