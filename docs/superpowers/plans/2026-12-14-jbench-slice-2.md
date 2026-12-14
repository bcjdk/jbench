# jbench Slice 2 — Split Workspace Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Running `jbench` opens the split workspace — a cross-project Kanban board (project lanes × status-category columns, post-it or compact cards) above the jbench console — sharing one command engine, live state, clickable Jira references, cache-backed fast start and honest refresh status.

**Architecture:** A pure `BoardStore` holds confirmed issues (each with the start time of the request that produced it) and the collection state, and emits change events. A pure `board_model` turns store contents + view state into lanes/columns/cards. The `Board` widget mounts **one `Lane` widget per project**, each drawing all its cards as a single Rich `Text` (no widget per card); store changes update only lanes whose model changed. Card regions carry span metadata for selection and `@click` actions for links. `JbenchApp` owns layout modes, focus layers, the `Syncer` (cache start, identity check, single-flight background refresh), and routes every action through the existing `Executor`.

**Tech Stack:** Python ≥ 3.12, Textual `~=8.2.0` (8.2.8), Click 8.x, httpx, Pydantic v2, platformdirs, keyring, tomli-w; dev: pytest, pytest-asyncio, respx, ruff.

**Spec:** `docs/superpowers/specs/2026-12-13-jbench-design.md` §2.2, §3, §4.1, §4.3, §4.6, §5, §6.2–6.3, §9, §10 (slice 2), §11. Behavioural specs: `openspec/changes/jbench-mvp/specs/{workspace,workload-view,jira-links-output,command-line-contract,onboarding-identity}/spec.md`. Carry-over: `docs/superpowers/plans/2026-12-13-jbench-slices-0-1-carryover.md`; PoC findings: `docs/decisions/0001-command-engine.md`. Plan revision 2 resolves plan-review findings S1–S21 (disposition at the end).

## Decisions in this plan (designer's calls)

- **Board shows assigned work** (design §1); created-by-me stays `list --created` in the console.
- **Bindings avoiding known conflicts** (design §3.4 leaves exact keys to the builder): `ctrl+b` is the tmux prefix and `ctrl+↑/↓` is macOS Mission Control, so: `F2` console mode, `F3` board mode, `F4` split mode; `ctrl+t` toggles focus board↔console in any mode; console resize `F7` (smaller) / `F8` (larger). `:` and `escape` keep their focus roles.
- **Lanes ordered by project key** (stable across refreshes); pins (◆ first) arrive in slice 4.
- **No `pytest-textual-snapshot`** [decided by product owner 2026-12-14]: layout is tested with Pilot at fixed sizes plus the human visual gate (Task 14); purely visual regressions are not caught automatically.

## Global Constraints

