# jbench — Design Specification

- Date: 2026-12-13
- Revision: 2.1 — design review resolved (§14); plan-review corrections P2, P10–P12 applied (allow-host deferred, exit 4 covers trust, link precedence, ID validation)
- Status: Approved by product owner (2026-12-13, revision 2)
- Classification: CRITICAL (architecture, credentials, public CLI contract)
- Baseline requirements: `/CLAUDE.md` (product). This document records the decisions made during brainstorming on top of that baseline; it does not restate every requirement there.

Legend: **[decided]** = chosen by the product owner. **[proposal]** = designer's call, presented to the product owner. **[builder]** = left to the implementer within the stated constraints. **[assumed]** = external behaviour not verified live; tracked in the verification register (§7.1).

---

## 1. Intent

Individuals working across many Jira projects discover tasks and subtasks continuously while executing work. Jira is project-centric; their workload is person-centric. jbench is a terminal-native personal interaction layer over Jira that makes capturing work as cheap as writing a post-it, and shows one cross-project view of "my work", without becoming a parallel task system.

Primary objective: frictionless task capture and management during dynamic project execution. Everything else is secondary.

### Goals
- Capture a task or subtask with only a summary, from the board or console or standalone CLI, landing in the right Jira project/parent.
- One consolidated cross-project board of assigned work, and a separate created-by-me view.
- Split workspace: board above, jbench console below, sharing live state and one command engine with the standalone CLI.
- Every resolvable Jira reference opens the native Jira page.
- Failures are visible and recoverable; no lost input, no duplicate issues, no write reported as confirmed without evidence.
- Every Jira write is recorded in a local, human-readable action log that also enables recovery after crashes.
- A second user on a different Jira Cloud site works without code changes.

### Non-goals (MVP)
Everything listed under "Initial non-goals" in CLAUDE.md, plus: drag and drop, project move/reassignment, offline/local drafts, personal focus, Jira Data Center support, OAuth, token commands, multi-site profiles, workflow-mapping UI.

### Anti-goals (failure even if it "works")
- jbench holds tasks that are not in Jira (becomes a second to-do list).
- A write goes to a project the user did not deliberately choose.
- Browsing the board changes where the console writes.
- A pending, unknown or merely observed change is displayed as a proven confirmed operation.
- Retrying creates a duplicate issue.
- Escape sequences in `--json`/`--csv`/piped output; untrusted Jira text able to emit terminal control sequences or be interpreted as markup/actions.
- Jira data or credentials of one account visible to another account.

---

## 2. Approaches considered

### 2.1 Capture for unknown ownership [decided: A + optional B, no C]
Every Jira issue belongs to exactly one project; there is no native personal inbox.

| | Approach | Trade-off |
|---|---|---|
| **A** | Pick at capture time via fast fuzzy project picker (pins, recent, search) | Always correct destination; a 1–2 keystroke decision |
| **B** | Optional user-configured inbox project (must already exist, user must have create permission; jbench never creates or assumes one) | Zero-decision capture; needs later triage (move/re-file) |
| C | Local drafts | Invisible to others, loss risk, makes jbench a parallel task list — rejected for MVP |

Input text is never discarded on failure (in memory for the session). The action log (§6.7) records *submitted* writes for recovery; it is not a draft store and never holds unsubmitted work.

### 2.2 Card density [decided: post-it cards default]
Post-it boxed cards (key on top edge, 2 summary lines, type/priority or parent on bottom edge). Compact one-line cards are a toggle (`v`) and an automatic small-terminal fallback.

