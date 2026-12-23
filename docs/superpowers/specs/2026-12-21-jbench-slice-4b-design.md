# jbench slice 4b — project selection and optional fields at capture — design

Status: approved by the human 2026-12-21. builder check done, its five questions settled (four as builder calls marked below, one by the human: re-create choice A). Adversarial review by GPT Sol 2026-12-21: two MAJOR and three MINOR findings, all accepted and fixed here; second pass: one MAJOR and one MINOR, both accepted and fixed (record: `2026-12-21-jbench-slice-4b-design-review.md`). Extends the approved design `2026-12-13-jbench-design.md` (§3.6, §4.4, §6.6, §8); section numbers below refer to it. Risk: **Critical** (decides where a create goes and what it writes), so the plan gets an adversarial review and the human's approval before implementation.

Note (2026-12-23): slice 4c replaced the board's draft handling: a submitted draft leaves the card, and a submission that was definitely not created reopens the card only when it is empty (otherwise it is printed in the console); see `docs/superpowers/specs/2026-12-23-jbench-slice-4c-design.md`.

## Intent

The user captures into three projects run by three different teams. Choosing among three projects is not the bottleneck; the teams' differing expectations about what goes into a task are. 4b therefore keeps project selection small (what the spec already promises) and puts its weight on letting a capture carry more than a summary — above all a Description — from the board and the CLI alike.

## Goals

1. `pin`/`unpin PROJECT` and `alias NAME PROJECT` as in §4.3/§4.4, stored in `config.toml`; the project picker lists pinned → recent → other relevant → search (§4.4 step 5).
2. Optional fields at capture (slice-3 decision D2): `tab` in the board's capture card, and `--field NAME=VALUE` on `add`/`sub` for parity.
3. Carry-over: the "not on your board" note names the assignee's display name.

## Non-goals (agreed: keep it simple, option A, 2026-12-21)

- Per-project templates, remembered field values or defaults beyond today's remembered issue type.
- An outcome note on `done`, comments, or "hasn't moved in N days" hints. The three team conventions (what goes into a task, how often it moves, what done means) are recorded as candidate features for a later slice, each with its own design.
- `init` offering pins/aliases (three projects = three commands).
- Recents ranking beyond "newest first from the action log" (exists today).

## Anti-goals

- A capture card that turns into a form: the default stays summary-only, one keystroke to create.
- Any path where a field value reaches Jira other than through `add … --field` (the board composes the command, slice-3 D1).
- Any guess about which field or option the user meant.

## Approaches considered for `tab` (human picked 1, 2026-12-21)

1. **Choose fields, then fill them (picked).** `tab` lists the optional fields jbench can fill for this project and issue type (from the createmeta already fetched for required fields — no extra request when cached); the user picks one, fills it in the existing fields form, and returns to the card; `tab` again adds another. Reuses the slice-3 fields form; stays short with 40 optional fields.
2. One form with every optional field — rejected: a wall of inputs on large projects.
3. Description only — rejected: covers only part of D2; the gap would return.

The human expects this to need UX feedback after use; the flow is kept in one place (the capture card + one picker + the existing form) so it can be changed cheaply.

## Design

### Pins and aliases