- Branch `jbench-slice-2`. No live Jira calls. Tests use `FakeJira`, `AppContext.for_tests`, respx (`assert_all_mocked=True`); conftest isolates network/keyring/platformdirs and (Task 1) blocks `webbrowser.open`.
- Synthetic data only (`example.atlassian.net`, `example-b.atlassian.net`, DEMO/OPS/WEB, account `557058:00000000-0000-0000-0000-0000000000aa`).
- Jira text — from the adapter **or from the on-disk snapshot** — is passed through `links.sanitize` and rendered only as `rich.text.Text(...)` from plain strings (never `Text.from_markup`, never markup strings).
- `@click` action strings are built only from keys that `links.ISSUE_RE`/`links.PROJECT_RE` fullmatch; the only actions are widget-local `open_ref('<KEY>')` (Board/Lane/Preview/Console output).
- Text markers, not colour alone: `»` selected, `⚠` unknown status category (real status shown), header `synced Ns ago` / `partial` / `stale` / `refresh failed` / `auth failed`.
- Single-key shortcuts only when the board has focus; while the console input has focus printable keys go to the input; only Ctrl-chords and F-keys are global.
- Blocking I/O in async code via `asyncio.to_thread` (cache/history files, keyring, `webbrowser.open`, config writes).
- Every worker the app starts uses `exit_on_error=False` and handles its own exceptions — no error may crash the TUI or lose console input.
- Local files per identity: 0600 files, 0700 dirs (POSIX; mode asserts skipped on win32).
- Commits end with a blank line + `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Never `git stash`.

## Review Focus

1. **Large boards (2,000 issues / 300 projects)**: typing and navigation stay responsive; refresh/filter update only changed lanes — `test_large_board_update_is_incremental` (Task 6), perf (Task 13).
2. **Refresh failures of every kind** (401, 403, 400 JQL, network, malformed data, unexpected exception) never crash the app; cards stay; header says why — `test_syncer_never_crashes_on_any_error` (Task 8).
3. **Terminal resized while running** keeps selection, input text, collapsed lanes — `test_resize_roundtrip_preserves_state` (Task 7).
4. **Untrusted text** (markup lookalikes, OSC/CSI, bidi) on cards, lane headers, preview, console output and a tampered snapshot — `test_card_untrusted_text_literal` (Task 5), `test_tampered_snapshot_sanitized` (Task 2), `test_preview_untrusted_text_literal` (Task 10).
5. **No usable browser** (headless Linux, SSH session, text browser) — URL shown in the console, terminal never taken over — `test_open_guard_matrix` (Task 10).

---

## File Structure

```
src/jbench/cache.py              snapshot cache per identity (load/save/clear)
src/jbench/history.py            console history per identity
src/jbench/store.py              BoardStore
src/jbench/tui/board_model.py    pure layout model (lanes, columns, cards, filter, selection nav)
src/jbench/tui/board.py          Board + Lane widgets (text-rendered cards)
src/jbench/tui/rich_render.py    Result → rich Text with validated @click spans (console output, preview)
src/jbench/tui/preview.py        PreviewScreen + ContextMenu
src/jbench/tui/open.py           safe browser opening (GUI/SSH/text-browser guard)
src/jbench/tui/sync.py           Syncer
src/jbench/tui/complete.py       console completion
src/jbench/tui/help.py           HelpScreen, HistorySearchScreen
src/jbench/tui/theme.py          semantic colour roles
src/jbench/tui/app.py            JbenchApp (replaces PoC)
src/jbench/tui/console.py        console (history, completion, link output, scopes, echo)
src/jbench/jira/rest.py          + priority field
src/jbench/jira/fake.py          search mirrors list fields (no subtasks/links), priority
src/jbench/models.py             + Issue.priority
src/jbench/config.py             + nested [cache], [history], [ui], [theme], refresh_seconds, echo_commands
src/jbench/requests.py           + scope; Refresh/Mode/Quit/CacheClear/HistoryClear requests
src/jbench/executor.py           + scope enforcement, identity block, new handlers
src/jbench/cli/{main,commands,render}.py  launch, new commands, Opened.launched
```

---

### Task 1: Engine hardening (carry-over + PoC items)

**Files:** Modify `tests/cli/test_main.py`, `tests/conftest.py`, `src/jbench/context.py`, `src/jbench/cli/main.py`, `src/jbench/ui.py`, `src/jbench/tui/console.py`, `src/jbench/tui/tui_ui.py`, `src/jbench/tui/app.py`, design §4.7, `openspec/changes/jbench-mvp/specs/command-line-contract/spec.md`.

**Interfaces:** Produces `AppContext.reset()`/`aclose()` that clear state even if closing raises; `JbenchApp.BINDINGS` gains non-priority `ctrl+c` → `cancel_command`; console's priority `ctrl+c` gated by `check_action` to only fire while busy.

- [ ] **Step 1: Write failing tests** —
  - `test_broken_pipe_subprocess_no_traceback` deterministic: `r, w = os.pipe(); os.close(r); Popen([..., "--help"], stdout=w); os.close(w)` → exit 141 (skip win32).
  - `test_reset_clears_state_when_close_fails`; `test_close_error_does_not_replace_result`.
  - `test_prompt_keeps_ignored_sigint` (POSIX).
  - `test_keyboard_interrupt_json_error` → exit 130, stderr JSON `{"error": {"code": 130, "category": "cancelled", ...}}`.
  - `test_broken_pipe_einval` — stdout write raising `OSError(errno.EINVAL)` → 141, no traceback.
  - `test_cancel_before_start_logs_once` and `test_cancel_running_logs_once_after_unwind` — "cancelled" logged exactly once in both cases; input restored.
  - `test_cancel_closes_non_top_prompt` — prompt with another screen pushed above it is removed from the stack on cancel.
  - `test_ctrl_c_in_idle_console_does_nothing` — input value unchanged, app still running; `test_ctrl_c_cancels_from_board_focus` (PoC board `ListView` focused).
  - `test_webbrowser_blocked_in_tests` — autouse fixture makes `webbrowser.open` raise `RuntimeError("browser blocked in tests")`.
- [ ] **Step 2: Run** `uv run pytest tests -q` — new tests FAIL.
- [ ] **Step 3: Implement** — `reset`: clear `_loaded/_pruned/_config/_actionlog` first, then `with contextlib.suppress(Exception): await self.aclose()`; `main._execute` suppresses close errors; `TtyUi` skips swapping the handler when it is `SIG_IGN`; `main` renders `KeyboardInterrupt` via `render_error(Cancelled(...), as_json)`; EINVAL on stdout write treated as broken pipe. Console: track `_started` per worker; `cancel()` logs+restores itself only if `_run` never started, else `_run` logs+restores on `CancelledError` and re-raises. `TuiUi.choose` on cancel removes its screen from the stack even when not on top. Docs: add 130 and 141 to design §4.7 and the spec as conventional signal-derived codes (141 best-effort).
- [ ] **Step 4: Run** `uv run pytest -q && uv run ruff check && openspec validate jbench-mvp` — PASS/valid.
- [ ] **Step 5: Commit** `fix: engine hardening carried over from slice 1`

### Task 2: Config sections, snapshot cache, history store, priority field

**Files:** Create `src/jbench/cache.py`, `src/jbench/history.py`; Modify `src/jbench/config.py`, `src/jbench/models.py`, `src/jbench/jira/rest.py`, `src/jbench/jira/fake.py`, `src/jbench/requests.py`, `src/jbench/executor.py`, `src/jbench/cli/commands.py`, `src/jbench/cli/render.py` (priority in detail/JSON/CSV); Test `tests/test_cache.py`, `tests/test_history.py`, `tests/test_config.py`, `tests/jira/test_mapping.py`, `tests/jira/test_contract.py`.

**Interfaces:**
- Produces:
  - `Config` new nested sections (TOML tables; defaults keep old files valid): `cache: CacheSettings(enabled: bool = True)`; `history: HistorySettings(enabled: bool = True, max_entries: int = 1000)` (0–100000); `ui: UiSettings(mode: Literal["split","board","console"] = "split", console_height: int = 9, compact: bool = False)`; `theme: dict[str, str] = {}`; `refresh_seconds: int = 60` (15–3600); `echo_commands: bool = True`.
  - `Issue.priority: str | None = None`; REST `_LIST_FIELDS` and `get_issue` fields include `priority` (mapped from `priority.name`, sanitized); FakeJira `search` returns issues **with `subtasks=[]` and `links=[]`** (mirrors `_LIST_FIELDS`); FakeJira `get_issue` returns the full issue.
  - `cache.py`: `Snapshot(issues: list[Issue], synced_at: datetime)` (frozen dataclass); `snapshot_path(identity) -> Path` (`identity_dir("cache", identity) / "board.json"`); `load_snapshot(identity) -> Snapshot | None` (missing/corrupt/other identity → None; never raises; **every string re-sanitized on load**); `save_snapshot(identity, snap) -> None` (atomic, 0600, JSON `{"version": 1, "cloud_id", "account_id", "synced_at", "issues"}`); `clear_cache(identity) -> None`.
  - `history.py`: `History(path: Path, max_entries: int, enabled: bool)`; `load() -> list[str]`; `append(line) -> None` (no-op when disabled; drops consecutive duplicates; trims; sanitizes; never records lines whose first word is `init`); `clear() -> None`. Path `identity_dir("data", identity) / "history"`, 0600.
  - Requests: `CacheClearRequest` (`cache clear`), `HistoryClearRequest` (`history clear`), both `needs="config"`, → `Message`.
- [ ] **Step 1: Write failing tests** — `test_nested_config_sections_roundtrip`; `test_old_config_without_sections_loads`; `test_priority_mapped_and_sanitized`; `test_fake_search_omits_subtasks_and_links`; `test_snapshot_roundtrip`; `test_snapshot_corrupt_returns_none`; `test_snapshot_other_identity_ignored`; `test_tampered_snapshot_sanitized` (ESC/markup injected into the JSON file → loaded strings sanitized); `test_snapshot_mode_0600`; `test_cache_isolated_per_account` (**AC3 cache**); `test_history_append_trim_dedupe`; `test_history_disabled_writes_nothing`; `test_history_never_records_init`; `test_history_isolated_per_account` (**AC3 history**); `test_cache_clear_and_history_clear_commands`.
- [ ] **Step 2: Run** the listed test files — FAIL.
- [ ] **Step 3: Implement**; handlers via `asyncio.to_thread`.
- [ ] **Step 4: Run** `uv run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat: config sections, snapshot cache, history store and priority`

### Task 3: BoardStore

**Files:** Create `src/jbench/store.py`; Test `tests/test_store.py`.

**Interfaces:**
- Produces:
  - `CollectionState = Literal["empty", "stale", "complete", "partial", "failed", "auth_failed", "blocked"]`.
  - `BoardStore(clock: Callable[[], float] = time.monotonic)`: `issues() -> list[Issue]` (unordered contract: sorted by key only, for determinism; layout ordering is `board_model`'s job); `get(issue_id) -> Issue | None`; `state`; `synced_at: datetime | None`; `error: str | None`; `subscribe(fn: Callable[[], None]) -> None`.
  - Each record stores `produced_at: float` (start time of the producing request).
  - `load_snapshot(snap) -> None` → state `stale`; records `produced_at = -inf`.
  - `begin_collection() -> float` → start token (clock value).
  - `apply_collection(started, result: IssueList) -> None`:
    - ignore entirely if `started < last_applied_collection_start`;
    - complete → upsert received issues (subject to the per-record rule) and remove records whose `produced_at < started` that were not received, **except** records acked within the last 600 s; state `complete`; `synced_at = now`; `last_applied_collection_start = started`;
    - partial → upsert only, remove nothing, state `partial`, `synced_at` unchanged.
  - `apply_issue(started, issue) -> None` — single-issue upsert (preview fetch, console `show`).
  - Per-record rule: apply incoming data only if `started > record.produced_at`, `started > last_ack(issue_id)` and `issue.updated >= record.updated`.
  - `note_ack(issue_id, at: float | None = None) -> None`.
  - `fail(state: Literal["failed", "auth_failed"], error: str) -> None` (keeps cards); `clear(state: Literal["blocked", "empty"], error: str | None) -> None` (removes all cards).
  - Every mutation notifies subscribers exactly once.
- [ ] **Step 1: Write failing tests** — `test_complete_replaces_set`; `test_partial_removes_nothing`; `test_synced_at_only_on_complete`; `test_older_complete_run_after_newer_ignored`; `test_complete_removes_only_records_older_than_run`; `test_reordered_refresh_never_regresses` (**AC6a store**); `test_older_updated_ignored`; `test_recent_ack_kept_when_missing_from_complete`; `test_ack_retention_expires_after_600s`; `test_fail_keeps_cards`; `test_clear_removes_cards`; `test_subscribers_called_once_per_mutation`.
- [ ] **Step 2: Run** `uv run pytest tests/test_store.py -v` — FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: board store with ordering rules and collection states`

