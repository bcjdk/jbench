# jbench Slice 2 — Split Workspace Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Running `jbench` opens the split workspace — a cross-project Kanban board (project lanes × status-category columns, post-it or compact cards) above the jbench console — sharing one command engine, live state, Jira links, cache-backed fast start and honest refresh status.

**Architecture:** A pure `BoardStore` holds confirmed issues and collection state and emits change events; a pure `board_model` turns store contents + view state (filter, collapsed lanes, compact) into lanes/columns/cards; Textual widgets (`Board`, `Card`, `PreviewScreen`, `ContextMenu`, `HelpScreen`) render that model and route every action through the existing `Executor`. `JbenchApp` owns layout modes, focus layers, the background refresh worker, the identity check and the snapshot cache. Console history/completion live beside the console.

**Tech Stack:** Python ≥ 3.12, Textual `~=8.2.0` (8.2.8), Click 8.x, httpx, Pydantic v2, platformdirs, keyring; dev: pytest, pytest-asyncio, respx, ruff. **No new dependencies** (see Decisions).

**Spec:** `docs/superpowers/specs/2026-12-13-jbench-design.md` §3 (workspace UX), §4.1/§4.3/§4.6 (engine, selection/context, refresh), §5 (links, untrusted content), §6.2–6.3 (state, identity), §9 (targets), §10 slice 2 (AC4–AC6b), plus AC3's cache/history remainder. Behavioural specs: `openspec/changes/jbench-mvp/specs/{workspace,workload-view,jira-links-output,command-line-contract}/spec.md`. Carry-over: `docs/superpowers/plans/2026-12-13-jbench-slices-0-1-carryover.md`; PoC findings: `docs/decisions/0001-command-engine.md`.

## Decisions taken in this plan (designer's calls, flagged for the human)

- **No `pytest-textual-snapshot`** (design §11 named it): layout tests use Textual Pilot at fixed sizes and assert widget state/visibility and rendered card text; saves a dependency and brittle SVG goldens. Visual review is a human gate (Task 12).
- **Board shows assigned work**; created-by-me stays `list --created` in the console (no board toggle yet).
- **No priority on cards** (not in the `Issue` model; bottom edge shows type, real status when it differs from the column, or `Sub-task of KEY`).
- **Workspace-only commands** `refresh`, `mode split|board|console`, `quit`, `history clear` exist in the Click group; standalone `jbench refresh|mode|quit` exits 2 "workspace-only command". `history clear` and `cache clear` also work standalone.
- **Layout preferences** (mode, console height, compact, collapsed lanes) persist for the session only; not saved across restarts.
- **Status changes, capture, context, pins** are slices 3–4: the context menu shows "Change status…" and "New subtask…" as disabled entries labelled "(coming)".

## Global Constraints

