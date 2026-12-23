# jbench slice 4b — carry-over for slice 4c

Slice 4b (project selection and optional fields at capture) is complete on branch
`jbench-slice-4b` and awaits the human gate before any live-Jira check. Acceptance:
`tests/acceptance/test_slice4b.py`, driving the CLI (`main`), the reconcile service
and the workspace (Pilot) against `FakeJira`. Everything was tested against the mock
Jira only; register rows V35–V37 are `assumed`. Design:
`docs/superpowers/specs/2026-12-21-jbench-slice-4b-design.md`; plan:
`docs/superpowers/plans/2026-12-21-jbench-slice-4b-selection-fields.md` (reviews next
to them, `*-design-review.md`, `*-plan-review.md`).

## What was built

- Config: every writer goes through `config.update_config` or `config.save_config`,
  both under the exclusive lock `config.toml.lock` (not re-entrant). Two processes
  writing different settings no longer lose each other's change.
- `[projects]` in `config.toml`: `pins` (keys) and `aliases` (name → key). Project
  lookup order: key → alias → exact name. An exact key ignores aliases (the board
  holds keys). A key that later appears for an existing alias shadows it with a note.
- Commands: `pin [PROJECT]`, `unpin PROJECT`, `alias [NAME PROJECT | --remove NAME]`,
  all with `--json` `{pins, aliases}`; read-only `fields [-p | --parent] [--type]`
  with `--json` `{project, type, parent, fields: [{id, name, kind, required,
  options: [{id, name}]}]}`. `add`/`sub` take repeatable `--field NAME=VALUE`.
- Picker order: pinned → recent → other relevant. Aliases in completion.
- `--field`: NAME is a field id or case-insensitive name; options by name or
  `id:<id>` (always an id); multi-select comma-separated; labels literal words;
  text areas keep paragraphs (`hardBreak` for single newlines); C1 controls refused.
  Exit 2 for unknown, duplicate, ambiguous or jbench-set fields and bad values;
  exit 3 `unsupported_fields` for a known unsupported kind. Nothing is logged or sent
  on these. `sent` action-log lines gain `fields=<id>,<id>` (ids only).
- Board: `tab` in a capture card runs `fields` through the console, offers the
  optional fields, shows what was added on the card, and composes `--field` with
  field ids and `id:<id>`; board and CLI payloads are equal for the same choices.
- Assignee display name in the "not on your board" note; "create again" after an
  unknown outcome names the fields it will not resend.
- Docs: README (commands, capture sections, settings, privacy, roadmap), troubleshooting
  (`--field` refusals, config lock), SECURITY, register V35–V37, OpenSpec deltas
  (`task-capture`, `command-line-contract`), tracker 5.3 and 5.4 ticked,
  `scripts/demo_workspace.py` createmeta with Description, Priority and Region so `tab`
  works in the demo.

## Rulings (from the build)

- **R1:** the console sets `project_is_key` for `FieldsRequest` as for `AddRequest`
  (console.py), so a board `fields -p KEY` never goes through alias or name lookup.