### Task 4: Board layout model (pure)

**Files:** Create `src/jbench/tui/board_model.py`; Test `tests/tui/test_board_model.py`.

**Interfaces:**
- Produces:
  - `COLUMNS = ("TO DO", "IN PROGRESS", "DONE · last 7 days")`; `column_of(i) -> int` (`new`→0, `indeterminate`→1, `done`→2, `unknown`→0 flagged).
  - `CardModel(issue: Issue, column: int, flagged: bool, child_of: str | None, parent_label: str | None)` — `child_of` = parent key when the parent is in the **same lane and column** (compact grouping); `parent_label` = `"Sub-task of KEY"` when `hierarchy_level == -1`, `"Under KEY"` when a level-0 issue has a parent (epic child), else None.
  - `LaneModel(project: Project, collapsed: bool, expanded: bool, columns: tuple[tuple[CardModel, ...], ...], counts: tuple[int, int, int])`; `signature() -> int` (hash of everything rendered — used for incremental updates).
  - `ViewState(filter_text="", collapsed=frozenset(), expanded=frozenset(), compact=False)`.
  - `build_lanes(issues, view) -> list[LaneModel]` — lanes ordered by project key; empty lanes omitted; filter case-insensitive over key, summary, project key/name; compact mode orders children right after their parent within a column; `column_counts(lanes) -> tuple[int,int,int]`.
  - `VISIBLE_ROWS = 3`: a non-expanded lane shows at most 3 cards per column; `hidden_count(lane, column) -> int` for "+N more".
  - `Selection(lane: int, column: int, row: int)`; `move(lanes, sel, direction) -> Selection | None` — moving down past the last visible row of a non-expanded lane-column returns a selection in the hidden range and the caller marks that lane expanded; skips collapsed lanes and empty columns; up/down crosses lanes; clamps.
  - `selected_issue(lanes, sel)`; `reselect(lanes, issue_id) -> Selection | None`.