- Branch `jbench-slice-2`. No live Jira calls; tests use `FakeJira`, `AppContext.for_tests`, respx (`assert_all_mocked=True`); conftest isolation already blocks network/keyring/platformdirs.
- Synthetic data only (`example.atlassian.net`, `example-b.atlassian.net`, DEMO/OPS/WEB, account `557058:00000000-0000-0000-0000-0000000000aa`).
- Jira text is rendered only via `rich.text.Text(...)` built from plain strings (never `Text.from_markup`, never markup strings). Click actions are app-owned names whose single argument is a key validated by `links.ISSUE_RE`/`links.PROJECT_RE` **before** the action string is built.
- Every state shown by text, not colour alone: `»` selected, `⚠` status category unknown (real status name shown), header `synced Ns ago` / `partial` / `stale` / `auth failed`.
- Single-key shortcuts act only when the board has focus; while the console input has focus printable keys go to the input; only Ctrl-chords are global.
- Blocking I/O (cache/history files, keyring, `webbrowser.open`, config writes) inside async code via `asyncio.to_thread`.
- Exit codes unchanged from design §4.7 plus 130 (interrupted) and 141 (broken pipe) added in Task 1.
- Local files per identity, 0600 files / 0700 dirs (POSIX; mode asserts skipped on win32).
- Commits end with a blank line + `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Never `git stash`.

## Review Focus

1. **Board with hundreds of issues/30+ projects** must stay navigable (lane scroll, "+N more") and keystrokes stay responsive — `test_board_large_dataset_navigation` in Task 5, perf in Task 11.
2. **Refresh fails mid-session (401, network down, partial pages)**: last confirmed cards stay, header says why, refresh backs off or stops — `test_refresh_auth_failure_stops` / `test_refresh_backoff` in Task 7.
3. **Terminal resized while running** (wide → 70×20 → wide) keeps selection, input text and collapsed lanes — `test_resize_roundtrip_preserves_state` in Task 6.
4. **Issue text with markup lookalikes, OSC/CSI sequences or bidi** on cards, lane headers and preview — `test_card_untrusted_text_literal` in Task 5, `test_preview_untrusted_text_literal` in Task 8.
5. **No browser available** (headless Linux / SSH) when clicking a link or pressing `o` — URL printed in the console, never a text browser taking over the terminal — `test_open_without_gui_prints_url` in Task 8.

---

## File Structure

```
src/jbench/cache.py              snapshot cache per identity (load/save/clear)
src/jbench/history.py            console history per identity (append/load/clear, privacy)
src/jbench/store.py              BoardStore: issues, collection state, ordering, events
src/jbench/tui/board_model.py    pure layout model: lanes, columns, cards, filter, selection nav
src/jbench/tui/board.py          Board + Lane + Card widgets
src/jbench/tui/preview.py        PreviewScreen (numbered references), ContextMenu
src/jbench/tui/help.py           HelpScreen (contextual keys), history search overlay
src/jbench/tui/theme.py          semantic colour roles → CSS variables; NO_COLOR
src/jbench/tui/sync.py           Syncer: cache start, identity check, background refresh/backoff
src/jbench/tui/app.py            JbenchApp: layout modes, header/footer, focus, keymap (rewrite of PoC)
src/jbench/tui/console.py        + history, completion, command echo (modify)
src/jbench/tui/open.py           safe browser open (GUI detection) shared by board/preview/console
src/jbench/cli/commands.py       + refresh/mode/quit (workspace-only), history clear, cache clear
src/jbench/cli/main.py           bare `jbench` launches the workspace
src/jbench/config.py             + cache_enabled, history_enabled, history_max_entries, refresh_seconds, theme
tests/... mirrors modules; tests/tui/ for Pilot tests
```

---

### Task 1: Engine hardening (carry-over)

**Files:** Modify `tests/cli/test_main.py`, `src/jbench/context.py`, `src/jbench/cli/main.py`, `src/jbench/ui.py`, `src/jbench/tui/console.py`, `docs/superpowers/specs/2026-12-13-jbench-design.md` (§4.7 table), `openspec/changes/jbench-mvp/specs/command-line-contract/spec.md`, `README.md` (exit-code table if needed).

**Interfaces:**
- Produces: `AppContext.reset()` / `aclose()` that clear cached state even when closing raises; `main` never lets a close error replace the real result; `ExitCode.BROKEN_PIPE = 141` and `INTERRUPTED = 130` documented.

- [ ] **Step 1: Write failing tests** —
  - `test_broken_pipe_subprocess_no_traceback` rewritten deterministic: `r, w = os.pipe(); os.close(r); Popen([... "--help"], stdout=w); os.close(w)` → exit 141, stderr has no `Traceback` (skip on win32).
  - `test_reset_clears_state_when_close_fails` — adapter whose `aclose` raises → after `await ctx.reset()` (exception propagates or is suppressed — choose suppressed), `ctx._adapter is None`, `ctx._loaded is False`.
  - `test_close_error_does_not_replace_result` — `main(["show","DEMO-1"], ctx_factory=...)` with an adapter whose `aclose` raises → exit 0 and the issue printed.
  - `test_prompt_keeps_ignored_sigint` (POSIX) — with `signal.SIGINT` set to `SIG_IGN`, `TtyUi(True)._run(...)` leaves the handler `SIG_IGN` during the prompt (monkeypatch `click.prompt` to record `signal.getsignal(SIGINT)`).
  - `test_keyboard_interrupt_json_error` — `main(["show","DEMO-1","--json"])` with adapter raising `KeyboardInterrupt` → exit 130, stderr is a JSON object with `"code": 130`, `"category": "cancelled"`.
  - `test_broken_pipe_einval_windows_style` — monkeypatch the stdout write to raise `OSError(errno.EINVAL)` → exit 141, no traceback.
  - `test_console_cancel_logs_after_unwind` — cancel a running `show` (FakeJira delay=30): "cancelled" appears exactly once and only after the worker state is CANCELLED.
  - `test_app_level_cancel_from_board` — with the board focused and a command running, `ctrl+c` cancels it (app-level binding); with the console input focused and idle, `ctrl+c` does not quit or cancel and the input value is unchanged.
- [ ] **Step 2: Run** `uv run pytest tests/cli tests/test_context.py tests/test_tty_ui.py tests/tui -v` — FAIL.
- [ ] **Step 3: Implement** —
  - `AppContext.reset()`: clear `_loaded/_pruned/_config/_actionlog` first, then `with contextlib.suppress(Exception): await self.aclose()`. `main._execute`'s `finally` suppresses close errors.
  - `TtyUi`: skip installing `default_int_handler` when the current handler is `SIG_IGN`.
  - `main`: `KeyboardInterrupt` path renders via `render_error(Cancelled(...), as_json)`; treat `OSError` with `errno.EINVAL` on a stdout write like `BrokenPipeError`.
  - Console: `cancel()` only requests cancellation; the "cancelled" log line and input restore happen in `_run`'s `CancelledError`/`Cancelled` path (so it is logged once, after unwind). Move the ctrl+c cancel binding to `JbenchApp.BINDINGS` (non-priority) and keep the console input's priority binding only while `busy` (when idle, ctrl+c in the input does nothing destructive).
  - Docs: add 130 and 141 to design §4.7 and the command-line-contract spec ("conventional signal-derived codes; 141 is best-effort — output that fits in the pipe buffer may exit 0").
- [ ] **Step 4: Run** `uv run pytest -q && uv run ruff check && openspec validate jbench-mvp` — all PASS/valid.
- [ ] **Step 5: Commit** `fix: engine hardening carried over from slice 1 review`

### Task 2: Snapshot cache, history store, config fields

**Files:** Create `src/jbench/cache.py`, `src/jbench/history.py`; Modify `src/jbench/config.py`, `src/jbench/requests.py`, `src/jbench/executor.py`, `src/jbench/cli/commands.py`; Test `tests/test_cache.py`, `tests/test_history.py`.

**Interfaces:**
- Produces:
  - `Config` new fields (defaults keep old files valid): `cache_enabled: bool = True`, `history_enabled: bool = True`, `history_max_entries: int = 1000` (validator 0–100000), `refresh_seconds: int = 60` (validator 15–3600), `theme: dict[str, str] = {}`.
  - `cache.py`: `@dataclass(frozen=True) Snapshot(issues: list[Issue], synced_at: datetime)`; `snapshot_path(identity) -> Path` = `identity_dir("cache", identity) / "board.json"`; `load_snapshot(identity) -> Snapshot | None` (missing/corrupt/other-identity → None; never raises); `save_snapshot(identity, snap) -> None` (atomic temp + `os.replace`, 0600, JSON `{"version": 1, "account_id", "cloud_id", "synced_at", "issues": [...]}`); `clear_cache(identity) -> None`.
  - `history.py`: `class History(path: Path, max_entries: int, enabled: bool)`; `load() -> list[str]`; `append(line: str) -> None` (no-op when disabled; drops consecutive duplicates; trims to `max_entries`; sanitizes; never records lines whose first word is `init` — they may be followed by secret prompts); `clear() -> None`. Path `identity_dir("data", identity) / "history"`, 0600, one line per entry.
  - Requests/commands: `CacheClearRequest` (`cache clear`, needs config), `HistoryClearRequest` (`history clear`, needs config) → `Message`.
- [ ] **Step 1: Write failing tests** — `test_snapshot_roundtrip`; `test_snapshot_corrupt_returns_none`; `test_snapshot_other_identity_ignored` (file written for account A, loaded as B → None); `test_snapshot_mode_0600` (POSIX); `test_cache_isolated_per_account` (A and B on same site → different paths, B never sees A's issues) — **AC3 cache part**; `test_history_append_trim_dedupe`; `test_history_disabled_writes_nothing`; `test_history_never_records_init`; `test_history_isolated_per_account` — **AC3 history part**; `test_cache_clear_and_history_clear_commands`; `test_old_config_without_new_fields_loads`.
- [ ] **Step 2: Run** `uv run pytest tests/test_cache.py tests/test_history.py tests/test_config.py -v` — FAIL.
- [ ] **Step 3: Implement** the interfaces above; handlers use `asyncio.to_thread`.
- [ ] **Step 4: Run** `uv run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat: per-identity snapshot cache and console history`

### Task 3: BoardStore

**Files:** Create `src/jbench/store.py`; Test `tests/test_store.py`.

**Interfaces:**
- Produces:
  - `CollectionState = Literal["empty", "stale", "complete", "partial", "failed", "auth_failed"]`.
  - `class BoardStore`: `issues() -> list[Issue]` (stable order: project key, then column, then `updated` desc); `state: CollectionState`; `synced_at: datetime | None`; `error: str | None`; `subscribe(fn: Callable[[], None]) -> None`.
  - `load_snapshot(snap: Snapshot) -> None` → state `stale`, `synced_at=snap.synced_at`.
  - `begin_collection() -> float` → returns a monotonic run-start token.
  - `apply_collection(started: float, result: IssueList) -> None` — complete → replace set (keep issues acked within 600 s that are missing), state `complete`, `synced_at=now`; partial → upsert only, remove nothing, state `partial`, `synced_at` unchanged.
  - `apply_issue(started: float, issue: Issue) -> None` — upsert single issue.
  - Merge rule for any incoming issue (design §4.6): apply only if `started` > the issue's last ack time **and** `issue.updated >= stored.updated`.
  - `note_ack(issue_id: str, at: float | None = None) -> None` (used by slice 3 writes; tested now).
  - `fail(state: Literal["failed", "auth_failed"], error: str) -> None` — keeps cards, sets state/error.
  - Every mutation calls subscribers once.
- [ ] **Step 1: Write failing tests** — `test_complete_replaces_set`; `test_partial_removes_nothing`; `test_synced_at_only_on_complete`; `test_reordered_refresh_never_regresses` (ack at t=2, collection started t=1 with older status → ignored) — **AC6a store part**; `test_older_updated_ignored`; `test_recent_ack_kept_when_missing_from_complete`; `test_ack_retention_expires_after_600s` (injected clock); `test_fail_keeps_cards`; `test_subscribers_called_once_per_mutation`; `test_stable_order`.
- [ ] **Step 2: Run** `uv run pytest tests/test_store.py -v` — FAIL.
- [ ] **Step 3: Implement** with an injectable `clock: Callable[[], float] = time.monotonic`.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: board store with collection states and ordering rules`