### 2.3 Jira integration [decided]
| Option | Verdict |
|---|---|
| Direct REST (Jira Cloud platform API v3) behind a jbench adapter | **Chosen** |
| Atlassian CLI (`acli`) | Rejected: proprietary external binary, subprocess-driven, cannot list available transitions ([forum](https://community.atlassian.com/forums/Jira-questions/How-can-I-view-available-transitions-of-a-workitem-with-the-cli/qaa-p/3257173)) |
| ankitpokhrel/jira-cli | Rejected as dependency: Go CLI, not a library for a Python app, separate installation. Its non-secret config is a candidate for optional import. |

### 2.4 Language and TUI framework [decided: A]
| Option | Trade-off |
|---|---|
| **A. Python + Textual** (+ Click, httpx, Pydantic, platformdirs, keyring, uv) | Widget tree, CSS layout, focus, overlays, per-widget mouse events, click actions, async workers, Pilot + snapshot testing. Cost: Python runtime; slower cold start than a native binary. |
| B. Go + Bubble Tea v2 / Lip Gloss v2 | Single binary, instant startup. Cost: focus layers, overlays, hit-testing, scrolling lanes hand-built. |
| Rust + Ratatui | Same hand-built-UI cost as B; dropped. |

---

## 3. Workspace UX

### 3.1 Layout and modes [decided]
- Lanes = projects (rows). Columns = normalized stages, default = Jira status categories: **To Do / In Progress / Done (last 7 days)**. "Last 7 days" = the issue entered a Done-category status within the last 7 days, evaluated by Jira relative to the user's Jira time zone (JQL `statusCategory = Done AND statusCategoryChangedDate >= -7d` [assumed]; fallback `resolutiondate >= -7d` if the field is rejected, recorded as a site capability). Reopened issues leave Done because their category changes.
- Modes: split (default), board-only, console-only. Console resizable, collapsible, maximizable. Switching modes preserves console input, history, selection, scroll positions and collapsed lanes.
- Pinned lanes (◆) sort first; empty lanes hidden by default; lanes collapse (`z`).

Default split, ~100×24, post-it cards (synthetic data):

```
 jbench · Assigned to me · 13 issues · 3 projects · synced 12s ago                       [Filter]
┌───────────────────────────────┬───────────────────────────────┬───────────────────────────────┐
│ TO DO                       5 │ IN PROGRESS                 4 │ DONE · last 7 days          2 │
├─ ▾ ◆ DEMO  Demo Platform ─────────────────────────────────────────────────────────── 6 ─ [+] ─┤
│ ┌DEMO-142────────────────────┐│ ┌»DEMO-123───────────────────┐│ ┌DEMO-118────────────────────┐│
│ │Review proposed change      ││ │Investigate service         ││ │Update runbook              ││
│ │ to routing                 ││ │ issue · 1/2 subtasks       ││ │                            ││
│ └Task────────────────────────┘│ └Bug·High────────────────────┘│ └Task────────────────────────┘│
│   +2 more  (→ scroll lane)    │                               │                               │
├─ ▾ OPS  Operations ───────────────────────────────────────────────────────────────── 4 ─ [+] ─┤
│ ┌OPS-77──────────────────────┐│ ┌✗ OPS-79────────────────────┐│ ┌OPS-71──────────────────────┐│
│ │Rotate staging certs        ││ │Close incident review       ││ │Archive old alerts          ││
│ │                            ││ │                            ││ │                            ││
│ └Task────────────────────────┘│ └→Done failed · r────────────┘│ └Task────────────────────────┘│
├─ ▸ WEB  Web Frontend ─────────────────────────────────────────────────────────────── 3 ─ [+] ─┤
└───────────────────────────────────────────────────────────────────────────────────────────────┘
┌─ Console ──────────────────────────────────── ctrl+↑↓ resize · ctrl+b board · ctrl+t console ─┐
│ › add "Draft rollback steps"                                                                  │
│   ◌ creating in DEMO (from context DEMO) … waiting for Jira                                   │
│ › status OPS-79 done                                                                          │
│   ✗ OPS-79: transition 'Done' needs field Resolution — r: retry with picker                   │
│ jbench [DEMO] › sub DEMO-123 "Verify ret▌                                                     │
└───────────────────────────────────────────────────────────────────────────────────────────────┘
 selected: DEMO-123   tab focus · enter preview · o open in Jira · n new · N subtask · s status · ? help
```

Console-only: board collapses to a one-line summary that keeps pending/failed/unknown counts visible:

```
 jbench [DEMO] · board hidden: 13 issues · 1 pending · 1 failed · 0 unknown · synced 12s ago  [console only]
```

Small terminals [proposal]: board pane < ~14 rows or < ~90 cols → automatic compact cards; < 80×24 → one pane at a time (ctrl+t / ctrl+b) with a status line; below ~60×15 a "terminal too small" notice while the console stays usable. Exact thresholds [builder], tuned by snapshot tests.

Compact cards: `DEMO-142 Review proposed chan…`. Each issue is always placed by its own lane and column. A subtask is indented `└ DEMO-131 …` under its parent only when the parent is visible in the same lane and column; otherwise it is a normal compact card with a short parent reference (`↑DEMO-123`, a link). In post-it mode subtasks are separate cards with `Sub-task of DEMO-123` (a link) on the bottom edge. Parents not assigned to the user are never synthesized as cards.

### 3.2 State indicators (text first, colour second) [decided]
`»` selected · `◌` pending (sent, awaiting Jira) · `✓` confirmed (transient, console) · `✗` failed/rejected (actionable) · `?` outcome unknown (reconciling or needs decision) · `≈` observed in target state, outcome not proven · `⚠` status not mapped to a column (real status name shown) · header `synced Ns ago` / `partial` / `stale`.

### 3.3 Colour [decided]
Semantic roles: `selected`, `context`, `link`, `pending`, `failed`, `uncertain`, `stale`, `muted`, `lane-header`. Default theme maps roles onto the terminal's ANSI palette; users may override roles in a theme section of the config (Textual CSS variables). `NO_COLOR` honoured. Colour never the sole carrier of meaning. Visual hierarchy, readability, selection visibility and context visibility are functional requirements; aesthetic refinement (taste/Impeccable pass) happens once the TUI slice runs in a real terminal.

### 3.4 Focus and keyboard model [decided]
- Three focus layers: **board**, **console**, **overlay** (picker, preview, dialog, inline editor, context menu). Overlays are modal; `Esc` returns focus to origin.
- Single-key shortcuts are active only when the board has focus. When the console has focus, all printable keys go to input; only Ctrl-chords are global.
- `:` from board focuses console; `Esc` in console returns to board **keeping input**.
- Footer shows context-sensitive shortcuts; `?` opens full contextual help.
- No separate command palette: the console with completion is the palette.
- Board keys: arrows/hjkl move selection, `enter` preview, `o` open in Jira, `n` new in lane, `N` subtask/child of selected, `s` status, `z` collapse lane, `v` compact toggle, `/` filter, `r` retry/resolve, `x` dismiss. Global: `ctrl+t` console mode/focus, `ctrl+b` board mode/focus, `ctrl+↑/↓` resize. Exact bindings [builder] subject to terminal conflict testing (avoid ctrl+s/ctrl+q).

### 3.5 Mouse and links [decided]
- Click on a link region (issue key, issue title, lane project key/name, parent reference, epic/linked references in preview) → opens the Jira web page.
- Click elsewhere on a card → select. Right-click on a card → context menu (Change status…, New subtask/child…, Preview, Open in Jira); this is the mouse path for status changes. `enter` → preview. `o` → open selected in Jira.
- Keyboard reach for every reference: the preview overlay lists all of the issue's references (project, parent, epic, subtasks/children, linked issues) as numbered focusable items; `1–9` or `tab`+`enter` opens one. In console output every reference is a link, and `open REF` accepts any issue or project key.
- Inside the TUI, link activation is handled by jbench (click action → `webbrowser.open`), because mouse capture prevents the terminal's own OSC 8 handling. Standalone CLI output uses OSC 8.
- Drag and drop: **deferred**. Future: same-lane drag → opens the status picker; cross-lane drag is never a status change and never silently reassigns — it may later become an entry point to an explicit, validated project-move workflow.

### 3.6 Rapid capture on the board [decided]
`n` / `[+]` in a lane opens an inline editor card at the top of that lane's To Do column; `N` on a selected card opens it for a child of that card.

```
├─ ▾ OPS  Operations ────────────────────────────── 4 ─ [+] ─┤
│ ┌NEW · Task in OPS Operations────┐
│ │Rotate prod certs▌              │
│ └enter create · tab fields · esc─┘
```
- The resolved destination (project, issue type, parent) is shown before submission. For an epic parent the label states the different kind explicitly: `NEW · Task under epic DEMO-100` (§4.4).
- Summary only. Additional fields are requested only when Jira requires them or the user presses `tab` (§6.6).
- Issue type: the project's standard "Task" type, or its subtask type for subtasks. If ambiguous, ask once and remember the issue-type **ID** per project; if that ID no longer exists, ask again.
- `Esc` closes but keeps text for that lane/card for the session; `ctrl+u` clears.
- On failure the editor reopens with all entered values.
- **Assignee** [decided: default me]: three explicit modes, `--assignee me|default|none`:
  - `me` (default): `assignee` set to the user's account ID in the create call (one write, no partial state).
  - `default`: field omitted; the project's default assignee rule applies (may be a person, or unassigned).
  - `none`: `assignee` explicitly null; rejected by projects that disallow unassigned issues.
  If `me` is rejected, the reason is shown and the user may choose `default` or `none`. The card's placement (assigned board vs created view) always follows the **actual** assignee reported by Jira for the confirmed issue [assumed semantics, §7].
- On submit, a `◌ creating…` card appears in the lane immediately and becomes the real issue (key) only after Jira acknowledges it.

### 3.7 Status changes [decided]
`s`, right-click → Change status, or `status KEY [target]`. jbench fetches currently available transitions (`GET /issue/{key}/transitions?expand=transitions.fields`) and shows only those:

```
DEMO-123 · In Progress → ?
  1  Resolve       → Done   (needs: Resolution)
  2  Close         → Done
  3  Back to To Do → To Do
```
- Target given and exactly one transition leads there → executes. Several → picker (interactive) or exit code 3 listing them (non-interactive). None → error naming available transitions.
- Required transition fields → prompt only for those (§6.6).
- Never invent statuses or transitions. Uncertain outcomes are reconciled per §6.5.

### 3.8 Failed writes and sync [decided]
- Board shows last confirmed Jira state; pending operations are an overlay on top of it, never a replacement.
- Operation states and allowed recovery are defined in §4.5. `r` performs the recovery that state permits (correct & resubmit, retry retrieval, reconcile); `x` dismisses the notice. Dismissal never discards unsaved input and never forgets an unresolved operation (it stays in the action log and `log pending`).
- Refresh preserves selection, scroll positions and collapsed lanes.
- **Command echo** [decided, default on, configurable]: every visual action prints its equivalent command dimmed in the console, e.g. `› add -p OPS "Rotate prod certs"   (from board)`.

---

## 4. Commands, parity and context

### 4.1 One command model [decided; resolved per review R11]
Parsing, execution, prompting and rendering are separated:
1. **Parse**: Click command definitions turn argv (standalone) or a `shlex`-split console line into a typed `CommandRequest` (Pydantic model). Click callbacks do no I/O and never prompt.
2. **Execute**: one async `Executor.run(request, ui) -> Result` calls application services. Same code path for both interfaces.
3. **Prompt**: through a `Ui` port with two implementations: `TtyUi` (standalone; when non-interactive it raises `NeedsInput` → exit code 3) and `TuiUi` (opens overlays and awaits the user's answer).
4. **Render**: typed `Result` → human (OSC 8 or plain) / JSON / CSV for the CLI, or widgets/text for the console pane.

- In the TUI, execution runs as a Textual async worker on the app's event loop (not a thread); navigation and typing stay live. `ctrl+c` in the console cancels the running command; a write already sent is not "cancelled" but moves to `unknown` and is reconciled.
- Help, usage errors and command exceptions are captured into `Result`/error objects and rendered in the console; nothing writes to the real terminal while the TUI owns it.
- No subprocess.
- **Proof of concept first** (plan task 0, mocked data only): help, invalid arguments, an async command, a required-field prompt via overlay, cancellation, and navigation during a running command. The integration approach is confirmed only after this passes; if Click cannot be confined to parsing, the fallback is argparse with the same request/executor split [builder].
- Workspace-only commands: layout/mode commands, `quit`. Standalone-only: `init`, `logout`, `shell install/uninstall`, `--version`, launching the TUI. `doctor` runs in both. Documented in help.
- Completion: commands, flags, project keys/aliases, issue keys from current state. Contextual help: `help`, `<cmd> --help`, `?`.
- History: persisted per identity (§6.3), `ctrl+r` search. Privacy: `history.enabled` (default on), `history.max_entries`, `history clear`; secret-bearing inputs are never recorded; file mode 0600.

### 4.2 MVP command set (illustrative names, final names [builder])
`init`, `logout [--purge]`, `doctor`, `list [--created] [-p KEY]... [--json|--csv]`, `projects [--all]`, `search TEXT`, `show KEY`, `open KEY|PROJECT`, `add [-p KEY] [--type T] [--assignee me|default|none] SUMMARY`, `sub PARENT SUMMARY`, `status KEY [TARGET]`, `done KEY`, `context [KEY|--clear]`, `pin/unpin PROJECT`, `alias NAME PROJECT`, `refresh`, `log [pending]`, `reconcile OP`, `log clear`, `cache clear`, `history clear`, `config …`, `shell install|uninstall`.

Note (2026-12-23): the `jb` shorthand was dropped by the maintainer, so `shell install|uninstall` (above and in §4.1) is no longer part of the command set; see `docs/superpowers/specs/2026-12-23-jbench-slice-4c-design.md`.

### 4.3 Selection, filter, context [decided]
- **Selection**: transient highlighted card; drives `o`, `N`, `s`, preview. Never affects console writes.
- **Filter**: view-only. Never affects writes.
- **Working context**: explicit (`context DEMO`), shown in the console prompt `jbench [DEMO] ›` and workspace header. Session-scoped in the TUI. Standalone CLI: context comes from the `JBENCH_CONTEXT` environment variable (per shell, works with direnv); never persisted to config. Standalone `jbench context DEMO` prints the current value and the `export` line to set it. The TUI starts with `JBENCH_CONTEXT` as its initial context if set.

### 4.4 Destination resolution for create [decided; hardened per review R16]
Precedence for choosing the *candidate* destination:
1. Explicit arguments (`-p`, `sub PARENT`).
2. Deliberate board action (lane `[+]`/`n` → lane project; card `N` → that parent).
3. Working context.
4. Configured inbox project.
5. Fuzzy project picker (pinned → recent → search all accessible). Non-interactive: exit code 3 with a hint, never a guess.

Resolution is a validation step that yields stable IDs: `Destination(project_id, project_key, issuetype_id, parent_id | None)`, checked against create metadata (cached per project, refetched on failure).
- **No fall-through**: if the candidate chosen at a given step is invalid (unknown/inaccessible project, no create permission, no eligible issue type, parent missing/moved/inaccessible, stale inbox), resolution fails with an error naming that destination. It never silently tries the next step. Interactive users may then explicitly open the picker.
- Conflicts: parent given with a different `-p` project → reject, name both, keep input.
- Parent kinds (Jira Cloud hierarchy, read from the parent's issue-type `hierarchyLevel` [assumed]): level 0 standard issue → create a **subtask** (project's subtask type; none available → reject). Level 1 epic → create a **standard child** with `parent` set, labelled explicitly before submission. Level −1 subtask → reject (subtasks cannot have children). Missing or unexpected level (e.g. custom higher levels) → reject with explanation.
- Aliases: `alias` refuses names equal to an accessible project key. If a project with an alias's name appears later, the project key wins and a warning is shown.
- Inbox: validated on use; invalid inbox → error naming it, not picker fallback.

### 4.5 Mutation lifecycle [decided; resolved per review R1–R3]
Every write is an **operation** with an ID, recorded in the action log (§6.7) before anything is sent.

| State | Meaning | Allowed recovery |
|---|---|---|
| `sent` | Logged and transmitted; awaiting response | — (transient) |
| `rejected` | Jira definitively refused (4xx validation/permission) — nothing changed | Correct input and resubmit (new operation) |
| `unknown` | Outcome cannot be established (timeout/connection loss after send, crash) | Reconcile (§6.5) before any resubmission |
| `acked` | Jira acknowledged (issue key / 204 returned); details not yet retrieved | Retry **retrieval only** — never resubmit |
| `confirmed` | Acknowledged and resulting issue state retrieved | — |
| `acked-inaccessible` | Acknowledged, but the issue can't be read (permission/visibility) | Show key/link and explain; no resubmit |
| `observed` | Reconciliation found the issue in the expected state but cannot prove this operation caused it (transitions only) | Treat as current state; marked `≈` |
| `abandoned` | User explicitly closed an `unknown` op after reviewing candidates | — |

Flow:
1. Validate input and resolve destination (§4.4).
2. Append `sent` to the action log (flushed and fsynced), register the pending op in the store (`◌`).
3. Adapter performs the write.
4. Response with key / success → append `acked` (with key) immediately; the key survives every later failure. Then retrieve the issue → `confirmed` (store updated, board/console repaint) or remain `acked` / `acked-inaccessible`.
5. Definite rejection → `rejected`, input preserved. No response / ambiguous → `unknown` → reconciliation.
Standalone CLI uses the same executor and store with no subscribers; it prints the result and exits with the state-specific exit code (§4.7).

### 4.6 External changes and refresh [decided; resolved per review R5–R6]
- TUI start: render from the identity's snapshot cache (marked `stale`), then refresh in the background; identity check in parallel (§6.3).
- Background refresh every 60 s while running (configurable; backoff on errors and `429`, honour `Retry-After`). `refresh` command/key for immediate refresh.
- After any jbench mutation the affected issue is re-read.
- Writes from another process or Jira web appear on the next refresh. No cross-process live sync. On start, both CLI and TUI read the action log for this identity and surface unresolved operations (§6.7).
- **Collections**: each refresh is one collection run (all pages of the board's JQL). It is `complete` only when pagination terminates normally; results are de-duplicated by issue ID. A complete run replaces the board set. A `partial` run (any page failed) only upserts what it received, removes nothing, and the header shows `partial`; the "synced" timestamp advances only on complete runs.
- **Ordering**: every store record keeps the start time of the request that produced it and Jira's `updated` timestamp. Incoming data for an issue is applied only if its request started after that issue's last local acknowledgement **and** its `updated` is not older than the stored one. Issues acknowledged by jbench in the last 10 minutes are kept even if a complete search run omits them (index lag), then re-read directly once before removal.
- Stale-data conflicts: a transition Jira rejects because the issue changed → `rejected` "changed in Jira", issue re-read, picker offered again.

### 4.7 Scripting contract [decided; resolved per review R15]
- Non-interactive mode when stdin or stdout is not a TTY, or with `--no-input`. Never prompts in non-interactive mode; anything that would prompt exits with code 3.
- stdout carries only result data; diagnostics go to stderr. With `--json`, results are a JSON object/array on stdout and errors a JSON object on stderr: `{"error": {"code": 10, "category": "unknown_outcome", "message": "...", "op": "...", "candidates": [...]}}`.
- Write commands with `--json` return `{op, state, key, url, project, assignee}`.
- Stable exit codes (public contract):

| Code | Category |
|---|---|
| 0 | success (`confirmed`, or read completed) |
| 1 | unexpected internal error |
| 2 | usage error |
| 3 | input required / ambiguous / unsupported field (nothing sent) |
| 4 | authentication failure, identity mismatch or destination-trust failure |
| 5 | permission denied |
| 6 | not found |
| 7 | conflict — changed in Jira |
| 8 | rejected by Jira validation |
| 9 | partial result (output incomplete) |
| 10 | outcome unknown — **do not blindly retry**; run `jbench reconcile OP` |
| 11 | network unavailable before send — safe to retry |
| 12 | acknowledged but details unavailable (`acked`/`acked-inaccessible`) — do not resubmit |
| 130 | interrupted by the user (Ctrl-C / SIGINT); with `--json` the stderr error has category `cancelled` — conventional 128 + signal |
| 141 | stdout reader went away (broken pipe, e.g. `\| head`); nothing more is written — conventional 128 + SIGPIPE, best-effort (Windows reports it as `EINVAL`) |

---

## 5. Hyperlinks and output

### 5.1 Resolver [decided]
One module maps entities to browser URLs using the **site URL** (`https://<name>.atlassian.net`) from verified configuration, never the API base (`https://api.atlassian.com/ex/jira/{cloudId}` for scoped tokens).
- Issue (key or title): `{site}/browse/{KEY}`.
- Project (key or name): `{site}/browse/{PROJECTKEY}` — **provisional** [assumed redirect to the project]; links are rendered but the route is recorded as assumed in the verification register and AC2's project-link part is "verified synthetic only" until checked live.
- Parent, subtask, epic, linked issues: issue URL by key.
- A URL is produced only when the key validates (`^[A-Z][A-Z0-9_]+-\d+$` / project key pattern), the site is configured, and the entity came from a Jira response for this identity (so the user could at least see it). Otherwise plain text. Link activation does not imply the user can open the page; Jira enforces access.

### 5.2 Renderer
- Standalone human output to a TTY: OSC 8 when supported. Detection: TTY + not `TERM=dumb` + known-supporting `TERM_PROGRAM`/env, overridable via `--links=auto|always|never` (precedence: flag > `JBENCH_LINKS` > config > auto; `always` is the only way escapes reach non-TTY output). Inside tmux/screen default `never` unless overridden [builder may refine after manual matrix].
- Plain fallback: show the key/name; `show`/`open` give the URL.
- `--json` / `--csv` and non-TTY stdout: never any escape sequences; JSON includes a `url` field per entity.
- TUI: link regions with click actions (§3.5); keyboard paths per §3.5.

### 5.3 Untrusted content invariant [decided; resolved per review R12]
- All Jira-sourced text (summaries, names, status names, error messages) is stripped of C0/C1 control characters (incl. ESC, BEL, CR) and bidi override/isolate characters.
- Jira text is **only** rendered through literal-text APIs (e.g. `rich.text.Text` / Textual `Content` constructed from plain strings, never markup parsing). Formatting and link actions are attached by jbench to spans afterward.
- Click actions use application-owned action names with validated arguments only (issue/project key matching the validators). No Jira text is ever placed inside markup or action strings.
- URLs are built only by the resolver; Jira-provided URLs are never emitted as links in MVP.
- Test corpus: control/bidi characters, Rich/Textual markup lookalikes (`[bold]`, `[@click=…]`, `[link=…]`), malformed markup, OSC/CSI sequences, nested link-like text.

---

## 6. Architecture

### 6.1 Shape: modular monolith, one Python package
```
jbench/
  cli/        Click definitions → CommandRequest; TtyUi; renderers (human/OSC8, json, csv)
  tui/        Textual app: board, console, overlays; TuiUi; subscribes to store
  executor.py CommandRequest → services → Result
  services/   capture, workload, transitions, context, projects, reconcile
  store.py    in-memory state: confirmed issues, operations, collection status, events
  actionlog.py append-only action log + recovery scan
  jira/       adapter protocol + rest (httpx async) + fake (tests/dev)
  links.py    URL resolver + sanitizer
  config.py   settings, preferences, identity, paths (platformdirs), secrets (keyring)
  cache.py    snapshot cache read/write
```
The adapter protocol has exactly two implementations (REST, fake), justified by testing. No Data Center abstractions until a concrete incompatibility requires them.

### 6.2 Async/state model
- asyncio throughout; `httpx.AsyncClient` with concurrency cap (e.g. 4). Standalone CLI: `asyncio.run`. TUI: Textual async workers on the app loop.
- Store is the single in-process source of truth for display; emits change events consumed by Textual (message posting). Merge rules per §4.6.
- Per-issue write serialization within a process. Across processes, the action log is the shared record (§6.7).

### 6.3 Identity, data ownership and isolation [decided; resolved per review R4]
- **Identity** = (`cloudId`, Atlassian `accountId`), obtained during init from `_edge/tenant_info` and `GET /myself`. Config stores site host, cloudId, accountId, display name.
- All sensitive local storage is scoped by identity: keychain item `jbench` / `{cloudId}:{accountId}`; cache, history and action log under `<dir>/{cloudId}-{accountId}/`. A different account on the same site never sees another account's files.
- **Staged reconfiguration**: re-running `init` collects and verifies new settings in memory; the token is stored and config committed only after identity verification succeeds. Changing identity never reuses the old identity's cache/history/log.
- **Startup**: the cache for the configured identity may be rendered immediately (same OS user, 0600, same account). A background `GET /myself` runs at every TUI start and before the first write of every CLI invocation. If the token resolves to a different accountId (e.g. a changed env var), jbench clears displayed data, stops refresh and writes, and exits/blocks with code 4 "token belongs to a different account — run `jbench init`".
- Auth expiry (401): mark state stale, stop background refresh, actionable message; preserve all input and unresolved operations.

| Data | Owner | Location |
|---|---|---|
| Issues, statuses, projects, transitions | Jira | Fetched; snapshot cached per identity |
| Pins, aliases, recents, capture policy, inbox, column mapping, theme, layout | User | Config dir `config.toml` (non-secret) |
| Snapshot cache | jbench (derived) | Cache dir per identity, 0600, `cache clear`, `cache.enabled` |
| Console history | User | Data dir per identity, 0600, `history clear` |
| Action log | User | Data dir per identity, 0600 (§6.7) |
| Credentials | User | OS keychain (default) or `JBENCH_API_TOKEN` env var — never files |

Paths via `platformdirs`. MVP: one configured site/identity per config; files are identity-keyed so profiles can be added later without migration.

### 6.4 Site capabilities
Discovered at init and refreshed by `doctor`, cached per identity: token type (classic/scoped), API base, create-properties support (§6.5), Done-window JQL field support (§3.1). Never assumed silently; unknown capabilities fall back to the safer behaviour.

### 6.5 Reconciliation [decided; resolved per review R1, R7]

**Creates.** Identity is established by correlation, never by summary match alone.
- Every create request includes an entity property `jbench.op = {"op": "<operation id>"}` in the create payload [decided: marker acceptable; support **assumed**, §7]. If Jira rejects the payload because of `properties`, that is a definite rejection (nothing created): the capability is recorded as unsupported and the create is resent without it as a new operation.
- After `unknown`: search candidates with JQL `project = X AND creator = currentUser() AND created >= "<sent − 2m>" ORDER BY created DESC`, excluding keys already linked to other operations in the action log; filter client-side by exact summary (and parent). Poll a few times over ~30 s for index lag.
- For each candidate: `GET /issue/{key}/properties/jbench.op`. Equal op ID → `acked` with that key (exact). Different op ID → not ours.
- Without property support, or if no candidate carries the marker: candidates are **shown, never auto-confirmed**. Interactive: user picks "this is it" (→ `acked`, logged as user-confirmed), "none of these — create again" (→ old op `abandoned`, new operation), or "decide later" (stays `unknown`). Non-interactive: exit 10 with candidates in JSON.
- Before any new create whose project+summary(+parent) equals an unresolved `unknown` op of this identity, jbench warns and requires explicit confirmation (non-interactive: exit 10 unless `--new-despite-unknown OP`).

**Transitions.** The log records issue key, from-status, transition ID, expected to-status.
- After `unknown`: re-read the issue and its available transitions.
  - Status = expected → `observed` (`≈`): shown as current state, never claimed as this operation's proven success.
  - Status = from-status → still `unknown`; the user may explicitly resubmit (transition re-offered from fresh data).
  - Anything else → `observed` current state; picker re-offered from fresh data.
- Never auto-retry any write.

### 6.6 Required fields [decided; resolved per review R10]
MVP field support (from createmeta / transition field `schema`):

| Supported | Input | Serialization |
|---|---|---|
| string, textarea | text (textarea → single ADF paragraph) | value / ADF doc |
| number | numeric | number |
| date, datetime | ISO input with validation | ISO string |
| option (single select), priority, resolution | pick from `allowedValues` | `{id}` |
| array of option, components, versions | multi-pick from `allowedValues` | `[{id}]` |
| labels | free tags | `[string]` |

- Anything else (user pickers, cascading selects, rich editors, app-provided fields, fields without `allowedValues` where needed) → **unsupported**: nothing sent (or the attempt is `rejected`), entered values preserved, message names the field(s), offers "Open project in Jira". Non-interactive exit 3.
- Multiple missing fields are collected in one dialog.
- Incomplete createmeta: a `rejected` create whose error names further required fields triggers one more prompt round for those fields. Loop guard: if Jira rejects again naming a field already supplied, stop prompting and show Jira's message verbatim (sanitized).

### 6.7 Action log [decided]
Purpose: a human-readable record of every Jira write and identity event, and the durable journal that makes recovery after crashes possible.
- Scope: all writes (create, transition, property write) and auth/identity events (init verify, identity mismatch, 401). Reads are not logged.
- Format: one `key=value` line per event, append-only, UTF-8, values quoted and sanitized (§5.3), no secrets ever:
  ```
  2026-12-13T17:02:11Z op=01JF7Q8M action=create state=sent project=DEMO type=Task parent=- assignee=me summary="Draft rollback steps"
  2026-12-13T17:02:12Z op=01JF7Q8M action=create state=acked key=DEMO-146
  2026-12-13T17:02:12Z op=01JF7Q8M action=create state=confirmed key=DEMO-146
  2026-12-13T17:05:40Z op=01JF7R2C action=transition state=sent key=OPS-79 from="In Progress" transition=31 to=Done
  2026-12-13T17:05:50Z op=01JF7R2C action=transition state=unknown reason=timeout
  ```
- Durability: the `sent` line is flushed and fsynced **before** the request is sent; later states are appended as they happen. Concurrent processes append whole lines (O_APPEND on POSIX; file lock on Windows) [builder].
- Recovery scan: on every start (CLI and TUI) and before writes, operations whose last state is `sent` or `unknown` are treated as `unknown` and surfaced (TUI console notice + `?` items; CLI stderr warning before write commands). `jbench log pending` lists them; `jbench reconcile OP` runs §6.5.
- Viewing: `jbench log` (recent lines, filterable). Location shown by `doctor`. File mode 0600, per identity (§6.3).
- Retention: 90 days by default (configurable); pruned on start by atomic rewrite. Operations not in a terminal state are never pruned. `log clear` refuses while unresolved operations exist unless `--force`.
- Contains task summaries (needed for recovery and readability); documented as sensitive local data. Always on in MVP (it underpins the no-duplicate guarantee).

### 6.8 Workflow mapping
- Default column = Jira `statusCategory` — exists for every status, so nothing is unplaceable.
- Optional per-project mapping of statuses to columns, config-file editable; no mapping UI in MVP (accepted deferral; `init` explains the default and where to edit).
- Card shows the real status name when it differs from the column; `⚠` only when a user mapping lacks a status and the category fallback was used.

---

## 7. Integration constraints (Jira Cloud)

### 7.1 Verification register
`docs/verification-register.md` is the single list of external facts the design relies on, each with a status: **documented** (official docs), **community** (community/bug reports), **assumed**, **verified-synthetic** (behaviour of jbench against fixtures), **verified-live** (against an approved live site), **unsupported/deferred**. Release notes and the support matrix may only claim what is `verified-live` (or clearly label the rest). Mocked tests prove jbench's handling of a representation, not that Jira produces it.

Initial entries:

| Fact | Status | Source |
|---|---|---|
| Every issue belongs to exactly one project; no native inbox | community | [link](https://community.atlassian.com/forums/Jira-questions/Is-it-possible-to-create-an-Issue-without-a-project/qaq-p/1195625) |
| Search `/rest/api/3/search/jql`, `nextPageToken`, no total; legacy `/search` removed | documented | [KB](https://confluence.atlassian.com/jirakb/run-jql-search-query-using-jira-cloud-rest-api-1289424308.html), [bug](https://jira.atlassian.com/browse/JRACLOUD-94632) |
| Classic API token: Basic auth against site URL | documented | [docs](https://support.atlassian.com/atlassian-account/docs/manage-api-tokens-for-your-atlassian-account/) |
| Scoped API token: Basic auth only via `api.atlassian.com/ex/jira/{cloudId}` | documented + community | same |
| `{site}/_edge/tenant_info` returns cloudId unauthenticated | community | — |
| `serverInfo` readable unauthenticated, `baseUrl` = site | assumed | — |
| OAuth 3LO requires client secret; no Cloud PKCE | documented | [docs](https://developer.atlassian.com/cloud/jira/platform/oauth-2-3lo-apps/), [ECO-283](https://jira.atlassian.com/browse/ECO-283) |
| Createmeta `/issue/createmeta/{project}/issuetypes[/{id}]` with `schema`/`allowedValues`; may be incomplete | documented + community | [report](https://community.developer.atlassian.com/t/jira-rest-api-no-reliable-way-to-discover-all-fields-available-for-issue-creation/104296) |
| Create payload accepts `properties` (entity properties) | assumed | — |
| Issue entity property readable via `/issue/{key}/properties/{key}` | assumed | — |
| JQL `creator`, `statusCategoryChangedDate` fields | assumed | — |
| Issue type `hierarchyLevel` (−1 subtask, 0 standard, 1 epic); epic child via `parent` | assumed | — |
| Assignee: omitted → project default; explicit null → unassigned if allowed | assumed | — |
| Transitions listable per issue with required fields | assumed | — |
| `/browse/{PROJECTKEY}` reaches the project | assumed | — |
| Rate limiting via `429` + `Retry-After` | assumed | — |
| Bulk move across projects | documented; deferred | [reference](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issue-bulk-operations/) |
| Data Center | unsupported/deferred | — |

Required scopes for scoped tokens: read issues/projects/users/issue properties, write issues/issue properties, read/write transitions. Exact scope names [builder: derive from the endpoint reference; `assumed` until verified live].

---

## 8. Onboarding and distribution

### 8.1 `jbench init` [decided; hardened per review R4, R13, R14]
1. Deployment: Jira Cloud (only supported option in MVP; Data Center shown as "not yet supported").
2. Site URL, normalised to `https://<host>` (`http://` → usage error). **Destination trust before any credential is sent**: host must match `^[a-z0-9][a-z0-9-]*\.atlassian\.net$`; any other host is refused. (`--allow-host` for other hosts is deferred from MVP [decided by product owner 2026-12-14]: such hosts cannot pass the preflight or receive links; supporting them needs a separate trust design. Custom-domain, proxied and Data Center sites are unsupported.) Unauthenticated preflight: `GET {site}/_edge/tenant_info` must return a valid UUID cloudId and `serverInfo.baseUrl` host must equal the site host. Cloud and account IDs are validated before use in paths or URLs.
3. Auth: email + API token; classic or scoped. Authenticated requests are sent **only** to the site origin (classic) or `https://api.atlassian.com/ex/jira/{cloudId}` (scoped), with redirects disabled on the authenticated client — any redirect is an error, credentials are never forwarded.
4. Token storage: OS keychain (default) or env var `JBENCH_API_TOKEN` (for CI/runtime injection). Token commands are **not supported in MVP**. Token input hidden, never echoed, logged or added to history. The token is held in memory until step 5 succeeds.
5. Verify: `GET /myself` (accountId, display name shown back), capability probe (search/jql, createmeta for one discovered project, create-properties support is only learned on first create — read-only probes only). Then commit config + keychain (staged, §6.3). Logged as an identity event.
6. Optional: discover relevant projects (`assignee = currentUser() OR creator = currentUser()`, recent) and offer pins/aliases; optional inbox project (create permission verified via createmeta); explain default workflow mapping; optional `jb` shorthand. (Note, 2026-12-23: `jb` was dropped by the maintainer; see `docs/superpowers/specs/2026-12-23-jbench-slice-4c-design.md`.)
7. Optional import from jira-cli config (`~/.config/.jira/.config.yml` or `JIRA_CONFIG_FILE`): **only** server URL (subject to step 2 trust checks), login and auth type. No token, no executable settings are imported or referenced; the user enters the token or sets the env var.
- No default project at any step. Non-interactive: `jbench init --site URL --email E --token-env JBENCH_API_TOKEN [--scoped] --yes`. `jbench doctor` reports config, identity, connectivity, auth, keychain, capabilities, link support, file locations (never secrets).

### 8.2 Packaging
- Python ≥ 3.12 [builder may pick floor], `uv` for development. Distribution: PyPI (`uv tool install jbench` / `pipx install jbench`), Homebrew formula. Standalone binaries not in MVP.
- Platforms: macOS and Linux tested in CI; Windows CI for CLI, TUI best-effort until manually verified. Support matrix lists only verified rows (§7.1).
- License: MIT.

### 8.3 `jb` shorthand [decided; bounded per review R21] — dropped 2026-12-23

**Dropped 2026-12-23 by the maintainer; never implemented. Kept as history.** See `docs/superpowers/specs/2026-12-23-jbench-slice-4c-design.md`.
- Opt-in only (`init` offer or `jbench shell install [--shell zsh|bash|fish|pwsh]`). Target shell explicit (defaults to `$SHELL`, confirmed with the user).
- Detection: `command -v jb` / `type jb` via `<shell> -ic` (zsh/bash), `type -q` (fish), `Get-Command` (PowerShell). **Boundary (documented)**: detects executables on PATH and aliases/functions/builtins defined by startup files; cannot see aliases defined only in an already-running session — the installer asks the user to confirm `jb` is unused in their open sessions. Conflict or low confidence → skip, offer an alternative name.
- Install: shows the exact block and target file, asks for confirmation, backs up the file, writes a marked block (`# >>> jbench >>>` … `# <<< jbench <<<`); idempotent.
- Uninstall: removes the block; if the block content differs from what jbench wrote (hash stored in config), refuses unless `--force` after showing the diff.
- Docs always use `jbench`.

### 8.4 Public hygiene
Synthetic examples only (`example.atlassian.net`, `DEMO`, `OPS`, `WEB`). No personal/org data in code, fixtures, docs or output examples. README, auth, troubleshooting, CONTRIBUTING, SECURITY docs.

---

## 9. Reliability, security, performance

- Least privilege: scoped tokens recommended and documented.
- Secrets: never in config, action log, logs, history, cache, error messages, test fixtures or agent prompts. Debug HTTP logging redacts `Authorization`.
- Jira content is untrusted (§5.3).
- Rate limits: shared client, concurrency cap, `Retry-After`; background refresh backs off.
- Permission errors surfaced with the project/operation named.
- Cache: displayed issue fields only; per identity; `cache.enabled`; `cache clear`.
- No telemetry.

Local responsiveness targets [resolved per review R22] — fake adapter, no remote latency promises:

| Metric | Target (dataset M) |
|---|---|
| Keystroke echo in console / selection move | ≤ 50 ms p95 |
| TUI first frame from cache, cold process | ≤ 1.5 s p95 |
| Store change → board repaint | ≤ 100 ms p95 |
| `jbench --help`, cold process | ≤ 500 ms p95 |
| `jbench list` (fake adapter, cold process) | ≤ 1.0 s p95 |

- Datasets: S = 10 issues / 3 projects; M = 200 issues / 30 projects; L = 2,000 issues / 300 projects (L measured and must stay usable; no target).
- Protocol: GitHub-hosted macOS and Linux runners, 120×40, 3 warm-ups + 20 runs, p95 reported. Interaction timings measured in-process from input event to the app's next completed refresh (Pilot); CLI timings by wall clock of the process. Application time is distinguished from terminal rendering time, which is not measured automatically.
- CI reports as warnings until baselines are stable [builder].

---

## 10. MVP slices and acceptance

Each slice is a vertical, demonstrable increment. Split workspace, command parity and direct hyperlinks are core, not polish. The plan carries a requirements-to-acceptance traceability table covering every CLAUDE.md requirement, marking accepted deferrals explicitly (review R24).

**Slice 0 — Command engine proof of concept (mocked)**: §4.1 PoC. Exit: all PoC cases pass; approach confirmed or fallback chosen.

**Slice 1 — Init + read-only cross-project CLI**
`init` (trust checks, staged identity), `doctor`, `list` (assigned; `--created` via `creator`), `projects`, `search`, `show`, `open`; resolver/renderer/sanitizer; human/JSON/CSV; scripting contract; keychain/env; identity-scoped cache; action log module with identity events; `LICENSE` (MIT); verification register.
- AC1: Fresh install + init on a Cloud site without choosing any default project; no jira-cli/acli needed. Non-`atlassian.net` host refused before any request; a redirect during authenticated preflight is an error and no credential is forwarded (synthetic server).
- AC2: `jbench list` with 5 issues across 3 projects: every issue key, title and project key/name is an OSC 8 link with the resolver's URL (automated, synthetic); real-terminal click-through recorded in the manual matrix; project-link destination remains `assumed` until verified live. `--json`/`--csv`/piped output contain no ESC bytes.
- AC3: A second synthetic site/identity config works with no code change; two accounts on the same host with disjoint data never see each other's cache, history or log; token for a different account → exit 4 and no cached data shown after detection.

**Slice 2 — Split workspace on the same engine**
Board (post-it + compact, grouping rule §3.1), console with executor dispatch, completion, history, modes/resize/collapse, links via click/`o`/preview list, context menu, background refresh with collection/ordering rules, stale/partial indicators, semantic colour roles + theme override.
- AC4: `list` in console ≡ `jbench list` (same `Result`; snapshot compared).
- AC5: Switch split → board-only → console-only → split without losing input text, history, selection, scroll or collapsed lanes.
- AC6: Shortcuts never fire while typing in the console.
- AC6a: Reordered responses (old refresh finishing after a confirmed write) never regress the issue; a partial refresh removes nothing and shows `partial`.
- AC6b: Every reference class (issue, project, parent, epic, subtask/child, linked issue) is reachable by keyboard only.

**Slice 3 — Capture**
`add`, `sub` (subtask / epic child), `context`, picker, inbox, inline editors, destination resolution, assignee modes, required fields (§6.6), operation lifecycle, reconciliation with marker, action log recovery, `log`/`reconcile`, command echo.
- AC7: `context DEMO`; `add "X"` → `◌` then card in DEMO lane after confirmation; browsing OPS does not change destination; `n` in OPS creates in OPS; `N` on DEMO-123 creates a subtask; `N` on an epic shows "Task under epic" before submission. Assignee: `me` default; rejection offers `default`/`none`; project default assignee → card placed by actual assignee.
- AC8: Missing required single-select and text fields → one dialog for both, summary preserved; unsupported field → values preserved, field named, Jira path offered; repeated rejection stops after the loop guard. Permission error → visible, input preserved.
- AC9: Uncertain create cases (fake adapter): (a) server-side created, marker present → exact match, no duplicate; (b) pre-existing issue with identical summary from 30 s earlier → not confirmed (different/no marker); (c) marker unsupported, multiple candidates → shown, user decides; (d) nothing created → stays `unknown`, explicit "create again" required; (e) process killed after `sent` → next start surfaces the op; (f) acknowledged create followed by failed retrieval → `acked`, no resubmit offered.

**Slice 4 — Transitions + project selection improvements + `jb`** (the `jb` shorthand, `shell install/uninstall` and AC11 were dropped 2026-12-23; see `docs/superpowers/specs/2026-12-23-jbench-slice-4c-design.md`)
`status`/`done`, transition picker with required fields, transition reconciliation, pins/aliases/recents ranking, `shell install/uninstall`. (Note, 2026-12-23: the `jb` shorthand and `shell install/uninstall` were dropped by the maintainer and slice 4c fixed the board's draft handling instead; see `docs/superpowers/specs/2026-12-23-jbench-slice-4c-design.md`.)
- AC10: Only Jira-available transitions offered; invalid target → error listing valid ones; changed-in-Jira → rejected, refresh, re-offer; uncertain transition → `observed` or `unknown` per §6.5, never auto-retried.
- AC11 (**dropped** 2026-12-23 — the maintainer dropped the `jb` shorthand; see `docs/superpowers/specs/2026-12-23-jbench-slice-4c-design.md`): An existing `jb` executable, or an alias/function defined in startup files, is left untouched and an alternative is offered; install shows the change first; install/uninstall idempotent; modified block not removed without `--force`. (Session-only aliases are outside detection; documented.)

Deferred: drag/drop, project move/re-file, offline drafts, personal focus, Data Center, workflow-mapping UI, token commands, profiles, standalone binaries.

---

## 11. Test strategy

- **Unit** (pytest): resolver; sanitizer + markup corpus (§5.3); destination resolution incl. no-fall-through, aliases, hierarchy levels; assignee modes; transition selection; reconciliation (marker, no marker, pre-existing duplicates, concurrent identical creates); store merge ordering and collection completeness; action log write/scan/prune; identity scoping; field serialization.
- **Adapter contract**: behavioural guarantees, not just shapes — pagination incl. failure mid-way, delayed search visibility, ambiguous outcomes (response lost after server-side effect), 401/403/404/429/5xx, redirects. REST adapter tested against synthetic fixtures shaped from Atlassian docs via `respx`; the fake adapter is controllable (latency, reordering, failure injection) and passes the same suite. Each contract item references its verification-register entry.
- **CLI**: Click/executor tests; golden outputs (OSC 8 on/off, JSON/CSV); no `\x1b` in structured/piped output; exit codes and stdout/stderr separation per §4.7; non-interactive never blocks on input.
- **TUI**: Textual Pilot interaction tests (focus layers, shortcut isolation, inline capture, context menu, failure/recovery flows, mode switching state preservation, keyboard link reach) at fixed sizes 120×40, 100×24, 80×24, 60×15 asserting widget state and rendered text (no screenshot-comparison library — product owner decision 2026-12-14); visual review is a human gate.
- **Onboarding/security**: init with fake HTTP — classic vs scoped, bad token, non-atlassian host, redirect during auth, wrong-account token, staged reconfiguration aborted midway, keychain unavailable, non-interactive, jira-cli import (synthetic config, no token/exec import), `jb` detection with fake shells (dropped 2026-12-23 with the `jb` shorthand; see `docs/superpowers/specs/2026-12-23-jbench-slice-4c-design.md`).
- **Crash recovery**: kill between `sent` and response; restart surfaces op; reconcile.
- **Performance**: §9 protocol on datasets S/M/L.
- **No live Jira calls** in development or automated tests until a target and operations are explicitly approved.
- **Manual matrix** (`docs/support-matrix.md`): OSC 8 and mouse in iTerm2, Terminal.app, WezTerm, kitty, Ghostty, GNOME Terminal, Windows Terminal; inside tmux; shells zsh, bash, fish, PowerShell for `jb` (the `jb` shell matrix was dropped 2026-12-23; see `docs/superpowers/specs/2026-12-23-jbench-slice-4c-design.md`).

---

## 12. Risks

| Risk | Mitigation |
|---|---|
| Python cold start makes `list` feel slow | Lazy imports; `list` target measured from slice 1; revisit packaging if missed |
| Entity-property marker unsupported on create | Detected as definite rejection → capability off → user-confirmed candidates (never auto-confirm) |
| Search index lag hides new issues | Recent-ack retention; reconciliation polling; direct reads |
| createmeta incomplete / exotic required fields | One extra prompt round, loop guard, explicit unsupported outcome |
| Many central Jira behaviours only `assumed` (no sandbox) | Verification register; support claims limited to verified items; live verification once a sandbox is approved |
| Click cannot be confined to parsing in the TUI | Slice 0 PoC; argparse fallback with the same executor |
| Scoped-token scope names / gateway behaviour change | Contract tests + `doctor` probe; classic token fallback documented |
| Terminal mouse/OSC 8 inconsistencies | Keyboard paths always work; `--links` override; manual matrix |
| Action log contains task summaries | Per-identity, 0600, retention, `log clear`, documented |

---

## 13. Process

- OpenSpec: after approval, `openspec init --tools claude`; create change `jbench-mvp` whose proposal/specs capture the behavioural requirements and link this document as the design (no duplicated design content).
- Independent cross-family adversarial review: performed by the human operator with an external model using `2026-12-13-jbench-review-package.md` (built from revision 1). Findings: `jbench-design-review.md`. Disposition in §14. A re-review of revision 2 is at the operator's discretion.
- License: MIT.
- Live Jira verification: no sandbox site for now; no live Jira calls of any kind during development until a target and operations are explicitly approved. Assumed facts tracked in §7.1.

---

## 14. Review disposition (revision 1 → 2)

All 25 findings accepted; none rejected.

| ID | Sev | Resolution |
|---|---|---|
| R1 | BLOCKER | Entity-property correlation marker; summary match yields candidates only; user confirmation fallback (§6.5, AC9) |
| R2 | BLOCKER | Durable action log written before send; recovery scan on every start (§6.7, §4.5) |
| R3 | BLOCKER | Separate operation states incl. `acked` and `acked-inaccessible`; key persisted immediately (§4.5, AC9f) |
| R4 | BLOCKER | Identity = cloudId+accountId scoping; staged init; mismatch detection (§6.3, AC3) |
| R5 | MAJOR | Request-start + `updated` ordering rule; recent-ack retention (§4.6, AC6a) |
| R6 | MAJOR | Collection runs complete/partial; partial removes nothing (§4.6, AC6a) |
| R7 | MAJOR | Transition reconciliation with `observed` state (§6.5, AC10) |
| R8 | MAJOR | Assignee modes me/default/none; placement by actual assignee (§3.6, AC7) |
| R9 | MAJOR | Assigned = `assignee`, created = `creator`; independent identities (§3.6, §6.5, §8.1) |
| R10 | MAJOR | Field-support matrix, unsupported outcome, loop guard (§6.6, AC8) |
| R11 | MAJOR | Parse/execute/prompt/render split; Ui port; slice 0 PoC (§4.1) |
| R12 | MAJOR | Literal-text rendering invariant; app-owned actions; markup corpus (§5.3) |
| R13 | MAJOR | Host allowlist, unauthenticated preflight, no redirects with credentials (§8.1, AC1) |
| R14 | MAJOR | Token commands removed from MVP; jira-cli import excludes tokens/executables (§8.1) |
| R15 | MAJOR | Scripting contract with exit codes and stdout/stderr rules (§4.7) |
| R16 | MAJOR | Validated destination IDs; no fall-through; alias/inbox/type rules (§4.4) |
| R17 | MINOR | Preview reference list + `open REF` (§3.5, AC6b) |
| R18 | MINOR | Project links provisional, tracked as assumed (§5.1, AC2) |
| R19 | MINOR | Compact grouping only within same lane+column (§3.1) |
| R20 | MINOR | Done window = entered Done category in last 7 days, fallback recorded (§3.1) |
| R21 | MINOR | Detection boundary documented; preview + confirm; modified-block protection (§8.3, AC11) |
| R22 | MINOR | Datasets, protocol, separate `list` target (§9) |
| R23 | OBS | Behavioural contract suite; no DC abstractions (§6.1, §11) |
| R24 | OBS | Traceability table in plan; mouse status path via context menu; workflow-mapping UI deferral explicit (§3.5, §6.8, §10) |
| R25 | OBS | Verification register governs support claims (§7.1) |