- [ ] **Step 1: Write failing tests** — `test_columns_by_category`; `test_unknown_category_flagged`; `test_lanes_sorted_by_key_and_empty_hidden`; `test_filter_matches_key_summary_project`; `test_compact_groups_child_only_same_lane_column`; `test_parent_labels_subtask_and_epic_child`; `test_visible_rows_and_hidden_count`; `test_move_into_hidden_rows_requests_expand`; `test_move_skips_collapsed_and_empty`; `test_move_crosses_lanes`; `test_reselect_same_issue_and_nearest`; `test_signature_changes_only_when_rendered_content_changes`.
- [ ] **Step 2: Run** `uv run pytest tests/tui/test_board_model.py -v` — FAIL.
- [ ] **Step 3: Implement** (no Textual imports).
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: pure board layout model`

### Task 5: Lane rendering and keyboard navigation

**Files:** Create `src/jbench/tui/board.py`; Test `tests/tui/test_board_render.py`.

**Interfaces:**
- Consumes: Task 4 model, `BoardStore`.
- Produces:
  - `Lane(Widget)`: `update_model(lane: LaneModel, selection_row: tuple[int,int] | None, width: int) -> None` — re-renders only if `(lane.signature(), selection, width)` changed; draws header line (`▾/▸ KEY  Name  N`), then card rows as one `Text`; post-it card = 4 lines (top border with key, `»KEY` when selected; 2 wrapped summary lines; bottom border with `parent_label` or `⚠ <status>` or `type · priority`); compact card = 1 line `KEY summary…` (children prefixed `└ `, ungrouped subtasks show `↑KEY`); "+N more (enter to expand)" line when hidden; every card region's spans carry `meta={"card": issue_id}`.
  - `Board(VerticalScroll, can_focus=True)`: `__init__(store, site: str | None)`; reactive `view: ViewState`; `selection`; `selected_issue()`; sticky column header row (`TO DO  n │ IN PROGRESS  n │ DONE · last 7 days  n`); on store change → rebuild model → update existing lanes, mount new, remove gone (no full recompose); preserves selection (by issue id), scroll offset and collapsed/expanded lanes.
  - Messages: `Board.PreviewRequested(issue_id)`, `Board.OpenRequested(ref)`, `Board.ContextMenuRequested(issue_id, screen_x, screen_y)`.
  - Board keys (board focus only): arrows/`hjkl` move; `enter` on a card → preview, on "+N more" → expand; `o` open selected; `z` collapse/expand lane; `v` compact toggle; `R` refresh (posts `Board.RefreshRequested`).
  - Stubs allowed until later tasks: the app may handle the messages with no-ops.
- [ ] **Step 1: Write failing Pilot tests** (120×40, 5 issues across DEMO/OPS/WEB): `test_lanes_columns_and_counts`; `test_postit_card_content` (key top edge, summary lines, `Sub-task of DEMO-123`, `Under DEMO-100`, `Task · High`); `test_unknown_category_marker`; `test_compact_toggle_and_grouping`; `test_selection_marker_and_moves`; `test_collapse_and_expand_lane`; `test_plus_n_more_and_auto_expand_on_down`; `test_refresh_preserves_selection_scroll_collapsed`; `test_card_untrusted_text_literal` (summary with markup lookalikes, OSC 8 and bidi → literal sanitized text; app keeps running).
- [ ] **Step 2: Run** `uv run pytest tests/tui/test_board_render.py -v` — FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: text-rendered lanes with post-it and compact cards`

### Task 6: Board mouse, link spans and large boards

**Files:** Modify `src/jbench/tui/board.py`; Test `tests/tui/test_board_mouse.py`.

**Interfaces:**
- Produces:
  - Link spans: card key, card summary, `Sub-task of/Under KEY` and `↑KEY` parent references, and lane header project key/name carry `@click` → `open_ref('<KEY>')` (Lane-local action; built only after `ISSUE_RE`/`PROJECT_RE` fullmatch, else plain text). `Lane.action_open_ref(ref)` posts `Board.OpenRequested(ref)`.
  - `Lane.on_click`: button ≠ 1 → `event.prevent_default(); event.stop()` and, if over a card, post `ContextMenuRequested`; button 1 on a `@click` span → link only (no selection change); button 1 elsewhere in a card → select it.
  - Large boards: lanes outside the viewport + one screen of margin are not rendered (placeholder height only); filter input debounced 150 ms (filter `Input` provided by Task 7; until then a `Board.set_filter(text)` method).