### Task 4: Board layout model (pure)

**Files:** Create `src/jbench/tui/board_model.py`; Test `tests/tui/test_board_model.py`.

**Interfaces:**
- Consumes: `Issue`, `BoardStore.issues()`.
- Produces:
  - `COLUMNS = ("To Do", "In Progress", "Done")`; `column_of(i: Issue) -> int` — `new`→0, `indeterminate`→1, `done`→2, `unknown`→0 (card flagged `⚠`).
  - `@dataclass(frozen=True) CardModel(issue: Issue, column: int, flagged: bool, child_of: str | None)` — `child_of` = parent key when the parent is visible in the **same lane and column** (compact grouping rule, design §3.1); otherwise None.
  - `@dataclass(frozen=True) LaneModel(project: Project, collapsed: bool, columns: tuple[tuple[CardModel, ...], ...])`.
  - `@dataclass(frozen=True) ViewState(filter_text: str = "", collapsed: frozenset[str] = frozenset(), compact: bool = False)`.
  - `build_lanes(issues: list[Issue], view: ViewState) -> list[LaneModel]` — lanes ordered by issue count desc then project key; empty lanes omitted; filter matches case-insensitively on key, summary, project key, project name; in compact mode children follow their parent within a column.
  - `@dataclass(frozen=True) Selection(lane: int, column: int, row: int)`; `move(lanes, sel: Selection | None, direction: Literal["up","down","left","right"]) -> Selection | None` — skips collapsed lanes and empty columns; up/down crosses lane boundaries; clamps at ends; `None` when there are no cards.
  - `selected_issue(lanes, sel) -> Issue | None`; `reselect(lanes, issue_id: str | None) -> Selection | None` (keeps selection on the same issue after refresh/filter; nearest card if gone).
