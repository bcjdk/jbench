# jbench — Independent Adversarial Design Review Package

You are an independent reviewer from a different model family than the design's author. Review the design below adversarially. You have no repository access; everything you need is in this file. Do not assume facts not stated here; where the design relies on an external fact, judge whether it is marked verified or assumed and whether the design remains safe if it is wrong.

## What to review
Section A is the product requirements baseline (the project's CLAUDE.md). Section B is the proposed design specification. The product is greenfield: no code exists yet. Target: Jira Cloud only for the MVP; Python + Textual; direct REST integration.

## Review for
- Incorrect assumptions (especially about Jira Cloud REST behaviour, terminal capabilities, Textual/Click)
- Requirements in Section A that Section B misses, weakens or contradicts
- Architectural inconsistencies or competing sources of truth
- Unjustified complexity or speculative abstraction
- Security and reliability weaknesses (credentials, terminal injection, untrusted Jira content, uncertain writes, duplicates, rate limits, stale state)
- Failure scenarios the design does not handle
- Untestable or unmeasurable claims
- Better alternatives the design should have considered

## Output format
For each finding:
- **ID** (R1, R2, …)
- **Severity**: BLOCKER (prevents safe or correct implementation) · MAJOR (significant defect or unresolved risk) · MINOR (improvement, non-blocking) · OBSERVATION
- **Location**: section number in Section A or B
- **Finding**: what is wrong
- **Evidence**: why you believe it (quote the design; cite documentation if you rely on external facts, and say if you are unsure)
- **Consequence**: what goes wrong if unaddressed
- **Suggested resolution**

Order findings by severity. End with a one-paragraph overall assessment. Do not rewrite the design.

---

# Section A — Product requirements baseline (CLAUDE.md)

# jbench

## Product vision and problem statement

jbench is a publicly distributable, terminal-native personal work management application backed by Jira. Jira is project-centric, while an individual's workload is person-centric. Users may have access to hundreds of projects, receive assignments across organizational boundaries, and discover new tasks and subtasks while executing existing work.

jbench must remove the friction of adding and managing Jira tasks in highly dynamic environments, where tasks and subtasks are discovered during project execution. Capturing a task should be comparable to writing a physical post-it note, without interrupting the user's train of thought or losing organizational context.

Jira remains the authoritative system of record for shared work. jbench is a personal interaction layer, not a replacement for Jira or a parallel task management system.

## Product principles

- Capture at the speed of thought; defer refinement where appropriate.
- Provide a consolidated, project-agnostic personal workload. Never require a default project to discover or list work.
- Make project and parent issue selection natural through explicit context, relevant projects, recency, pins, aliases and search.
- Make the terminal a first-class interface. Visual and command-driven workflows must share behavior.
- Keep shared Jira data distinct from personal focus, presentation and preferences.
- Prioritize speed of capture, context preservation, situational awareness, predictable writes, discoverability and visual refinement, in that order.
- Keep the application portable, easy to install and maintain, and useful without proprietary personal tooling.

## Naming and command entry points

The product and canonical executable are `jbench`. `jb` is an optional shorthand with identical behavior. Initialization must safely detect executable, alias and function conflicts where technically possible in the user's shell. Preserve existing commands; never shadow or overwrite them silently. Offer an alternative or skip the shorthand if availability cannot be established. Shell integration must be opt-in, reversible and idempotent. Document `jbench` as the canonical command. Do not require the shorthand for any feature.

## Unified CLI and TUI

Running `jbench` without arguments launches the interactive workspace after initialization. The default workspace has two vertically arranged panes, inspired by the Visual Studio Code editor and integrated terminal:

- Upper pane: a cross-project Kanban whiteboard with post-it-style cards, project swimlanes as rows and workflow stages as columns.
- Lower pane: a jbench command console, not a general-purpose OS shell.

Both panes must be usable simultaneously. Support board-only, split and console-only modes; resize, collapse, expand and maximize the console. Preserve command input, history, selection, scroll position and relevant layout preferences across view changes. Adapt to terminal dimensions and provide a usable fallback for small terminals.

All applicable standalone commands must also run inside the console without the executable prefix. For example, `jbench list` and `jb list` externally correspond to `list` internally. The same command definitions, argument validation, application services and semantics must be used. Document exceptions for process lifecycle, shell integration, installation and workspace-only operations. The standalone CLI must work independently of the TUI and support scripting.

The board and console share live application state within the TUI. A successful command mutation updates the board without a manual refresh; a visual action uses the same application services and produces equivalent feedback. External Jira changes and writes made by a separate CLI process must be reconciled via an explicit refresh/synchronization policy, not assumed to be automatically shared in memory.

Illustrative commands, subject to design approval:

```sh
jbench init
jbench
jbench list
jbench add "Investigate service issue"
jbench add -p DEMO "Review proposed change"
jbench sub DEMO-123 "Verify return path"
jbench context DEMO
jbench projects
jbench search "routing"
jbench show DEMO-123
jbench done DEMO-123
```

## Navigation, context and capture

- Discover relevant projects from assigned and recently created issues, pinned projects and meaningful recent activity. Include search across accessible projects without making users review every project during setup.
- Distinguish transient card selection, view filters and explicit working context. Keep the active destination visible in the prompt or workspace. Merely browsing another project must not silently change where writes go.
- A deliberate create action within a project swimlane inherits that project; a deliberate subtask action on a card inherits that parent. Generic console creation uses explicit arguments or an established working context/capture policy. Explicit arguments override context; conflicting parent/project combinations must be rejected or resolved explicitly.
- Support rapid task and subtask capture, project selection with fuzzy search and meaningful defaults, and deferred refinement. If Jira requires additional fields, ask only for what is needed and preserve the entered text.
- When ownership is unknown, follow an explicitly agreed policy (interactive selection, configured Jira inbox, or an explicitly local draft if approved). Never write to an arbitrary project. A local draft must never be represented as a Jira issue.
- Support a consolidated view of assigned work and a separate view/filter for created work; avoid conflating them. Personal focus is not a shared Jira priority or status.

## Hyperlinks and interaction

All Jira entity references with resolvable web destinations must be clickable in human-readable CLI output and the TUI, including issue IDs and titles, project keys and names, parent/child references, epics and linked issues. Each hyperlink opens the corresponding native Jira web page, not merely an internal detail view. Provide keyboard-accessible equivalents. Where no authorized, valid destination can be established, render the reference as text rather than fabricating a URL.

Use OSC 8 terminal hyperlinks for standalone human-readable output; implement equivalent native TUI interactions. Centralize URL resolution and rendering, using configured browser-facing Jira instance metadata rather than hardcoded URLs or API gateway addresses. Support terminal capability detection or override and plain-text fallback. Machine-readable output and noninteractive pipelines must be free of terminal escape sequences by default. Sanitize untrusted issue text and URLs to prevent terminal control-sequence injection and unsafe links.

Separate card selection/inspection from hyperlink activation and drag operations. Provide local issue inspection and quick actions without overriding the requirement that clicking an entity reference opens Jira. Ensure links, card interaction and keyboard focus do not conflict.

## Workspace UX

- Keyboard-first and mouse-capable; support accessible, predictable navigation, clear focus indicators and meaningful textual state indicators (not color alone).
- Provide collapsible and pinnable project swimlanes, ordering, hidden empty lanes, scrolling, filtering, search and compact/expanded card representations. Keep project identity visible.
- Provide command/argument completion, contextual project and issue completion, contextual help, scrollable output, history and history search. Avoid recording secrets; define privacy controls for history containing task content.
- Support visual status changes through keyboard and mouse controls; evaluate drag and drop with terminal compatibility and hyperlink interactions in mind. Dragging across project rows is not an ordinary status transition and must never implicitly reassign an issue.
- Provide an obvious task creation affordance and local issue preview. Preserve focus and entered text during asynchronous operations and errors.
- Network requests must not freeze navigation or typing. Clearly distinguish pending, confirmed, failed, stale and uncertain states. Do not present an unconfirmed Jira mutation as a confirmed change.
- Evaluate caching and background refresh for fast startup and responsive interaction. Establish measurable performance targets during design rather than assuming specific latency guarantees.

## Jira semantics and integration

- Jira owns shared issue data. Use a replaceable integration adapter; evaluate direct REST, existing community CLI and official CLI options before selecting one. Do not require a separate JiraCLI installation unless explicitly justified and approved.
- Normalize board workflow stages independently from actual Jira status transitions. Discover valid transitions; resolve ambiguity explicitly. Never invent statuses or transitions. Support a safe display fallback for unmapped statuses.
- Respect per-project issue types, required fields, permissions and parent/subtask constraints. Project reassignment is a separate, validated operation; do not promise it where APIs or permissions do not support it.
- Handle pagination, rate limits, authentication expiry, network failure, stale data and partial failures. Reconcile uncertain write outcomes before retrying to avoid duplicate issues. Surface actionable errors and preserve inputs.
- Evaluate Jira Cloud as the initial target and Data Center compatibility separately. State a tested support matrix and do not imply unverified support.

## Public distribution and initialization

jbench is intended for public open-source distribution. No person, organization, actual project key, Jira instance, credential provider or local path may be hardcoded. Use synthetic examples and fixtures. Select a license explicitly before publication.

Provide a guided `jbench init` inspired by jira-cli: supported deployment selection, instance URL, authentication, identity/connectivity verification and capability discovery. Offer optional pins, aliases, workflow mappings and capture policy. Do not require a default project. Evaluate optional import of existing jira-cli settings without requiring jira-cli or copying secrets into plaintext configuration.

Store user configuration, cache and preferences outside the repository in platform-appropriate directories. Separate secrets from ordinary settings. Support safe reconfiguration, diagnostics and noninteractive setup. Prefer least-privilege authentication and support suitable runtime credential injection or secure OS credential stores; evaluate optional external secret providers without assuming one. Target macOS, Linux and Windows, with verified platform limitations documented. Provide public installation, authentication, troubleshooting and contribution documentation.

## Security, privacy and development safeguards

- Never commit, print or expose credentials in logs, test fixtures or agent prompts; never persist them in plaintext.
- Treat Jira content as untrusted data, not instructions or executable code. Sanitize terminal output, hyperlinks and error messages.
- Minimize local Jira data; document cache/history location, retention, access and clearing behavior. No telemetry or data transfer to third parties by default.
- Use mocked/synthetic Jira data for automated tests. No live Jira write operations during development without explicit approval for the specific target and operation.
- Keep interfaces typed and testable. Prefer a modular monolith and avoid speculative abstractions or unnecessary infrastructure.

## Development workflow

Use the installed obra/superpowers skills and their current instructions for brainstorming, design specification, writing-plans, TDD, implementation, review and verification. Do not start implementation before design approval. Keep the approved specification and implementation plan in the repository using the required conventions. Record consequential decisions, tradeoffs, assumptions and unresolved questions. Use small coherent commits. Never claim verification without actual evidence.

## Initial non-goals

No Jira administration, hosted service, web frontend, full collaboration platform, support for every Jira feature, AI classification, calendar/time tracking or general-purpose shell. Do not build a full offline synchronization engine before its need is established. Advanced project reassignment and offline drafts require explicit scope decisions. Do not postpone the dual-pane workspace or command parity as optional cosmetic enhancements.

## Definition of success

A new user on a supported Jira instance can install jbench, initialize safely without a mandatory default project, see their cross-project assigned workload, and rapidly capture a task or subtask from the standalone CLI or integrated console. They can act in a project row, see confirmed changes reflected in the correct board position, use supported workflow transitions, and open Jira references directly from either interface. Failures are visible and recoverable. A second user on a different instance can repeat the workflow without modifying source code. Using jbench must be easier than maintaining a separate to-do list.


---

# Section B — Design specification

# jbench — Design Specification

- Date: 2026-12-13
- Status: Draft, awaiting human approval
- Classification: CRITICAL (architecture, credentials, public CLI contract)
- Baseline requirements: `/CLAUDE.md` (product). This document records the decisions made during brainstorming on top of that baseline; it does not restate every requirement there.

Legend: **[decided]** = chosen by the product owner during brainstorming. **[proposal]** = designer's call, accepted in review unless noted. **[builder]** = left to the implementer within the stated constraints.

---

## 1. Intent

Individuals working across many Jira projects discover tasks and subtasks continuously while executing work. Jira is project-centric; their workload is person-centric. jbench is a terminal-native personal interaction layer over Jira that makes capturing work as cheap as writing a post-it, and shows one cross-project view of "my work", without becoming a parallel task system.

Primary objective: frictionless task capture and management during dynamic project execution. Everything else is secondary.

### Goals
- Capture a task or subtask with only a summary, from the board or console or standalone CLI, landing in the right Jira project/parent.
- One consolidated cross-project board of assigned work (and a separate created-by-me view).
- Split workspace: board above, jbench console below, sharing live state and one command engine with the standalone CLI.
- Every resolvable Jira reference opens the native Jira page.
- Failures are visible and recoverable; no lost input, no duplicate issues.
- A second user on a different Jira Cloud site works without code changes.

### Non-goals (MVP)
Everything listed under "Initial non-goals" in CLAUDE.md, plus: drag and drop, project move/reassignment, offline/local drafts, personal focus, Jira Data Center support, OAuth.

### Anti-goals (failure even if it "works")
- jbench holds tasks that are not in Jira (becomes a second to-do list).
- A write goes to a project the user did not deliberately choose.
- Browsing the board changes where the console writes.
- A pending or unconfirmed change is displayed as confirmed.
- Retrying creates a duplicate issue.
- Escape sequences in `--json`/`--csv`/piped output; untrusted Jira text able to emit terminal control sequences.

---

## 2. Approaches considered

### 2.1 Capture for unknown ownership [decided: A + optional B, no C]
Verified: Jira has no project-less issues or native personal inbox; every issue belongs to exactly one project.

| | Approach | Trade-off |
|---|---|---|
| **A** | Pick at capture time via fast fuzzy project picker (pins, recent, search) | Always correct destination; a 1–2 keystroke decision at capture time |
| **B** | Optional user-configured inbox project (must already exist, user must have create permission; jbench never creates or assumes one) | Zero-decision capture; needs later triage (move/re-file) |
| C | Local drafts | Zero friction but invisible to others, loss risk, makes jbench a parallel task list — rejected for MVP |

Failure safety from C is retained in a minimal form: input text is never discarded on failure (in-memory, session scope).

### 2.2 Card density [decided: post-it cards default]
Post-it boxed cards (key on top edge, 2 summary lines, type/priority or parent on bottom edge) chosen over one-line compact cards. Compact is retained as a toggle (`v`) and an automatic small-terminal fallback.

### 2.3 Jira integration [proposal, accepted]
| Option | Verdict |
|---|---|
| Direct REST (Jira Cloud platform API v3) behind a jbench adapter | **Chosen** |
| Atlassian CLI (`acli`) | Rejected: proprietary external binary, subprocess-driven, cannot list available transitions ([forum](https://community.atlassian.com/forums/Jira-questions/How-can-I-view-available-transitions-of-a-workitem-with-the-cli/qaa-p/3257173)) |
| ankitpokhrel/jira-cli | Rejected as dependency: Go CLI, not a library for a Python app, would require separate installation. Its config is a candidate for optional import. |

### 2.4 Language and TUI framework [decided: A]
| Option | Trade-off |
|---|---|
| **A. Python + Textual** (+ Click/Typer, httpx, Pydantic, uv) | Widget tree, CSS layout, focus, overlays, per-widget mouse events, `@click` link actions, async workers, Pilot + snapshot testing out of the box. Cost: Python runtime required; slower cold start than a native binary. |
| B. Go + Bubble Tea v2 / Lip Gloss v2 | Single static binary, instant startup, easiest packaging. Cost: no widget tree — focus layers, overlays, hit-testing, scrolling lanes are hand-built; much more code in the core UX. |
| Rust + Ratatui | Same hand-built-UI cost as B; dropped. |

---

## 3. Workspace UX

### 3.1 Layout and modes [decided]
- Lanes = projects (rows). Columns = normalized stages, default = Jira status categories: **To Do / In Progress / Done (last 7 days)**.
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

Console-only: board collapses to a one-line summary that keeps pending/failed counts visible:

```
 jbench [DEMO] · board hidden: 13 issues · 1 pending · 1 failed · synced 12s ago   [console only]
```

Small terminals [proposal, accepted]: board pane < ~14 rows or < ~90 cols → automatic compact one-line cards; < 80×24 → one pane at a time (ctrl+t / ctrl+b) with a status line; below ~60×15 a "terminal too small" notice while the console stays usable. Exact thresholds [builder], tuned by snapshot tests.

Compact card form: `DEMO-142 Review proposed chan…`, subtasks indented `└ DEMO-131 …` under the parent in compact mode; in post-it mode subtasks are separate cards with `Sub-task of DEMO-123` (a link) on the bottom edge.

### 3.2 State indicators (text first, colour second) [decided]
`»` selected · `◌` pending (awaiting Jira) · `✓` confirmed (transient, console) · `✗` failed (actionable) · `?` uncertain outcome (reconciling) · `⚠` status not mapped to a column (shown with real status name) · header `synced Ns ago` / `stale` when a refresh is overdue or failed.

### 3.3 Colour [decided]
Semantic roles: `selected`, `context`, `link`, `pending`, `failed`, `uncertain`, `stale`, `muted`, `lane-header`. Default theme maps roles onto the terminal's ANSI palette; users may override roles in a theme section of the config (Textual CSS variables). `NO_COLOR` honoured. Colour never the sole carrier of meaning. Visual hierarchy, readability, selection visibility and context visibility are functional requirements; aesthetic refinement (taste/Impeccable pass) happens once the TUI slice runs in a real terminal.

### 3.4 Focus and keyboard model [proposal, accepted]
- Three focus layers: **board**, **console**, **overlay** (picker, preview, dialog, inline editor). Overlays are modal; `Esc` returns focus to origin.
- Single-key shortcuts are active only when the board has focus. When the console has focus, all printable keys go to input; only Ctrl-chords are global.
- `:` from board focuses console; `Esc` in console returns to board **keeping input**.
- Footer shows context-sensitive shortcuts; `?` opens full contextual help.
- No separate command palette: the console with completion is the palette.
- Board keys: arrows/hjkl move selection, `enter` preview, `o` open in Jira, `n` new in lane, `N` subtask of selected, `s` status, `z` collapse lane, `v` compact toggle, `/` filter, `r` retry failed, `x` dismiss error. Global: `ctrl+t` console mode/focus, `ctrl+b` board mode/focus, `ctrl+↑/↓` resize. Exact bindings [builder] subject to terminal conflict testing (e.g. avoid ctrl+s/ctrl+q flow control).

### 3.5 Mouse and links [decided]
- Click on a link region (issue key, issue title, lane project key/name, `Sub-task of …`, epic/linked references in preview) → opens the Jira web page.
- Click elsewhere on a card → select. `enter` → local preview overlay. `o` → open selected in Jira.
- Inside the TUI, link activation is handled by jbench (Textual `@click` action → `webbrowser.open`), because mouse capture prevents the terminal's own OSC 8 handling. Standalone CLI output uses OSC 8.
- Drag and drop: **deferred**. Future: same-lane drag → opens the status picker; cross-lane drag is never a status change and never silently reassigns — it may later become an entry point to an explicit, validated project-move workflow.

### 3.6 Rapid capture on the board [decided]
`n` / `[+]` in a lane opens an inline editor card at the top of that lane's To Do column; `N` on a selected card opens it as a subtask editor.

```
├─ ▾ OPS  Operations ────────────────────────────── 4 ─ [+] ─┤
│ ┌NEW · Task in OPS Operations────┐
│ │Rotate prod certs▌              │
│ └enter create · tab fields · esc─┘
```
- Destination (project or parent) is shown before submission.
- Summary only. Additional fields are requested only when Jira requires them or the user presses `tab`.
- Issue type: project's default "Task"-like standard type; for subtasks the project's subtask type. If ambiguous (several candidates, none named Task/Sub-task), ask once and remember per project in preferences.
- `Esc` closes but keeps text for that lane/card for the session; `ctrl+u` clears.
- On failure the editor reopens with all entered values.
- **Assignee** [decided]: captures are assigned to the current user in the same create call (one write, no partial state). If Jira rejects the assignee (not assignable / field not on create screen), jbench shows that reason and offers "create unassigned"; such an issue appears in the created-by-me view, not the assigned board. `--unassigned` skips assignment.
- On submit, a `◌ creating…` card appears in the lane immediately and becomes the real issue (key) only after Jira confirms.

### 3.7 Status changes [decided]
`s` on a card or `status KEY [target]`. jbench fetches currently available transitions (`GET /issue/{key}/transitions?expand=transitions.fields`) and shows only those:

```
DEMO-123 · In Progress → ?
  1  Resolve       → Done   (needs: Resolution)
  2  Close         → Done
  3  Back to To Do → To Do
```
- Target given and exactly one transition leads there → executes. Several → picker. None → error naming available transitions.
- Required transition fields → prompt only for those.
- Never invent statuses or transitions.

### 3.8 Failed writes and sync [decided]
- Board shows last confirmed Jira state; pending operations are an overlay on top of it, never a replacement.
- Failed: `✗` + reason (missing field, permission, changed in Jira, network). `r` retries through the picker/editor, `x` dismisses. Dismissal never discards unsaved input.
- Uncertain (timeout, connection reset after send): `?`; reconcile before allowing retry (§6.4).
- Refresh preserves selection, scroll positions and collapsed lanes.
- **Command echo** [decided, default on, configurable]: every visual action prints its equivalent command dimmed in the console, e.g. `› add -p OPS "Rotate prod certs"   (from board)`.

---

## 4. Commands, parity and context

### 4.1 One command model [proposal, accepted]
- Commands are defined once (Click, via Typer if it stays out of the way [builder]). Each command calls an application service and returns a typed result; renderers turn results into human / JSON / CSV output.
- Standalone: `jbench <cmd>`; optional `jb <cmd>` (shell alias, §8.3). Console: `<cmd>` without prefix — the line is split with `shlex` and dispatched to the same Click command group in-process (`standalone_mode=False`), output rendered into the console widget. No subprocess.
- Workspace-only exceptions (console or keys only): layout/mode commands, `quit`. Standalone-only exceptions: `init`, `shell install/uninstall`, `--version`, `doctor` (also allowed in console read-only), launching the TUI. Documented in help.
- Completion: commands, flags, project keys/aliases, issue keys from current state. Contextual help: `help`, `<cmd> --help`, `?`.
- History: console history persisted per user (data dir), `ctrl+r` search. Privacy: `history.enabled` (default on), `history.max_entries`, `history clear`; secret-bearing inputs (init token prompts) are never recorded; history file mode 0600.

### 4.2 MVP command set (illustrative names, final names [builder])
`init`, `doctor`, `list [--created] [-p KEY]... [--json|--csv]`, `projects [--all]`, `search TEXT`, `show KEY`, `open KEY|PROJECT`, `add [-p KEY] [--type T] SUMMARY`, `sub PARENT SUMMARY`, `status KEY [TARGET]`, `done KEY` (= status to Done category), `context [KEY|--clear]`, `pin/unpin PROJECT`, `alias NAME PROJECT`, `refresh`, `config …`, `shell install|uninstall`.

### 4.3 Selection, filter, context [decided]
- **Selection**: transient highlighted card; drives `o`, `N`, `s`, preview. Never affects console writes.
- **Filter**: view-only (lanes/cards shown). Never affects writes.
- **Working context**: explicit (`context DEMO`), shown in the console prompt `jbench [DEMO] ›` and workspace header. Session-scoped in the TUI. Standalone CLI [proposal]: context comes from the `JBENCH_CONTEXT` environment variable (per shell, works with direnv per directory); never persisted to config, so a stale context can't silently redirect writes from another terminal. Standalone `jbench context DEMO` prints the current value and the `export` line to set it. The TUI starts with `JBENCH_CONTEXT` as its initial context if set. Interactive standalone `add` without context falls through to the picker (step 5), so CLI capture never dead-ends.

### 4.4 Destination precedence for create [decided]
1. Explicit arguments (`-p`, `sub PARENT`).
2. Deliberate board action (lane `[+]`/`n` → lane project; card `N` → that parent).
3. Working context.
4. Configured inbox project.
5. Fuzzy project picker (pinned → recent → search all accessible). In non-interactive standalone use, step 5 is an error with a hint, never a guess.

Conflicts: parent given with a different `-p` project → reject, name both, keep input.

Parent kinds [proposal] (Jira Cloud hierarchy): parent is a standard issue → create a **subtask** (project's subtask type). Parent is an epic (hierarchy level 1) → create a **standard child** (Task-like type) with `parent` set; the editor label says `NEW · Task under epic DEMO-100`. Parent is a subtask → reject with explanation (subtasks cannot have children). Hierarchy level is read from the parent's issue type, not from its name.

### 4.5 Mutation → confirmation → board [proposal, accepted]
1. Command validates input and destination locally.
2. Service registers a **pending operation** in the in-process store (`◌` on board/console).
3. Adapter performs the write.
4. On success, the service re-reads the affected issue (or uses the response) and replaces confirmed state; pending op removed; store emits change event → board and console update. No manual refresh.
5. On failure → op marked failed with input preserved. On uncertain → reconcile (§6.4).
Standalone CLI uses the same store and services but has no subscribers; it prints the result and exits.

### 4.6 External changes and refresh [proposal, accepted]
- TUI start: render from local snapshot cache (marked `stale` until refreshed), then refresh in the background.
- Background refresh every 60 s while running (configurable; backoff on errors and `429`, honour `Retry-After`).
- `refresh` command / key for immediate refresh.
- After any jbench mutation, the affected issue is re-read immediately.
- Writes from a separate CLI process or Jira web are picked up on the next refresh. No cross-process live sync.
- Conflict: a transition chosen against stale data that Jira rejects → shown as failed "changed in Jira", refreshed, picker offered again.

---

## 5. Hyperlinks and output

### 5.1 Resolver [proposal, accepted]
One module maps entities to browser URLs using the **site URL** (e.g. `https://example.atlassian.net`) from configuration, verified at init via `serverInfo.baseUrl`, never the API base (which may be `https://api.atlassian.com/ex/jira/{cloudId}` for scoped tokens).
- Issue (key or title): `{site}/browse/{KEY}`.
- Project (key or name): `{site}/browse/{PROJECTKEY}` (Jira redirects to the project's board). [builder: verify redirect on a Cloud test site; fall back to `{site}/jira/software/projects/{KEY}` only if verified.]
- Parent, subtask, epic, linked issues: issue URL by key.
- No URL is produced when the key fails validation (`^[A-Z][A-Z0-9_]+-\d+$` / project key pattern) or the site URL is not configured — render plain text.

### 5.2 Renderer
- Standalone human output to a TTY: OSC 8 (`ESC ] 8 ; ; URL ST text ESC ] 8 ; ; ST`) when supported. Detection: TTY + not `TERM=dumb` + known-supporting `TERM_PROGRAM`/env, overridable via `--links=auto|always|never` and `JBENCH_LINKS`. Inside tmux/screen default to `never` unless overridden [builder may refine after manual matrix].
- Plain fallback: show the key/name; `show`/`open` give the URL.
- `--json` / `--csv` and non-TTY stdout: never any escape sequences; JSON includes a `url` field per entity.
- TUI: link regions rendered as styled spans with click actions (§3.5); keyboard equivalent `o`.

### 5.3 Sanitization
All Jira-sourced text (summaries, names, errors) is stripped of C0/C1 control characters (incl. ESC, BEL, CR) and bidi override characters before rendering in any mode. URLs are only ever built by the resolver from validated keys and the configured `https` site origin; Jira-provided URLs are never emitted as links in MVP.

---

## 6. Architecture

### 6.1 Shape: modular monolith, one Python package
```
jbench/
  cli/        Click command group; parsing; renderers (human/OSC8, json, csv)
  tui/        Textual app: board, console, overlays; subscribes to store
  services/   capture, workload, transitions, context, projects (business rules)
  store.py    in-memory state: confirmed issues, pending ops, events
  jira/       adapter protocol + rest (httpx async) + fake (tests/dev)
  links.py    URL resolver + sanitizer
  config.py   settings, preferences, paths (platformdirs), secrets (keyring)
  cache.py    snapshot cache read/write
```
The adapter protocol has exactly two implementations (REST, fake) — justified by testing and future Data Center support; no other plug-in layers.

### 6.2 Async/state model
- asyncio throughout; adapter uses `httpx.AsyncClient`. Standalone CLI wraps commands in `asyncio.run`. TUI runs services in Textual workers so typing/navigation never blocks.
- Store is the single in-process source of truth for display; emits change events consumed by Textual (message posting).
- Per-issue write serialization (no concurrent writes to the same issue key from one process).

### 6.3 Data ownership
| Data | Owner | Location |
|---|---|---|
| Issues, statuses, projects, transitions | Jira | Fetched; snapshot cached locally |
| Pins, aliases, recents, capture policy, inbox project, column mapping, theme, layout | User (local) | Config dir `config.toml` |
| Snapshot cache | jbench (derived) | Cache dir, `jbench cache clear`, configurable off |
| Console history | User (local) | Data dir, 0600, `history clear` |
| Credentials | User | OS keychain / env / token command — never config files |

Paths via `platformdirs` (macOS `~/Library/Application Support/jbench`, Linux XDG, Windows `%APPDATA%`).

Sites [proposal]: MVP supports one configured Jira site per user config (a second user/site = a second config, satisfying AC3). Keychain entries, cache files and history files are keyed by site host from day one, so multi-site profiles (`--profile`) can be added later without migration.

### 6.4 Uncertain-create reconciliation [proposal, accepted]
Jira's create endpoint has no idempotency key. After an uncertain create: poll JQL `project = X AND reporter = currentUser() AND created >= "<send time − 2m>"` (reporter, not assignee, since assignment may have been rejected) and match the exact summary (and parent for subtasks/epic children) client-side, a few times over ~30 s to absorb index lag. Found → confirm. Not found → mark `?` "not found yet", offer retry with an explicit warning. Never auto-retry creates.

### 6.5 Workflow mapping
- Default column = Jira `statusCategory` (To Do / In Progress / Done) — exists for every status, so nothing is ever unplaceable.
- Optional per-project mapping of specific statuses to columns in preferences (post-MVP UI; config-file editable).
- Card shows the real status name when it differs from the column name (`⚠` only when the user mapping lacks a status and the category fallback was used).

---

## 7. Integration constraints (Jira Cloud)

| Fact | Status | Source |
|---|---|---|
| Every issue belongs to exactly one project; no native inbox | Verified (community/Atlassian staff answers) | [link](https://community.atlassian.com/forums/Jira-questions/Is-it-possible-to-create-an-Issue-without-a-project/qaq-p/1195625) |
| Search via `/rest/api/3/search/jql`, token pagination (`nextPageToken`), no total count; legacy `/search` removed | Verified | [KB](https://confluence.atlassian.com/jirakb/run-jql-search-query-using-jira-cloud-rest-api-1289424308.html), [bug](https://jira.atlassian.com/browse/JRACLOUD-94632) |
| Classic API token: Basic auth against site URL | Verified | [docs](https://support.atlassian.com/atlassian-account/docs/manage-api-tokens-for-your-atlassian-account/) |
| Scoped API token: Basic auth only via `api.atlassian.com/ex/jira/{cloudId}` | Verified (docs + community) | same; cloudId from `{site}/_edge/tenant_info` |
| OAuth 3LO requires client secret; PKCE not available for Cloud | Verified (docs + open request) | [docs](https://developer.atlassian.com/cloud/jira/platform/oauth-2-3lo-apps/), [ECO-283](https://jira.atlassian.com/browse/ECO-283) |
| Create metadata: `/issue/createmeta/{project}/issuetypes[/{id}]`; may be incomplete | Verified endpoint; incompleteness = community report | [report](https://community.developer.atlassian.com/t/jira-rest-api-no-reliable-way-to-discover-all-fields-available-for-issue-creation/104296) |
| Transitions listable per issue with field requirements | Assumed from long-standing API; verify in contract tests | — |
| Bulk move across projects (async task, needs Move + Create permissions) | Verified exists; post-MVP | [reference](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issue-bulk-operations/), [bug](https://jira.atlassian.com/browse/JRACLOUD-98210) |
| Rate limiting via `429` + `Retry-After` | Assumed; handle generically | — |
| Data Center: PATs (bearer), `/rest/api/2`, offset pagination, project move via REST unverified | Unverified; out of MVP | — |

Required scopes for scoped tokens (minimum): read issues/projects/users, write issues, read/write transitions. Exact scope names [builder: derive from the endpoint reference and test with a scoped token on a sandbox site].

---

## 8. Onboarding and distribution

### 8.1 `jbench init` [proposal, accepted]
1. Deployment: Jira Cloud (only supported option in MVP; Data Center shown as "not yet supported").
2. Site URL (normalised to `https://<host>`; reject non-https).
3. Auth: email + API token; ask classic vs scoped. Scoped → discover cloudId via `_edge/tenant_info`, use gateway base for API, keep site URL for links.
4. Token storage: OS keychain (default), or reference to env var `JBENCH_API_TOKEN`, or `token_command`. Never written to config. Token input hidden and never echoed, logged or added to history.
5. Verify: `GET /myself` (identity shown back: display name), `GET /serverInfo` (baseUrl matches site), capability probe (search/jql, createmeta for one discovered project, read-only).
6. Optional: discover relevant projects (assigned/reported recently) and offer pins/aliases; optional inbox project (verify create permission via createmeta); optional `jb` shorthand.
7. Optional import from jira-cli config (`~/.config/.jira/.config.yml` or `JIRA_CONFIG_FILE`): server URL, login, auth type; token stays where it is (env/netrc/keychain service `jira-cli`) — jbench may reference it via token command but never copies it into plaintext.
- No default project at any step. Non-interactive: `jbench init --site URL --email E --token-env VAR [--scoped] --yes`. Reconfigure: re-running `init` edits in place; `jbench doctor` reports config, connectivity, auth, keychain, link support, paths (no secrets).

### 8.2 Packaging
- Python ≥ 3.12 [builder may pick floor], `uv` for development. Distribution: PyPI (`uv tool install jbench` / `pipx install jbench`), Homebrew formula. Windows via `uv tool`. Standalone binaries not in MVP.
- Platforms: macOS, Linux tested in CI; Windows tested in CI for CLI, TUI best-effort until manually verified. Support matrix published in README with only verified rows.

### 8.3 `jb` shorthand [proposal, accepted]
- Opt-in only (`init` offer or `jbench shell install`). Detection in the user's actual shell: `command -v jb` / `type jb` via `$SHELL -ic` for zsh/bash, `type -q` for fish, `Get-Command jb` for PowerShell — catches executables, aliases, functions, builtins.
- Conflict → leave untouched, offer an alternative name or skip. If detection cannot run reliably → skip and say so.
- Install: alias in a marked block (`# >>> jbench >>>` … `# <<< jbench <<<`) in the rc file / PowerShell profile; idempotent; `jbench shell uninstall` removes the block. Backup of the rc file before first edit.
- Docs always use `jbench`.

### 8.4 Public hygiene
Synthetic examples only (`example.atlassian.net`, `DEMO`, `OPS`, `WEB`). No personal/org data in code, fixtures, docs or output examples. License chosen before first publication (§11). README, auth, troubleshooting, CONTRIBUTING, SECURITY docs.

---

## 9. Reliability, security, performance

- Least privilege: scoped tokens recommended and documented.
- Secrets: never in config, logs, history, cache, error messages, test fixtures or agent prompts. HTTP debug logs redact `Authorization`.
- Jira content is untrusted data (§5.3).
- Rate limits: one shared client with concurrency cap (e.g. 4) and `Retry-After` handling; background refresh backs off.
- Auth expiry (401): mark state stale, stop background refresh, show actionable message (`jbench init` / check token); preserve all pending input.
- Permission errors surfaced with the project/operation named.
- Cache: snapshot of displayed issue fields only; documented location/retention; `cache.enabled` toggle; `cache clear`.
- No telemetry.

Local responsiveness targets (measured on a reference machine with the fake adapter; no remote latency promises):
| Metric | Target |
|---|---|
| Keystroke echo in console / selection move | ≤ 50 ms p95 |
| TUI first frame from cache | ≤ 1.5 s cold start |
| Store change → board repaint | ≤ 100 ms |
| `jbench --help` | ≤ 500 ms |
Measured by a benchmark test using Textual Pilot timings and `time` on CLI; regressions tracked in CI as warnings (not gates) until baselines are stable [builder].

---

## 10. MVP slices and acceptance

Each slice is a vertical, demonstrable increment. Split workspace, command parity and direct hyperlinks are core, not polish.

**Slice 1 — Init + read-only cross-project CLI**
`init`, `doctor`, `list` (assigned; `--created`), `projects`, `search`, `show`, `open`; link resolver/renderer/sanitizer; human/JSON/CSV; keychain/env/token-command; snapshot cache.
- AC1: Fresh install + init on a Cloud site without choosing any default project; no jira-cli/acli needed.
- AC2: `jbench list` with 5 issues across 3 projects: every issue key, title and project key/name is an OSC 8 link to the correct Jira page (verified in a supporting terminal); `--json`/`--csv`/piped output contain no ESC bytes (automated).
- AC3: A second synthetic site config works with no code change (automated with fake adapter and two configs).

**Slice 2 — Split workspace on the same engine**
Board (post-it + compact), console with in-process dispatch, completion, history, modes/resize/collapse, links via click and `o`, preview, background refresh, stale indicators, semantic colour roles + theme override.
- AC4: `list` in console ≡ `jbench list` (same result model; snapshot compared).
- AC5: Switch split → board-only → console-only → split without losing input text, history, selection, scroll or collapsed lanes.
- AC6: Shortcuts never fire while typing in the console.

**Slice 3 — Capture**
`add`, `sub`, `context`, project picker, inbox project, inline lane/card editors, required-field prompts, pending/failed/uncertain states, reconciliation, command echo.
- AC7: `context DEMO`; `add "X"` → `◌` then card in DEMO lane after confirmation; browsing OPS lane does not change destination; `n` in OPS lane creates in OPS; `N` on DEMO-123 creates subtask of DEMO-123.
- AC8: Missing required field → prompted for only that field, summary preserved. Permission error → visible, input preserved.
- AC9: Simulated timeout after server-side create → reconciliation finds the issue; no duplicate created.

**Slice 4 — Transitions + project selection improvements + `jb`**
`status`/`done`, transition picker with required fields, pins/aliases/recents ranking, `shell install/uninstall`.
- AC10: Only Jira-available transitions are offered; invalid target → error listing valid ones; stale transition → "changed in Jira", refresh, re-offer.
- AC11: Existing `jb` alias/function/executable → left untouched, alternative offered; install/uninstall idempotent.

Deferred: drag/drop, project move/re-file, offline drafts, personal focus, Data Center, per-status column mapping UI, standalone binaries.

---

## 11. Test strategy

- **Unit** (pytest): resolver, sanitizer (control/bidi injection corpus), destination precedence incl. conflicts, transition selection, reconciliation matching, config/paths, history privacy.
- **Adapter contract**: REST adapter against synthetic JSON fixtures shaped from Atlassian reference docs, HTTP mocked (`respx`); the fake adapter must pass the same contract suite. Covers pagination tokens, 401/403/404/429/5xx, timeouts after send.
- **CLI**: Click `CliRunner`; golden outputs for human (OSC 8 on/off) and JSON/CSV; assertion that structured/piped output has no `\x1b`.
- **TUI**: Textual Pilot interaction tests (focus layers, shortcut isolation, inline capture, failure recovery, mode switching state preservation) + `pytest-textual-snapshot` at 120×40, 100×24, 80×24, 60×15.
- **Onboarding**: init flows with fake HTTP: classic vs scoped, bad token, wrong site, keychain unavailable, non-interactive, jira-cli import (synthetic config), `jb` conflict detection with fake shells.
- **No live Jira writes** in automated tests. Optional manual smoke against a sandbox site only with explicit approval per target and operation.
- **Manual matrix** (recorded in `docs/support-matrix.md`): OSC 8 and mouse in iTerm2, Terminal.app, WezTerm, kitty, Ghostty, GNOME Terminal, Windows Terminal; inside tmux; shells zsh, bash, fish, PowerShell for `jb` install/uninstall.

---

## 12. Risks and open questions

| Risk | Mitigation |
|---|---|
| Python cold start makes `jbench list` feel slow | Lazy imports; measure in slice 1; revisit packaging if > target |
| Search index lag defeats reconciliation | Poll window; never auto-retry; explicit user choice |
| createmeta omits required fields | Parse create error response, prompt for named fields |
| Scoped-token scope names / gateway behaviour change | Contract tests + `doctor` probe; classic token fallback documented |
| Terminal mouse/OSC 8 inconsistencies | `o` keyboard path always works; `--links` override; manual matrix |
| Project URL format changes | Resolver centralised; verify redirect in manual smoke |

Open (human decisions) — see §13.

---

## 13. Process and decisions pending

- OpenSpec: after approval, `openspec init --tools claude`; create change `jbench-mvp` whose proposal/specs capture the behavioural requirements and link this document as the design (no duplicated design content).
- Independent cross-family adversarial review [decided]: performed by the human operator using a portable review package (`docs/superpowers/specs/2026-12-13-jbench-review-package.md`) with an external model. Findings are resolved in this document (BLOCKER must be resolved; MAJOR resolved or risk explicitly accepted) before human approval and planning.
- License [decided]: MIT. Add `LICENSE` in slice 1.
- Live Jira verification [decided]: no sandbox site for now. All "verify on a Cloud test site" items (project URL redirect, scoped-token scope names, transitions contract, real-terminal OSC 8 against live URLs) are recorded as **unverified assumptions** in the plan and support matrix. No live Jira calls of any kind during development until a target and operations are explicitly approved.