- [ ] **Step 1: Write failing tests** — `test_click_key_opens_without_selecting`; `test_click_body_selects`; `test_click_parent_reference_opens_parent`; `test_click_lane_header_opens_project`; `test_right_click_on_key_menu_not_browser`; `test_invalid_key_has_no_click_action`; `test_large_board_update_is_incremental` (2,000 issues/300 projects: changing one issue re-renders exactly one Lane — count `Lane.render` calls via a spy); `test_board_large_dataset_navigation` (50 `down` presses; marked `@pytest.mark.slow`, timeout 60 s, excluded from the default run via `-m "not slow"` in CI for windows/macOS jobs).
- [ ] **Step 2: Run** `uv run pytest tests/tui/test_board_mouse.py -v` — FAIL.
- [ ] **Step 3: Implement**; register the `slow` marker in `pyproject.toml`; CI: run `slow` tests only on ubuntu/3.13.
- [ ] **Step 4: Run** `uv run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat: board link spans, mouse handling and incremental large boards`

### Task 7: App shell — modes, focus, header/footer, resize

**Files:** Modify `src/jbench/tui/app.py` (replace PoC placeholder board); Test `tests/tui/test_app_layout.py`.

**Interfaces:**
- Consumes: `Board`, `Console`, `BoardStore`, `UiSettings`.
- Produces:
  - `JbenchApp(ctx: AppContext, store: BoardStore | None = None, syncer_factory: Callable | None = None)`; reactive `mode` (initial from `cfg.ui.mode`); `console_height` (initial `cfg.ui.console_height`, `F7`/`F8` ±2, clamped 3..height−6); on quit, if `mode`, `console_height` or `compact` changed, save them to `cfg.ui` (best-effort, to_thread).
  - Bindings: `F2` console mode, `F3` board mode, `F4` split, `ctrl+t` toggle focus board↔console (switching to split if the target pane is hidden), `:` board→console, `escape` console→board keeping input, `/` focus header filter input (debounced → `Board.set_filter`), `escape` in filter clears it, `?` help (Task 12 provides the screen; until then the Textual help panel `action_show_help_panel`).
  - Header: `jbench · Assigned to me · N issues · M projects · <sync status>` + `[Filter: text]`; sync status text comes from a `sync_status() -> str` provided by Task 8 (stub returns "loading").
  - Footer: Textual `Footer` (context-sensitive bindings).
  - Console-only mode shows `board hidden: N issues · <sync status>`.
  - Small terminals: board region < 14 rows or < 90 cols → compact automatically (manual `v` overrides until the threshold is crossed again); < 80×24 → single pane + status line, `F2`/`F3` switch; < 60×15 → "terminal too small" notice above a usable console.
- [ ] **Step 1: Write failing tests** — `test_split_layout_both_panes_visible` (120×40 and 100×24); `test_80x24_is_split` (threshold boundary); `test_mode_roundtrip_preserves_state` (**AC5**); `test_shortcuts_never_fire_while_typing` (**AC6**: type `nsvzoRjk/?` in the console); `test_ctrl_t_colon_escape_focus`; `test_f7_f8_resize`; `test_small_terminal_compact` (100×20); `test_tiny_terminal_single_pane` (79×23); `test_too_small_notice` (59×14, console still runs `help`); `test_resize_roundtrip_preserves_state`; `test_console_only_summary_line`; `test_filter_header_and_clear`; `test_layout_saved_on_quit`.
- [ ] **Step 2: Run** `uv run pytest tests/tui/test_app_layout.py -v` — FAIL.
- [ ] **Step 3: Implement**; update `tests/tui/test_poc.py` construction if needed (all PoC console behaviours keep passing).
- [ ] **Step 4: Run** `uv run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat: split workspace shell with modes, focus and resize`

### Task 8: Syncer — cache start, identity check, refresh

**Files:** Create `src/jbench/tui/sync.py`; Modify `src/jbench/tui/app.py`, `src/jbench/executor.py` (rename `_remember_capabilities` → public `remember_capabilities`; add identity block), `src/jbench/context.py`; Test `tests/tui/test_sync.py`.

**Interfaces:**
- Produces:
  - `AppContext.identity_blocked: str | None = None`; `Executor.run` raises `JbenchError(AUTH, "identity_mismatch", <message>)` for `needs == "adapter"` requests while set.
  - `Syncer(ctx, store, interval: int, sleep=asyncio.sleep, clock=time.monotonic)`: `async start()`; `async refresh_now() -> None` (single-flight: if a refresh is running, await it instead of starting another); `async run_forever()`; `stop()`; `status() -> str` (header text).
  - Start: load snapshot (if `cfg.cache.enabled`) → `store.load_snapshot` (stale); then `verify_identity` (via to_thread-safe path): mismatch → `store.clear("blocked", msg)`, `ctx.identity_blocked = msg`, history appends stop, loop stops; NETWORK/other failure → keep stale snapshot, status `identity check failed: <reason> · retrying`, retry identity check with backoff **before** any refresh, never save cache until verified.
  - Refresh: `started = store.begin_collection()`; `WorkloadService.list_issues(False, [])`; `store.apply_collection`; `remember_capabilities(ctx, result)`; complete + verified + `cfg.cache.enabled` → `save_snapshot` (to_thread).
  - Error mapping (catch-all, never raises): AUTH → `fail("auth_failed", ...)`, loop paused; PERMISSION / REJECTED / NOT_FOUND / NETWORK / any other `JbenchError` → `fail("failed", ...)` + backoff 60→120→240→480→600 s (reset after success; never shorter than `interval`); non-`JbenchError` exception → `fail("failed", "unexpected error: <sanitized>")` + backoff.
  - `refresh` (console command or `R`) after `auth_failed` → `await ctx.reset()` (re-reads config/token) and resumes the loop.
  - Status texts: `synced 12s ago`, `partial · synced 3m ago`, `stale · synced 2h ago` (snapshot or overdue > 2×interval), `refresh failed: <reason> · retrying in 2m`, `auth failed — run jbench init`, `blocked: token belongs to a different account — run jbench init`.
  - App: runs the syncer in worker group `sync` with `exit_on_error=False`; unmount stops it and awaits `ctx.aclose()`.