- Config (`config.toml`, non-secret, §6.2): `[projects] pins = ["OPS", "WEB"]`, `[projects.aliases] front = "WEB"` (an alias can never equal a project key, so not `web`; corrected after plan review finding 3). Stored as project **keys**; validated on use, never trusted.
- Commands (CLI and console): `pin PROJECT`, `unpin PROJECT`, `alias NAME PROJECT`, `alias --remove NAME`, and `alias` / `pin` with no argument list the current ones (`--json` too). `PROJECT` accepts a key, an alias or an exact project name (same lookup as below) and is resolved to a key against Jira before saving (unknown or inaccessible → exit 6, nothing saved). **Removal is local first (review finding 5):** `unpin X` and `alias --remove NAME` first match the stored pin keys / alias names (case-insensitive) without any Jira call, so a deleted or inaccessible project can be unpinned, also offline; only if nothing stored matches does `unpin` resolve `X` against Jira (a project name → its key) and remove that key, or report it was not pinned.
- Alias names: 1–32 characters `[a-z0-9_-]`, case-insensitive, stored lower-case. Refused if equal to an accessible project key (§4.4), and refused if shaped like an issue key (`links.ISSUE_RE` after upper-casing, e.g. `demo-1`): `open` treats such input as an issue (`workload.py:115–117`), so the alias would mean different things in `open` and `add -p` (review finding 3). If a project with that key appears later, the key wins and a warning names the shadowed alias.
- **Lookup order everywhere a project is named** (`-p`, `context`, `open`, `list -p`, `pin`, `alias`): exact project key → alias → exact project name (slice 3). Exactly one candidate per step; a name matching several projects is refused with the candidates (as today). Never fuzzy.
- **Config writes are serialized (review finding 2):** `update_config` holds an exclusive inter-process lock (`config.toml.lock`, same mechanism as the action log's `_lock`) across the whole load → change → save, and every config writer goes through it — pins, aliases, the remembered issue type, the TUI's layout save, `doctor`, and `init` (whose plain `save_config` moves under the same lock). Today the load-modify-save is unlocked, so a TUI saving its layout on exit can overwrite an alias saved by another process; with aliases that loss could later send a create elsewhere. Test (corrected, second-pass finding 2, then plan review finding 7): start thread A and wait until its `change` has been entered — it then blocks on an event that only the test releases; only then start thread B and assert it has not entered its `change`; release A; both finish (bounded joins) and both changes are on disk. (A shared start barrier would let either thread take the lock first.)
- Picker (§4.4 step 5, unchanged trigger): pinned (config order) → recent (action log, newest first) → other relevant projects → `Search…`; each project once.
- Completion: aliases complete wherever project keys complete.

### Optional fields at capture

- **Which fields:** for the resolved project and issue type, every createmeta field that is not required **or is required with a default** (Jira Cloud often marks Priority so; `classify` skips those for the required prompt, so without this they could be set nowhere), not set by jbench (`JBENCH_SET`) and of a kind jbench can fill (`fields._kind`, same kinds as required fields: text, textarea, number, date, datetime, option, multi-option, labels). Description is a textarea. Unsupported kinds are not offered.
- **New read-only command `fields` (CLI, console):** `fields -p PROJECT [--type T] [--parent KEY] [--json]` resolves the destination exactly as `add`/`sub` would (§4.4, including the issue-type choice and remembering it) and lists the fields `--field` accepts there: name, id, kind and options (name and id). It makes `--field` discoverable from the CLI and is the board's way to learn the fields (below). Nothing is written.
- **Board (`tab` in the capture card):** `tab` runs `fields -p OPS` (or `fields --parent DEMO-1` in a child card) through the console, like every board action (slice-3 D1), so there are no board-side Jira reads; a busy console gives the existing busy note. The issue type it resolves is shown on the card and passed as `--type` in the composed `add` — only when `tab` was used; without `tab` the composed command is unchanged from today. The card's hint becomes `enter create · tab fields · esc keep · ctrl+u clear`. `tab` → picker titled `Add a field — OPS · Task` listing the offerable fields by name (already-added ones marked) → the existing fields form for that one field → back to the card, which shows a line `+ Description, Priority` (sanitized names). `tab` again adds another; choosing an already-added field asks `Edit` / `Remove` — Remove takes it off the card and out of the composed command, leaving the summary and the other fields untouched (review finding 4). `esc` in the picker or form returns to the card unchanged. On `enter` the board composes `add -p OPS --type … --field "Description=…" … SUMMARY` and runs it through the console as today; the echo shows the whole command. On failure the card reopens with summary **and** field values (§3.6 "reopens with all entered values").

  ```
  ┌NEW · Task in OPS Operations──────────┐
  │Rotate prod certs▌                    │
  │+ Description                         │
  └enter create · tab fields · esc keep──┘
  ```
- **CLI and console (`--field NAME=VALUE`, repeatable, on `add` and `sub`):**
  - NAME: the field's name (exact, case-insensitive) or its id (`customfield_10010`, `description`). A name matching several fields is refused with their ids. Unknown → exit 2 listing the offerable fields. A field jbench sets itself (`summary`, `project`, `issuetype`, `parent`, `assignee`, `reporter`) → exit 2 naming the dedicated option. A known field of an unsupported kind → exit 3 `unsupported_fields` (as for required fields).
  - VALUE: as typed in the form — option and multi-option by option **name** (exact, case-insensitive), or by option **id** written `id:10001`. The two never mix (review finding 1): `id:<id>` is always an id and is never matched as a name; a plain value is only ever matched as a name, never as an id. A name matching several options, or none, → exit 2 listing them with their `id:` form. **The board always composes options as `id:<id>`** — every option and every multi-option selection, whatever its name — so the option sent is the one picked even if the field's metadata changes between picking and submitting (second-pass finding 1); the card shows the names, the echoed command the ids. Name lookup is for commands people type. Tests: option id 1 named `North, South` and option id 2 named `1`, picking the first sends id 1; metadata refreshed between picking and submitting (id 1 renamed `Azure`, a new id 2 named `Blue`), picking `Blue` (id 1) still sends id 1; labels and multi-option comma-separated; dates `YYYY-MM-DD`; serialization by the existing `fields.serialize`.
  - The same field twice → exit 2.
  - A `--field` value for a field Jira requires counts as its answer: the required-fields prompt asks only for what is still missing.
  - All `--field` checks run after destination resolution (they need createmeta) and before the `sent` line: nothing is logged or sent on any of these errors.
- **Description text:** a value that contains real newlines (CLI only: `$'…'` or a quoted multi-line argument) becomes ADF paragraphs at blank lines and hard breaks at single newlines; today it is one paragraph. No escape sequences: `\n` stays literal text (a new escape rule would change the public grammar). The board's fields form stays single-line for textarea fields in 4b, and the console is single-line, so board descriptions are one paragraph — the first thing to revisit with UX feedback (a multi-line editor would also need a newline-safe console line and history format).
- **Action log:** the `sent` line records the field **ids** given (`fields=description,priority`), never their values (§6.7 keeps summaries only; descriptions may be long or sensitive).
- **Re-creating after an unknown outcome (human's choice A, 2026-12-21):** `reconcile`'s "create it again" rebuilds the request from the action log, which holds field ids but no values. When the `sent` line lists fields, the choice is worded `Create again without Description, Priority? Add them in Jira afterwards` (sanitized names from createmeta; the id if the name is unavailable), and the new `sent` line records no `fields=`. No field value is stored anywhere to make this possible. Without `fields=` the choice reads as today.
- **Privacy (corrected after implementation; see the 4b carry-over):** commands typed into the console, including `--field` values, are kept in console history (local, 0600, per identity, clearable — §6.3). Board actions — capture summaries and `tab` fields — are echoed in the console but not saved to history. The action log records field ids only. Documented.

### "Not on your board" note

Uses the confirmed issue's assignee display name (sanitized): `DEMO-9 was created assigned to Alex Example, so it is not on your board`. Unassigned → `… created unassigned, …`.

## Constraints

- Builds on slice 4a's `fields.classify(…, skip=…)` change; 4b is implemented after 4a merges.
- Exit codes, JSON shapes and the action-log format are public contracts (§4.7, §6.7): additions only — `pin`/`alias` JSON listings, the `fields=` key on `sent` lines.
- Changes existing behaviour in one place: all config writes become serialized under a lock (review finding 2). No public contract changes from that.
- No new dependencies. Synthetic data only. No live Jira calls without explicit approval.

## Left to the builder (plan)

- Exact widget for the field picker (reuse `PromptScreen`) and the card's field line truncation at 80×24.
- Config migration (absent `[projects]` table = no pins/aliases).
- Test layout, task split.