- [ ] **Step 1: Write failing tests** — `test_columns_by_category`; `test_unknown_category_flagged_in_todo`; `test_lane_order_and_empty_lanes_hidden`; `test_filter_matches_key_summary_project`; `test_compact_groups_child_only_same_lane_column` (parent To Do + child Done → not grouped; parent not assigned → not grouped); `test_move_skips_collapsed_and_empty`; `test_move_crosses_lanes`; `test_reselect_same_issue_after_refresh`; `test_reselect_nearest_when_gone`.
- [ ] **Step 2: Run** `uv run pytest tests/tui/test_board_model.py -v` — FAIL.
- [ ] **Step 3: Implement** (no Textual imports in this module).
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: pure board layout model`

### Task 5: Board, Lane and Card widgets

**Files:** Create `src/jbench/tui/board.py`; Test `tests/tui/test_board.py`.

**Interfaces:**
- Consumes: `build_lanes`, `move`, `reselect`, `ViewState`, `Selection`, `BoardStore`.
- Produces:
  - `class Board(Widget, can_focus=True)`: `__init__(store: BoardStore, site: str | None)`; reactive `view: ViewState`; `selection: Selection | None`; `selected_issue() -> Issue | None`; messages `Board.OpenRequested(ref: str)`, `Board.PreviewRequested(issue: Issue)`, `Board.ContextMenuRequested(issue: Issue, x: int, y: int)`; rebuilds on store change preserving selection (by issue id), scroll offsets and collapsed lanes.
  - Post-it card (4 rows, width = column width − 2): top border carries the key (`»KEY` when selected); two summary lines (wrapped, `fit` truncation); bottom border carries `Sub-task of KEY` / `⚠ <real status>` / issue type. Compact card: one line `KEY summary…`, child rows prefixed `└ ` when `child_of` set, `↑KEY` parent reference when a subtask is not grouped.
  - Lane header: `▾`/`▸`, project key and name, issue count; at most 3 card rows per lane column then `+N more (→ scroll lane)`; lane scrolls horizontally/vertically inside its region.
  - Links: key and summary on cards and project key/name in lane headers are click regions via `Style(meta={"@click": f"app.open_ref('{key}')"})` built only after `ISSUE_RE/PROJECT_RE.fullmatch(key)`; any other click on a card selects it; right-click posts `ContextMenuRequested`.
  - Board keys (board focus only): arrows/`hjkl` move, `enter` preview, `o` open selected, `z` collapse/expand the selected lane, `v` toggle compact, `/` focus filter input (Task 6 header), `escape` clears filter.
- [ ] **Step 1: Write failing Pilot tests** (`run_test(size=(120,40))`, FakeJira/store prefilled, 5 issues in DEMO/OPS/WEB): `test_board_renders_lanes_and_columns`; `test_postit_card_content` (key on top edge, summary lines, `Sub-task of DEMO-123` on bottom edge); `test_compact_toggle`; `test_selection_moves_and_marker`; `test_collapse_lane`; `test_plus_n_more` (5 issues in one lane-column → 3 cards + `+2 more`); `test_click_key_posts_open_and_click_body_selects`; `test_right_click_posts_context_menu`; `test_card_untrusted_text_literal` (summary `"[bold]x[/] [@click=app.quit]y[/] \x1b]8;;https://evil.example\x07z"` shown literally, sanitized; clicking it does not quit or open evil.example); `test_invalid_key_has_no_click_action`; `test_refresh_preserves_selection_scroll_collapsed`; `test_board_large_dataset_navigation` (2,000 issues / 300 projects: 50 `down` presses complete; selection valid).
- [ ] **Step 2: Run** `uv run pytest tests/tui/test_board.py -v` — FAIL.
- [ ] **Step 3: Implement**. Rendering uses `Text` objects built from sanitized strings only; widgets are recomposed from `build_lanes` output (lazy: only visible lanes mounted if needed for the 2,000-issue test).
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: board, lane and post-it card widgets`