- [ ] **Step 1: Write failing tests** — `test_start_snapshot_stale_then_complete`; `test_identity_mismatch_clears_blocks_and_stops` (store empty, `list` in console → exit-4 style error, history file unchanged); `test_identity_check_network_failure_keeps_stale_no_cache_write`; `test_refresh_partial_status` (**AC6a app**); `test_refresh_auth_failure_pauses_and_refresh_resumes`; `test_refresh_backoff_sequence`; `test_syncer_never_crashes_on_any_error` (parametrized: AUTH, PERMISSION, REJECTED, NOT_FOUND, NETWORK bad_response, `RuntimeError`, `KeyError`); `test_single_flight_refresh`; `test_cache_written_only_after_complete_and_verified`; `test_cache_disabled_not_written`; `test_capability_fallback_persisted_from_tui`.
- [ ] **Step 2: Run** `uv run pytest tests/tui/test_sync.py -v` — FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** `uv run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat: cache-backed start, identity check and resilient refresh`

### Task 9: Launch, command scopes, command echo

**Files:** Modify `src/jbench/requests.py`, `src/jbench/executor.py`, `src/jbench/cli/commands.py`, `src/jbench/cli/main.py`, `src/jbench/tui/console.py`, `src/jbench/tui/app.py`; Test `tests/cli/test_launch.py`, `tests/tui/test_scopes_echo.py`.

**Interfaces:**
- Produces:
  - `CommandRequest.scope: ClassVar[Literal["any", "standalone", "workspace"]] = "any"`; `InitRequest.scope = "standalone"`; new workspace requests `RefreshRequest`, `ModeRequest(mode: Literal["split","board","console"])`, `QuitRequest` (`scope = "workspace"`).
  - Standalone `main`: workspace-scoped → `JbenchError(USAGE, "workspace_only", "`<cmd>` only works inside the jbench workspace")`. Console: standalone-scoped → `JbenchError(USAGE, "standalone_only", "`<cmd>` only works outside the workspace — run `jbench <cmd>` in a shell")`. The app's executor registers handlers for workspace requests (`refresh` → `Syncer.refresh_now`, `mode` → set mode, `quit` → exit).
  - Bare `jbench`: stdin+stdout TTY and config present → lazily import `JbenchApp`, run it, exit 0; not configured → existing not_configured error (exit 2); non-TTY → help (exit 0).
  - Command echo (`cfg.echo_commands`): board actions log `› <command>   (from board)` dimmed: open → `open KEY`, preview → `show KEY`, `R` → `refresh`, mode keys → `mode <m>`.
  - Store updates from reads: console `show KEY` and the preview fetch call `store.apply_issue(started, issue)`.
- [ ] **Step 1: Write failing tests** — `test_workspace_only_commands_standalone_exit2`; `test_init_rejected_in_console`; `test_bare_jbench_launches_workspace` (monkeypatched `JbenchApp.run`); `test_bare_jbench_not_configured_exit2`; `test_bare_jbench_non_tty_prints_help`; `test_mode_and_quit_commands_in_console`; `test_command_echo_from_board`; `test_echo_disabled_by_config`; `test_console_show_updates_store`.
- [ ] **Step 2: Run** both test files — FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** `uv run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat: workspace launch, command scopes and command echo`

### Task 10: Preview, context menu, linked console output, safe open

**Files:** Create `src/jbench/tui/preview.py`, `src/jbench/tui/rich_render.py`, `src/jbench/tui/open.py`; Modify `src/jbench/tui/app.py`, `src/jbench/tui/console.py`, `src/jbench/services/workload.py`, `src/jbench/results.py`, `src/jbench/cli/render.py`; Test `tests/tui/test_preview.py`, `tests/tui/test_rich_render.py`, `tests/test_open.py`.

**Interfaces:**
- Produces:
  - `open.py`: `browser_usable(env, platform=sys.platform, browser=None) -> bool` — False when `SSH_CONNECTION` or `SSH_TTY` is set; on Linux False without `DISPLAY`/`WAYLAND_DISPLAY`; False when `webbrowser.get()` returns a `webbrowser.GenericBrowser` or `BROWSER` names a known text browser (`lynx`, `w3m`, `links`, `elinks`, `www-browser`); True otherwise. `async open_url(url, env) -> bool` (only resolver URLs; to_thread). `Opened(url, launched: bool = True)`; human render prints `Open in your browser: <url>` when not launched.
  - Board/preview/console opens go through the executor (`OpenRequest(ref)`, so the same service validates the key and fetches it); the URL is **always** logged in the console; echo `open KEY`.
  - `rich_render.py`: `render_rich(result: Result, site: str | None) -> Text` — human layout equal to `render(..., links=False)` but issue keys, titles, project keys/names and parent/subtask/link references carry `@click` → `open_ref('<KEY>')` spans (validated keys only); other results fall back to `Text(render(...))`. Console uses it for human output; JSON/CSV stay plain text.
  - `PreviewScreen(issue_id: str)`: on mount fetches `ShowRequest(key)` through the executor in a worker (loading line `loading DEMO-1…`; failure shows the sanitized error and keeps the screen); shows key, summary, status, type, priority, project, parent, subtasks, links; each reference numbered `[1]…[9]` and clickable; `1–9` or `tab`+`enter` opens; `o` opens the issue; `escape` closes and returns focus to the board.
  - `ContextMenu(issue_id)`: "Preview", "Open in Jira", "Change status… (coming)" and "New subtask… (coming)" (disabled).