- **R2:** `jbench-slice-4b` rebased onto main f809c2e before Task 9 (PRs #5, #6).
- **R3:** the picker without pins now lists recent projects before other relevant ones
  (old code listed relevant first; design §4.4 step 5 and the 4b design both say recent
  first). One visible ordering change for users without pins.
- **R4:** the capture card hint is `enter create · tab fields · esc keep · ^u clear`
  (the brief's longer wording was truncated at every width); the capture editor's
  minimum width went from 48 to 53 cells (`CARD_MIN`, editor overlay only).
- **Task 2:** alias targets on write paths use the write-path check (`_validated`); a
  403 on a list/open/-p alias target keeps each path's own wording.
- **Task 3:** a 403 on the alias-*name* probe is refused like an accessible key (exit 2,
  "is a project key"), since `resolve_project` raises on a hidden key before it could
  reach an alias; exit 6 stays for the alias target and the `pin` argument. `pin`,
  `unpin` and `alias` take `needs="config"` and refuse with exit 4 when the token
  belongs to another account, except local removal and listing.
- **Task 5:** the `--field` tests that assert new behaviour (payload, `fields=` in the
  log, exit codes) were not shown failing first, since none could pass on the old code;
  the fix round's own test was shown RED.
- **Task 6:** `rich_render` needed no change (literal `Text` already).
- **Task 7:** only the create-again labels changed; `_create_again`'s safeguards
  (abandon after `sent`, `new_despite_unknown`) are untouched.
- **History correction (slice-3 D1):** board actions run through `Console.start()` and are
  echoed in the console but not recorded in console history; only lines typed into the
  console input go through `_record`. The slice-3 plan's D1 line ("Echo, history and parity
  come for free") was wrong about history (that executed plan is left as written).
  README, SECURITY and the OpenSpec deltas were corrected in 4b; the 4b design's Privacy
  bullet and the 4b plan's Task 9 clause were corrected in place.
- **Task 8:** a late completion never merges a previous draft's fields into a newer
  draft; fields restored after an unknown outcome follow the draft's identity, not its
  text (retyping identical text is a new draft).

## Deferred

- Team conventions: templates, outcome on done, staleness hints (not started).
- A multi-line board editor (a multi-line `Description` is a single line in the `tab`
  form; use `--field` with `$'a\n\nb'` for paragraphs).
- **D4:** each board `tab` prints the full `fields` listing in the console. By design
  (it is the feedback that the lookup ran); revisit with UX feedback.
- **D8:** three pre-existing OpenSpec >500-character warnings in `command-line-contract`
  ("Stable exit codes"), `onboarding-identity` ("Sign-out and local data removal") and
  `task-capture` ("Projects named by key or exact name"): unchanged by 4b.
- Windows lock contention is untested (as for the action log); Windows CI runs the
  suite.
- Slice-3 items still open: see `2026-12-15-jbench-slice-3-carryover.md` and the 4a
  carry-over (pending-create card hint at 80×24, rejected-create wording).
- Accepted 4a edge still applies: `place` decides by assignee only.

## Final whole-branch review: findings and fixes

- **F1 (reconcile left fields on the next capture):** `r` on a pending create now moves
  the draft's fields and `FieldList` into the reconcile line's `_Sent` (like a submit),
  with the draft generation. A confirmed or "create it again" outcome drops them with
  the summary; an unresolved one restores them only if the draft is still the same
  generation, so a newer draft keeps its own. Tests: marker recovery, create-again,
  newer draft.
- **F2 (stale-context removals):** `alias --remove` and `unpin` decide inside the locked
  `update_config` callback on the file as it is then; "not present" is reported only
  from there. `unpin` first reads the preferences on disk (no Jira when the pin is
  there); Jira is asked only when nothing on disk matches, outside the lock. A change
  that returns its input writes nothing (`update_config`). The result carries the
  actual preferences.
- **F3 (`fields` dropped destination warnings):** `FieldList.warnings` (excluded from
  JSON) carries `dest.notes`; `render_warnings` prints them. Human output starts with
  `PROJECT · Type [under KEY]`.
- **D1, D2, D3, D5, D6, D7:** the picker test renamed; human `fields` marks required
  entries (` · required`); the capture card's fields row starts where the summary text
  does (x=3); the CLI/board parity test compares whole field dictionaries; README and
  the OpenSpec requirement say `fields` lists every field `--field` accepts (the `tab`
  picker offers the optional ones); AGENTS.md updated.
- **Residual round (authorized by the maintainer):** F2 was finished — every "not
  pinned" outcome of `unpin` is decided inside the locked callback, and a missing or
  other-account config is `config_changed` (exit 2). An attempt to finish F1 (per-card
  draft generations) was reverted after review reproduced a regression (reopening an
  unknown-outcome draft dropped its fields) and an unfixed case (two pending creates on
  one card).

## Known issue: board draft fields and pending creates (resolved in slice 4c)

Board drafts (summary, added fields, `FieldList`) are kept per card, while a card can
hold several pending creates. Remaining case: after a create's outcome is unknown, if a
new draft on the same card gets fields before `r` settles the old create, a confirmed
or "create it again" outcome clears that draft's fields and `FieldList` (its summary
stays). Nothing wrong is sent to Jira: the fields are lost from the draft and `tab`
adds them again. Proper fix: track drafts per operation, not per card — a design change
to the board's draft model, to be planned and reviewed on its own.

**Resolved in slice 4c (2026-12-23):** a submitted draft leaves the card and outcomes
never change a newer draft; see
`docs/superpowers/specs/2026-12-23-jbench-slice-4c-design.md`.

## Documentation and screenshots

`docs/screenshots/readme-*.png` were not regenerated: they show the board, preview and
console, and the capture card is in none of them; the board's default look did not
change (the editor overlay is 5 cells wider only at narrow widths).

## Slice 4c and live verification

- **4c (`jb` shorthand, AC11):** write and have the human approve the plan from design
  §8.3; record the manual shell matrix in `docs/support-matrix.md`. Tracker 5.5.
- **Live verification before any release-note claim** (human-approved site, project and
  operation; none was made in 4b): V35 (createmeta marks optional fields
  `required: false`; Priority may be required with a default), V36
  (`fields.assignee.displayName` is present in issue reads), V37 (a textarea field
  accepts several-paragraph ADF with `hardBreak`). Still awaiting the same for V14,
  V32–V34 (transitions) and V10, V13, V27–V30 (capture).