### Task 6: App shell — layout modes, focus, header/footer, launch

**Files:** Modify `src/jbench/tui/app.py` (replace PoC placeholder), `src/jbench/cli/main.py`, `src/jbench/cli/commands.py`, `src/jbench/requests.py`, `src/jbench/executor.py`; Test `tests/tui/test_app_layout.py`, `tests/cli/test_launch.py`.

**Interfaces:**
- Consumes: `Board`, `Console`, `BoardStore`, `AppContext`, `default_executor`.
- Produces:
  - `JbenchApp(ctx: AppContext, store: BoardStore | None = None, syncer_factory=None)`; reactive `mode: Literal["split","board","console"] = "split"`; `console_height: int` (default 9 rows; `ctrl+up/down` ±2, clamped 3..(height−6)).
  - Header line: `jbench · Assigned to me · N issues · M projects · <sync status>` plus `[Filter: text]` when filtering; filter `Input` (id `filter`) shown in the header on `/`.
  - Footer: context-sensitive hints for the focused layer (board / console / overlay); `?` opens `HelpScreen` (Task 9).
  - Global bindings: `ctrl+t` console mode / focus console, `ctrl+b` board mode / focus board, `ctrl+up`/`ctrl+down` resize, `ctrl+c` cancel running command (Task 1). `:` on the board focuses the console; `escape` in the console focuses the board keeping input.
  - Console-only mode shows a one-line board summary: `board hidden: N issues · <sync status>`.
  - Small terminals: board region < 14 rows or < 90 cols → compact cards automatically (manual `v` overrides until next resize crosses the threshold); terminal < 80×24 → one pane at a time with a status line and `ctrl+t`/`ctrl+b` switching; < 60×15 → "terminal too small" notice above a still-usable console.
  - Workspace-only requests `RefreshRequest`, `ModeRequest(mode)`, `QuitRequest`: registered on the app's executor (`refresh` triggers Task 7 refresh; `mode` sets mode; `quit` exits). Standalone `main` maps them to `JbenchError(USAGE, "workspace_only", "`<cmd>` only works inside the jbench workspace")`.
  - `cli/main.py`: bare `jbench` (no args): stdin and stdout TTY and config present → import `JbenchApp` lazily and `run()` it (exit 0 on quit); not configured → existing not_configured error (exit 2); not a TTY → print help (exit 0).
  - **Command echo**: board actions write their equivalent command to the console dimmed with `(from board)`: open → `open KEY`, preview → `show KEY`, refresh key → `refresh`; config `echo_commands: bool = True` (add to `Config`).
- [ ] **Step 1: Write failing tests** — `test_split_layout_both_panes_visible`; `test_mode_roundtrip_preserves_state` — **AC5**: type `list --cre`, select DEMO-2, collapse OPS, scroll; cycle split→board→console→split; input value, selection, collapsed lanes and scroll unchanged; `test_shortcuts_never_fire_while_typing` — **AC6**: console focused, type `nsvzo/?jk` → input value equals that text, board selection/compact/collapse unchanged, no preview/open; `test_colon_and_escape_focus`; `test_resize_console`; `test_small_terminal_compact` (100×20 → compact); `test_tiny_terminal_single_pane` (79×23); `test_too_small_notice` (59×14, console still accepts `help`); `test_resize_roundtrip_preserves_state`; `test_console_only_summary_line`; `test_workspace_only_commands_standalone_exit2`; `test_bare_jbench_launches_workspace` (monkeypatch `JbenchApp.run`, TTYs true, config present); `test_bare_jbench_non_tty_prints_help`; `test_command_echo_from_board`.
- [ ] **Step 2: Run** `uv run pytest tests/tui/test_app_layout.py tests/cli/test_launch.py -v` — FAIL.
- [ ] **Step 3: Implement**. Remove the PoC placeholder board and `_BOARD_JQL`; keep all PoC console tests passing (update their app construction if needed).
- [ ] **Step 4: Run** `uv run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat: split workspace shell with modes, focus layers and launch`