- [ ] **Step 1: Write failing tests** — `test_open_guard_matrix` (darwin, win32, linux±DISPLAY/WAYLAND_DISPLAY, SSH_CONNECTION, `BROWSER=w3m`, GenericBrowser); `test_open_without_gui_prints_url`; `test_open_ref_invalid_rejected`; `test_board_open_uses_executor` (not-found key → error shown, no browser); `test_render_rich_spans_only_for_valid_keys`; `test_console_list_output_links_clickable`; `test_preview_fetches_full_issue` (FakeJira search issue has no subtasks; preview shows subtasks and links from `get_issue`) — **AC6b basis**; `test_preview_numbered_references_keyboard_and_mouse`; `test_preview_fetch_failure_shown`; `test_preview_untrusted_text_literal`; `test_preview_escape_returns_focus_to_board`; `test_context_menu_items_and_disabled`.
- [ ] **Step 2: Run** the three test files — FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** `uv run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat: issue preview, context menu, linked console output and safe open`

### Task 11: Console history and history search

**Files:** Modify `src/jbench/tui/console.py`; Create `src/jbench/tui/help.py` (HistorySearchScreen); Test `tests/tui/test_console_history.py`.

**Interfaces:** `History` (Task 2) loaded at app start for the configured identity; every submission appended (to_thread) unless `ctx.identity_blocked`; `up`/`down` walk history keeping the unsent draft; `ctrl+r` opens `HistorySearchScreen` (filter-as-you-type; `enter` puts the entry in the input; `escape` restores the draft).
- [ ] **Step 1: Write failing tests** — `test_history_up_down_keeps_draft`; `test_history_persisted_and_reloaded`; `test_history_disabled_by_config`; `test_history_stops_when_identity_blocked`; `test_ctrl_r_search_and_escape`.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** `uv run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat: persistent console history with search`

### Task 12: Completion and contextual help

**Files:** Create `src/jbench/tui/complete.py`; Modify `src/jbench/tui/help.py`, `src/jbench/tui/console.py`, `src/jbench/tui/app.py`; Test `tests/tui/test_complete.py`, `tests/tui/test_help.py`.

**Interfaces:** `complete(line: str, cursor: int, issue_keys: Iterable[str], project_keys: Iterable[str]) -> list[str]` — command names from `cli.commands` (workspace + any scope; not standalone-only), flags of the resolved command, project keys after `-p`, issue keys for `show`/`open`. Console `tab` (priority, `check_action` gated: only when candidates exist) inserts the unique candidate or longest common prefix and lists ambiguous candidates in the output; otherwise `tab` keeps focus behaviour. `HelpScreen(layer: Literal["board","console","overlay"])` lists that layer's bindings and global bindings with descriptions; `?` on the board opens it; console `help` keeps printing CLI help.
- [ ] **Step 1: Write failing tests** — `test_complete_commands_flags_projects_keys`; `test_complete_excludes_standalone_only`; `test_tab_completes_unique_and_lists_ambiguous`; `test_tab_without_candidates_moves_focus`; `test_help_screen_board_and_console_layers`.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** `uv run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat: console completion and contextual help`

### Task 13: Theme roles, acceptance and performance baseline

**Files:** Create `src/jbench/tui/theme.py`, `tests/acceptance/test_slice2.py`, `tests/perf/bench_tui.py`; Modify `src/jbench/tui/*.py` (use role variables), `docs/verification-register.md`, `docs/support-matrix.md`, `README.md`; Test `tests/tui/test_theme.py`.

**Interfaces:** `ROLES = ("selected","context","link","pending","failed","uncertain","stale","muted","lane-header")`; theme variables `jb-<role>` defined via `JbenchApp.get_theme_variable_defaults()` with ANSI-palette defaults; `cfg.theme` overrides validated with `textual.color.Color.parse` (invalid role or value → ignored + console warning at start); `NO_COLOR` handled by Textual's own `app.no_color` (no custom mapping).