### Task 7: Sync — cache start, identity check, background refresh

**Files:** Create `src/jbench/tui/sync.py`; Modify `src/jbench/tui/app.py`; Test `tests/tui/test_sync.py`.

**Interfaces:**
- Consumes: `load_snapshot/save_snapshot`, `BoardStore`, `WorkloadService.list_issues(created=False, projects=[])`, `verify_identity(adapter, cfg, log)`, `executor._remember_capabilities` behaviour (persist learned capabilities through the same helper — expose it as `executor.remember_capabilities(ctx, result)` public).
- Produces: `class Syncer(ctx: AppContext, store: BoardStore, interval: int, sleep=asyncio.sleep, clock=time.monotonic)`; `async start() -> None` (load snapshot → `store.load_snapshot`; then identity check; then first refresh); `async refresh_now() -> None`; `async run_forever() -> None` (interval loop with backoff); `stop()`.
  - Start order: snapshot is shown immediately (state `stale`) **only if** it matches the configured identity (Task 2 guarantees); `verify_identity` runs before the first refresh; mismatch → `store` cleared, `fail("auth_failed", "token belongs to a different account — run `jbench init`")`, refresh stopped.
  - Refresh: `started = store.begin_collection()`; `list_issues`; `store.apply_collection(started, result)`; persist capabilities; if `complete` and `cfg.cache_enabled` → `save_snapshot` via `to_thread`.
  - Errors: AUTH → `fail("auth_failed", ...)` and stop; PERMISSION → `fail("failed", ...)`, keep interval; NETWORK (incl. `rate_limited`, `bad_response`) → `fail("failed", ...)`, backoff delays 60→120→240→480→600 (cap) seconds or `max(interval, …)`, reset after success.
  - Header sync status text: `synced 12s ago` (complete), `partial · synced 3m ago`, `stale · synced 2h ago` (snapshot or overdue > 2×interval), `refresh failed: <reason> · retrying in 2m`, `auth failed — run jbench init`.
- [ ] **Step 1: Write failing tests** (injected sleep/clock, FakeJira): `test_start_shows_snapshot_stale_then_complete`; `test_identity_mismatch_clears_and_stops`; `test_refresh_partial_header` — **AC6a app part**; `test_refresh_auth_failure_stops`; `test_refresh_backoff` (three NETWORK failures → sleeps 60,120,240 then success → back to interval); `test_cache_written_only_after_complete_and_verified`; `test_cache_disabled_not_written`; `test_refresh_command_and_key` (`refresh` in the console and board key `R` (shift+r) both call `refresh_now()`; the key echoes `refresh`); `test_capability_fallback_persisted_from_tui`.
- [ ] **Step 2: Run** `uv run pytest tests/tui/test_sync.py -v` — FAIL.
- [ ] **Step 3: Implement** `Syncer`; the app runs `start()` then `run_forever()` in one worker group `sync`; app unmount stops it and awaits `ctx.aclose()`.
- [ ] **Step 4: Run** `uv run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat: cache-backed start, identity check and background refresh`

### Task 8: Preview, context menu, safe open

**Files:** Create `src/jbench/tui/preview.py`, `src/jbench/tui/open.py`; Modify `src/jbench/tui/app.py`, `src/jbench/services/workload.py` (use `open.py` helper); Test `tests/tui/test_preview.py`, `tests/test_open.py`.

**Interfaces:**
- Produces:
  - `open.py`: `gui_available(env: Mapping[str,str], platform: str = sys.platform) -> bool` (True on `darwin`/`win32`; on Linux only with `DISPLAY` or `WAYLAND_DISPLAY`); `async open_url(url: str, env) -> bool` (only http(s) URLs produced by the resolver; returns False without calling `webbrowser` when no GUI); `WorkloadService.open` returns `Opened(url, launched: bool)` (add `launched: bool = True` to `Opened`; human render says "Open in your browser: URL" when not launched).
  - `JbenchApp.action_open_ref(ref: str)` — validates `ref` with `ISSUE_RE`/`PROJECT_RE` again, resolves URL via `issue_url/project_url(cfg.site_host, ref)`, opens or prints the URL in the console, echoes `open REF`.
  - `PreviewScreen(issue: Issue, site: str | None)` modal: key, summary, status, type, project, parent, subtasks, links; every reference listed with a number `1..9` (`[1] DEMO-100 Epic name (parent)`), `1–9` or `tab`+`enter` opens that reference, `o` opens the issue itself, `escape` closes and returns focus to the board.
  - `ContextMenu(issue)` modal: "Preview", "Open in Jira", "Change status… (coming)" (disabled), "New subtask… (coming)" (disabled); keyboard and mouse.