- [ ] **Step 1: Write failing tests** — `test_default_roles_defined`; `test_override_applied`; `test_invalid_override_ignored_with_warning`; `test_no_color_respected` (`app.no_color` true; `»`, `⚠`, `stale`/`partial` text still present). Acceptance (respx + real default `AppContext` where possible): `test_ac4_console_list_equals_cli_list` (same `model_dump` and identical JSON); `test_ac6_typing_never_triggers_shortcuts` (every board single-key binding); `test_ac6a_reorder_and_partial_through_app` (older complete run finishing after a newer one, and a stale refresh vs. a newer `show` upsert, never regress; partial keeps cards); `test_ac6b_keyboard_reaches_every_reference` (respx search fixture **without** subtasks/links; preview fetch via `get_issue` fixture with project, parent, epic parent, subtask, linked issue; each opened by keyboard; exact URLs); `test_ac3_cache_and_history_isolated`; `test_bare_jbench_end_to_end` (5 issues/3 projects; link spans carry exact keys).
- [ ] **Step 2: Run** `uv run pytest tests/tui/test_theme.py tests/acceptance -v` — FAIL then implement theme — PASS (show each new acceptance test fails under one temporary mutation; revert; note in report).
- [ ] **Step 3: Benchmark** `uv run python tests/perf/bench_tui.py` — datasets S (10/3), M (200/30), L (2,000/300): keystroke→refresh on board `down` and console character (p95 of 50), store change→lane repaint (p95 of 20), cold first frame from snapshot (subprocess, p95 of 10). Targets (M): ≤ 50 ms, ≤ 100 ms, ≤ 1.5 s. Record in the register; misses reported, not failed.
- [ ] **Step 4: Docs** — README workspace section (launch, modes and keys incl. F-keys, links, refresh states, history/cache/layout settings and clearing); support matrix: workspace rows (mouse, link click, resize, F-keys in tmux) "not yet verified" + pending manual checks; register perf rows.
- [ ] **Step 5: Run** `uv run pytest -q && uv run ruff check && openspec validate jbench-mvp` — PASS/valid.
- [ ] **Step 6: Commit** `feat: theme roles; test: slice 2 acceptance and workspace performance`

### Task 14: Visual refinement (human gate)

**Files:** `src/jbench/tui/*.py` styling only; `docs/screenshots/` (SVG via `save_screenshot`).

- [ ] **Step 1:** Export screenshots (split 120×40, 100×24, board-only, console-only, compact, 80×24) with the synthetic M dataset to `docs/screenshots/`.
- [ ] **Step 2:** Run the Impeccable critique against them and design §3 (hierarchy, readability, selection and context visibility, consistency); write findings to `docs/screenshots/README.md`.
- [ ] **Step 3: Stop and ask the human** to run the workspace (synthetic launcher) in their terminal and approve or list changes. Apply only approved styling changes — no behaviour changes.
- [ ] **Step 4: Run** `uv run pytest -q && uv run ruff check` — PASS.
- [ ] **Step 5: Commit** `style: workspace visual refinement`

---

## Traceability (slice 2)

| Requirement | Spec | Task |
|---|---|---|
| Bare `jbench` opens split workspace; modes; resize; preserve state; layout prefs persisted | workspace, design §6.3 | 7, 9 |
| Small-terminal fallback | workspace | 7 |
| Focus model; typing never triggers shortcuts; cancel from any focus | workspace | 1, 7, 13 |
| Post-it/compact cards, lanes, columns with counts, "+N more", collapse, filter | workspace, design §3.1 | 4, 5, 7 |
| Text state markers; semantic colours; theme overrides; NO_COLOR | workspace | 5, 8, 13 |
| Mouse: link vs select; right-click menu; no drag | workspace, jira-links-output | 6, 10 |
| Every reference clickable in TUI (cards, parents, lanes, preview, console output) | jira-links-output, CLAUDE.md | 6, 10 |
| Keyboard reach for every reference (real search data) | jira-links-output | 10, 13 |
| Untrusted text literal (adapter and snapshot) | jira-links-output | 2, 5, 10 |
| Shared engine; console ≡ CLI; command echo; scopes (workspace-/standalone-only) | workspace, command-line-contract | 9, 13 |
| Completion, help, history + privacy | command-line-contract | 2, 11, 12 |
| Honest sync; refresh policy; ordering; never crash | workload-view | 3, 8, 13 |
| Identity check at start; mismatch clears and blocks | onboarding-identity, design §6.3 | 8 |
| Cache/history identity isolation (AC3 remainder) | onboarding-identity | 2, 13 |
| Priority on cards | design §2.2 | 2, 5 |
| Performance targets | design §9 | 6, 13 |
| Visual refinement | design §3.3 | 14 |
| Carry-over hardening | carry-over doc | 1 |

**Explicit deferrals (later slices):** working context in prompt/header, pending/failed/unknown operation counts, capture `n`/`[+]`/`N`, status `s`, retry/dismiss `r`/`x` (slice 3); pins ◆ and project ranking (slice 4); drag and drop (post-MVP).

## Plan review disposition (revision 1 → 2)

Independent review (Opus, high): 0 BLOCKER, 7 MAJOR, 11 MINOR, 3 OBSERVATION — all accepted.
S1 preview fetches full issue; fake mirrors list fields (T2, T10, T13) · S2 one widget per lane, incremental updates, viewport culling, debounce, slow marker (T5, T6) · S3 catch-all syncer, single-flight, identity-check failure handling, refresh after auth failure (T8) · S4 per-record producing start, older collections ignored (T3) · S5 `BoardStore.clear`, identity block in executor and history (T3, T8, T11) · S6 command scopes; `init` rejected in console (T9) · S7 linked console output and parent/preview links (T6, T10) · S8 cancel-before-start logging (T1) · S9 right-click never opens links (T6) · S10 board opens via executor (T10) · S11 SSH/text-browser guard; webbrowser blocked in tests (T1, T10) · S12 `Color.parse`; Textual NO_COLOR (T13) · S13 AC6a via `show`/preview upserts (T9, T13) · S14 stable lane order; store not ordering by column (T3, T4) · S15 column header counts, epic child label, no horizontal scroll (T4, T5) · S16 priority and layout persistence and nested config adopted; snapshot library dropped (product owner 2026-12-14) · S17 non-top prompt on cancel; F-key bindings; deferrals listed (T1, T7) · S18 Tasks 5/6/9 split; stubs for forward references · S19 snapshot re-sanitized on load (T2) · S20 noted · S21 Textual Footer/help panel used; widget-local `@click` actions; AC5 node-ID re-run dropped.