- [ ] **Step 1: Write failing tests** — `test_gui_available_matrix` (darwin/win32/linux±DISPLAY/WAYLAND_DISPLAY); `test_open_without_gui_prints_url` (Linux, no DISPLAY: `webbrowser.open` never called, console shows the URL); `test_open_ref_rejects_invalid`; `test_preview_lists_numbered_references` — **AC6b**: each reference class (project, parent, epic parent, subtask, linked issue) reachable by number key; `test_preview_untrusted_text_literal`; `test_preview_escape_returns_focus_to_board` (focus-return gap from decision record 0001); `test_context_menu_items_and_disabled`; `test_enter_opens_preview_and_o_opens_issue`.
- [ ] **Step 2: Run** `uv run pytest tests/tui/test_preview.py tests/test_open.py -v` — FAIL.
- [ ] **Step 3: Implement**; `webbrowser.open` via `asyncio.to_thread`.
- [ ] **Step 4: Run** `uv run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat: issue preview with numbered references, context menu and safe open`

### Task 9: Console history, completion, help overlay

**Files:** Modify `src/jbench/tui/console.py`, `src/jbench/tui/app.py`; Create `src/jbench/tui/help.py`, `src/jbench/tui/complete.py`; Test `tests/tui/test_console_history.py`, `tests/tui/test_complete.py`, `tests/tui/test_help.py`.

**Interfaces:**
- Consumes: `History` (Task 2), Click group `cli`, `BoardStore`.
- Produces:
  - Console history: successful and failed submissions appended via `History.append` (to_thread); `up`/`down` in the console input walk history keeping the unsent draft; `ctrl+r` opens `HistorySearchScreen` (filter-as-you-type list; enter puts the entry in the input, escape restores the draft).
  - `complete.py`: `complete(line: str, cursor: int, store_keys: Iterable[str], project_keys: Iterable[str]) -> list[str]` — candidates for the token at the cursor: command names (from `cli.commands`, excluding hidden), flags of the resolved command, project keys after `-p`, issue keys for `show`/`open`. Console binds `tab` (priority, only when candidates exist) to insert the unique candidate or the longest common prefix and list the candidates in the output; otherwise `tab` keeps normal focus behaviour.
  - `HelpScreen(context: Literal["board","console","overlay"])`: lists the bindings for that layer plus global ones; `?` on the board, `help` command in the console still prints CLI help.
- [ ] **Step 1: Write failing tests** — `test_history_up_down_keeps_draft`; `test_history_persisted_and_reloaded`; `test_history_disabled_by_config`; `test_ctrl_r_search`; `test_complete_commands_flags_projects_keys`; `test_tab_completes_unique_and_lists_ambiguous`; `test_tab_without_candidates_moves_focus`; `test_help_screen_board_and_console`.
- [ ] **Step 2: Run** the three test files — FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** `uv run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat: console history, completion and contextual help`

### Task 10: Semantic colour roles and themes

**Files:** Create `src/jbench/tui/theme.py`; Modify `src/jbench/tui/app.py`, `src/jbench/tui/board.py`, `src/jbench/tui/console.py`; Test `tests/tui/test_theme.py`.

**Interfaces:**
- Produces: `ROLES = ("selected","context","link","pending","failed","uncertain","stale","muted","lane-header")`; `theme_css(overrides: Mapping[str,str], no_color: bool) -> str` returning Textual CSS variable declarations `$jb-<role>: <value>;` with defaults mapped to ANSI palette names (`ansi_bright_blue` etc.); override values validated against `^(ansi_[a-z_]+|#[0-9a-fA-F]{6}|[a-z]+)$` (unknown role or invalid value → ignored with a console warning at start); `NO_COLOR` set (any value) → all roles map to the terminal default and Textual's ANSI mode / `no_color` behaviour is enabled.
- [ ] **Step 1: Write failing tests** — `test_default_roles_present`; `test_override_applied`; `test_invalid_override_ignored_with_warning`; `test_no_color_env`; `test_states_have_text_markers_without_color` (with NO_COLOR: selected card still shows `»`, unknown category `⚠`, header shows `stale`/`partial` text).
- [ ] **Step 2: Run** `uv run pytest tests/tui/test_theme.py -v` — FAIL.
- [ ] **Step 3: Implement**; widgets use only `$jb-*` variables for state colours.
- [ ] **Step 4: Run** `uv run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat: semantic colour roles, theme overrides and NO_COLOR`

### Task 11: Slice 2 acceptance and TUI performance baseline

**Files:** Create `tests/acceptance/test_slice2.py`, `tests/perf/bench_tui.py`; Modify `docs/verification-register.md`, `docs/support-matrix.md`, `README.md`. (Do not edit `openspec/changes/jbench-mvp/tasks.md`; the controller owns it.)

- [ ] **Step 1: Write acceptance tests** (respx + real default `AppContext` where possible, else `for_tests` with FakeJira):
  - `test_ac4_console_list_equals_cli_list` — same `IssueList` (compare `model_dump`) and identical JSON output from `main(["list","--json"])` and console `list --json`.
  - `test_ac5_mode_roundtrip` — re-run Task 6's test by node ID and assert it is part of the suite.
  - `test_ac6_typing_never_triggers_shortcuts` — every board single-key binding typed into the console.
  - `test_ac6a_reorder_and_partial` — through the app: delayed old refresh vs. newer direct issue read; partial refresh keeps cards and shows `partial`.
  - `test_ac6b_keyboard_reaches_every_reference` — project, parent, epic, subtask, linked issue each opened by keyboard only (monkeypatched opener records URLs; exact URLs asserted).
  - `test_ac3_cache_and_history_isolated` — two accounts on one site.
  - `test_bare_jbench_end_to_end` — config + respx; `JbenchApp` started via `run_test`, board shows 5 issues across 3 projects with the right link URLs.
- [ ] **Step 2: Run** `uv run pytest tests/acceptance -v` — PASS (prove each new test can fail with one temporary local mutation; revert; note in report).
- [ ] **Step 3: Benchmark** `uv run python tests/perf/bench_tui.py` — datasets S (10/3), M (200/30), L (2,000/300) via FakeJira; measure in-process with Pilot: keystroke→refresh for `down` on the board and a character in the console (p95 of 50), store change→board repaint (p95 of 20), cold first frame from snapshot (subprocess, p95 of 10). Targets (M): keystroke ≤ 50 ms, repaint ≤ 100 ms, first frame ≤ 1.5 s. Record numbers in the register's performance section; misses are reported, not failed.
- [ ] **Step 4: Docs** — README: workspace section (launch, modes, keys, links, refresh states, history/cache locations and clearing); support matrix: add workspace rows (mouse, link click, resize) as "not yet verified" and a pending manual check list for the workspace; verification register: perf rows.
- [ ] **Step 5: Run** `uv run pytest -q && uv run ruff check && openspec validate jbench-mvp` — PASS/valid.
- [ ] **Step 6: Commit** `test: slice 2 acceptance and workspace performance baseline`

### Task 12: Visual refinement pass (human gate)

**Files:** Modify `src/jbench/tui/*.py` styling only, `docs/` screenshots under `docs/screenshots/` (SVG via Textual `save_screenshot`).

- [ ] **Step 1:** Export screenshots of split, board-only, console-only, compact and 80×24 layouts with the synthetic M dataset (`tests/perf/fake_launcher.py`-style launcher) to `docs/screenshots/`.
- [ ] **Step 2:** Run the Impeccable critique (skill `impeccable`) against the screenshots and the design §3 requirements: hierarchy, readability, selection visibility, working-context visibility, consistency. Record findings in `docs/screenshots/README.md`.
- [ ] **Step 3: Stop and ask the human** to run `jbench` (or the synthetic launcher) in their terminal and approve or list changes. Apply only approved styling changes (colours/spacing/borders/text markers) — no behaviour changes.
- [ ] **Step 4: Run** `uv run pytest -q && uv run ruff check` — PASS.
- [ ] **Step 5: Commit** `style: workspace visual refinement`

---

## Traceability (slice 2)

| Requirement | Spec | Task / test |
|---|---|---|
| Split workspace on bare `jbench`; modes; resize; preserve input/history/selection/scroll/collapse | workspace | 6 (`test_mode_roundtrip_preserves_state`, AC5) |
| Small-terminal fallback | workspace | 6 |
| Focus model; shortcuts never fire while typing | workspace | 6 (AC6), 1 (cancel binding) |
| Visible state by text; semantic colours; NO_COLOR; theme overrides | workspace | 5, 7, 10 |
| Mouse: click select vs link; right-click menu; no drag | workspace, jira-links-output | 5, 8 |
| Keyboard reach for every reference | jira-links-output | 8, 11 (AC6b) |
| Untrusted text literal in TUI | jira-links-output | 5, 8 |
| Shared engine & command echo; console ≡ CLI | workspace, command-line-contract | 6, 11 (AC4) |
| Completion, contextual help, history + privacy | command-line-contract | 2, 9 |
| Honest sync: stale/partial/auth; refresh policy; ordering | workload-view | 3, 7, 11 (AC6a) |
| Cache/history identity isolation (AC3 remainder) | onboarding-identity | 2, 11 |
| Workspace perf targets | design §9 | 11 |
| Visual refinement (taste/Impeccable) | design §3.3 | 12 (human gate) |
| Carry-over hardening | carry-over doc | 1 |
