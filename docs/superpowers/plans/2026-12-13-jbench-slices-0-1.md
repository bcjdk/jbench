# jbench Slices 0–1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Prove the shared command engine inside a Textual TUI (slice 0), then ship `jbench init`, `doctor` and the read-only cross-project CLI (`list`, `projects`, `search`, `show`, `open`, `log`) with safe credentials, identity scoping, Jira links and a stable scripting contract (slice 1).

**Architecture:** One Python package (`src/jbench`). Click only parses argv/console lines into typed `CommandRequest` models; one async `Executor` runs handlers against a lazily-built `AppContext` (config, token, adapter, action log); a `Ui` port handles prompts (`TtyUi` for the CLI, `TuiUi` for Textual overlays); renderers turn typed results into human/OSC 8, JSON or CSV output.

**Tech Stack:** Python ≥ 3.12, uv (dependency groups), Click 8.x, Textual (pin `~=` to the version resolved in Task 1), httpx, Pydantic v2, platformdirs, keyring, tomli-w, PyYAML (jira-cli import only); dev: pytest, pytest-asyncio, respx, ruff.

**Spec:** `docs/superpowers/specs/2026-12-13-jbench-design.md` (revision 2, approved). Behavioural specs: `openspec/changes/jbench-mvp/specs/`. Plan revision 2 incorporates the independent plan review (findings P1–P22, disposition at the end).

## Global Constraints

- Python floor 3.12; `uv`; src layout `src/jbench`, tests in `tests/`.
- Jira Cloud only; REST API v3. **No live Jira calls**: an autouse test fixture (Task 1) blocks real network, keyring and platform directories for every test; `respx` runs with `assert_all_mocked=True`.
- Synthetic data only: sites `example.atlassian.net` and `example-b.atlassian.net`, projects `DEMO`, `OPS`, `WEB`, emails `user@example.com`, account IDs like `557058:00000000-0000-0000-0000-0000000000aa` (contains `:` on purpose), cloud IDs as UUIDs `00000000-0000-0000-0000-00000000000N`.
- Secrets: never in config, logs, action log, history, cache, error text, fixtures. Token sources: OS keychain or env var only.
- Untrusted Jira text (every string from any Jira response, incl. display names and project names) is sanitized once at the adapter boundary and rendered literally (never as Rich/Textual markup).
- Blocking I/O (keyring, fsync, `webbrowser.open`, config writes) runs via `asyncio.to_thread` inside async code.
- Exit codes (design §4.7): 0 ok, 1 internal, 2 usage (incl. not configured, invalid config, insecure URL), 3 input required, 4 auth/identity/destination-trust, 5 permission, 6 not found, 7 changed in Jira, 8 rejected by validation, 9 partial, 10 outcome unknown, 11 not sent / network / safe to retry, 12 acknowledged-details-unavailable, 130 interrupted/cancelled.
- stdout = result data; stderr = diagnostics. JSON/CSV and non-TTY output contain no `\x1b` unless the user explicitly passed `--links=always`.
- Link mode precedence: `--links` flag > `JBENCH_LINKS` > config `links` > `auto`.
- Regexes: site host `^[a-z0-9][a-z0-9-]*\.atlassian\.net$`; issue key `^[A-Z][A-Z0-9_]+-\d+$`; project key `^[A-Z][A-Z0-9_]+$`; cloud ID UUID `^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$`; account ID `^[A-Za-z0-9:_-]{1,128}$`.
- Identity directory name: `f"{cloud_id}-{account_id.replace(':', '_')}"` (only after both validated). Dirs 0700, files 0600 (POSIX; mode assertions skipped on Windows).
- Keychain service `jbench`, account `f"{cloud_id}:{account_id}"`.
- `--allow-host` (non-`atlassian.net` hosts) is **deferred** from MVP (design §8.1 updated): only `*.atlassian.net` sites are accepted.
- License MIT. Commit messages end with the repository's attribution line.

## Review Focus

1. **Sparse or odd Jira payloads** (null assignee/creator/parent, `statusCategory.key = "undefined"`, missing `hierarchyLevel`, timestamps like `2026-12-13T17:02:11.123+0000`) — `test_issue_from_sparse_payload` in Task 10.
2. **Wide and odd text** (CJK, emoji, 300-char summaries, U+2028) in human list output — `test_human_list_wide_chars` in Task 7.
3. **Keychain unavailable** (headless Linux) → exit 4 with `JBENCH_API_TOKEN` hint — `test_keychain_unavailable` in Task 8, `test_init_keychain_unavailable_at_commit` in Task 13.
4. **Ctrl+C during a standalone request** → exit 130, no traceback — `test_keyboard_interrupt_exit_130` in Task 3.
5. **Corrupt or hand-edited config.toml** → exit 2 naming the file and `jbench init` — `test_corrupt_config` in Task 8.

---

## File Structure

```
pyproject.toml                    uv project, deps, dependency groups, entry point jbench=jbench.cli.main:run
LICENSE  README.md  CONTRIBUTING.md  SECURITY.md
.github/workflows/ci.yml
docs/verification-register.md  docs/support-matrix.md  docs/troubleshooting.md
docs/decisions/0001-command-engine.md
src/jbench/
  __init__.py  __main__.py
  errors.py        ExitCode, JbenchError, NeedsInput, Cancelled
  models.py        Project, IssueRef, Issue, Identity, SearchPage
  requests.py      CommandRequest models (+ needs)
  results.py       Result models
  ui.py            Ui protocol, TtyUi
  context.py       AppContext (lazy config/token/adapter/actionlog)
  executor.py      Executor (handler registry)
  links.py         sanitize, resolver, osc8, link mode
  config.py        Config model, paths, load/save, identity dirs
  secrets.py       token get/store
  trust.py         site normalisation, host check, preflight, id validation
  actionlog.py     ActionLog
  services/workload.py  services/init.py  services/doctor.py
  jira/adapter.py  jira/rest.py  jira/fake.py
  cli/commands.py  cli/main.py  cli/render.py
  tui/app.py  tui/console.py  tui/tui_ui.py
tests/conftest.py  (autouse isolation)  tests/fixtures/*.json
```

---

## Slice 0 — Command engine proof of concept

### Task 1: Project scaffold, test isolation, errors and models

**Files:**
- Create: `pyproject.toml`, `src/jbench/__init__.py`, `src/jbench/__main__.py`, `src/jbench/errors.py`, `src/jbench/models.py`, `tests/conftest.py`; append `.venv/`, `__pycache__/` to `.gitignore`
- Test: `tests/test_errors.py`, `tests/test_models.py`, `tests/test_isolation.py`

**Interfaces:**
- Produces:
  - `ExitCode(IntEnum)`: `OK=0, INTERNAL=1, USAGE=2, NEEDS_INPUT=3, AUTH=4, PERMISSION=5, NOT_FOUND=6, CONFLICT=7, REJECTED=8, PARTIAL=9, UNKNOWN_OUTCOME=10, NETWORK=11, ACKED_DETAILS_UNAVAILABLE=12, INTERRUPTED=130`
  - `JbenchError(Exception)`: `__init__(self, code: ExitCode, category: str, message: str, **extra)`; attrs `code, category, message, extra`. `NeedsInput(message)` → `NEEDS_INPUT`, `"needs_input"`. `Cancelled(message="cancelled")` → `INTERRUPTED`, `"cancelled"`.
  - Pydantic (frozen): `Project(id, key, name)`; `IssueRef(key, summary="", relation="")`; `Issue(id, key, summary, status, status_category: Literal["new","indeterminate","done","unknown"], issue_type, hierarchy_level: int | None, project: Project, parent: IssueRef | None = None, assignee_account_id: str | None = None, creator_account_id: str | None = None, updated: datetime, subtasks: list[IssueRef] = [], links: list[IssueRef] = [])`; `Identity(site_host, cloud_id, account_id, display_name)`; `SearchPage(issues: list[Issue], next_page_token: str | None, is_last: bool)`.
  - `tests/conftest.py` autouse fixture `_isolate(monkeypatch, tmp_path)`: (a) patches `socket.socket.connect` / `connect_ex` and `socket.create_connection` to raise `RuntimeError("network blocked in tests")` for any non-loopback address; (b) `keyring.set_keyring(<in-memory backend class defined in conftest>)`; (c) patches `platformdirs.user_config_dir`, `user_cache_dir`, `user_data_dir` to return subdirs of `tmp_path` (product code must call them as `platformdirs.user_*_dir(...)` at call time); (d) clears `JBENCH_*` env vars. Fixture `respx_mock` usage elsewhere sets `assert_all_mocked=True`.
- pyproject: `[project.scripts] jbench = "jbench.cli.main:run"`; `[dependency-groups] dev = [...]`; pytest `asyncio_mode = "auto"`; `click>=8.1,<9`; textual pinned `~=` to the resolved minor.

- [ ] **Step 1: Write failing tests** — `test_exit_codes_match_contract` (every value); `test_needs_input_and_cancelled_codes`; `test_issue_minimal` (defaults); `test_network_blocked` (`httpx.get("https://example.atlassian.net")` raises); `test_keyring_isolated` (`keyring.get_password("jbench","x")` is None and set/get roundtrips in memory); `test_platformdirs_redirected` (`platformdirs.user_config_dir("jbench")` is under `tmp_path`).
- [ ] **Step 2: Run** `uv run pytest -v` — FAIL (imports).
- [ ] **Step 3: Implement** the files above; `__version__ = "0.1.0"`.
- [ ] **Step 4: Run** `uv sync && uv run pytest -v` — PASS.
- [ ] **Step 5: Commit** `feat: project scaffold, test isolation, exit codes and core models`

### Task 2: Requests, results, Ui port, AppContext, Executor, FakeJira

**Files:**
- Create: `src/jbench/requests.py`, `results.py`, `ui.py`, `context.py`, `executor.py`, `jira/__init__.py`, `jira/adapter.py`, `jira/fake.py`, `services/__init__.py`, `services/workload.py`
- Test: `tests/test_executor.py`, `tests/test_tty_ui.py`, `tests/jira/test_fake.py`

**Interfaces:**
- Consumes: Task 1.
- Produces:
  - `requests.py`: base `CommandRequest(BaseModel)` with `needs: ClassVar[Literal["none","config","adapter"]]`. `ShowRequest(key)` adapter; `ListRequest(created=False, projects: list[str]=[])` adapter; `SearchRequest(text)` adapter; `ProjectsRequest(all=False)` adapter; `OpenRequest(ref)` adapter; `LogRequest(limit=50)` config; `LogClearRequest(force=False)` config; `DoctorRequest()` none; `InitRequest(site: str|None=None, email: str|None=None, token_env: str|None=None, scoped: bool|None=None, yes=False, import_jira_cli=False)` none; `VersionRequest()` none.
  - `results.py`: `IssueDetail(issue)`; `IssueList(issues, complete: bool, truncated: bool = False, title: str)`; `ProjectList(projects)`; `Opened(url)`; `Check(name, ok: bool, detail: str, code: ExitCode | None = None)`; `DoctorReport(checks)` with property `exit_code` = first failing check's `code` (default `INTERNAL`) else `OK`; `LogLines(lines)`; `InitDone(identity, warnings: list[str] = [])`; `HelpText(text)`; `Message(text)`; alias `Result`.
  - `ui.py`: `Ui(Protocol)`: `interactive: bool`; `async choose(title, options: list[str]) -> int`; `async ask_text(prompt, secret=False) -> str`; `async confirm(prompt) -> bool`. Esc/abort raises `Cancelled`. `TtyUi(interactive: bool)`: non-interactive → every method raises `NeedsInput(prompt)`; interactive → `click.prompt`/`click.confirm` with `err=True`, `hide_input=secret`, run via `asyncio.to_thread`.
  - `jira/adapter.py`: `JiraAdapter(Protocol)`: `async myself() -> tuple[str, str]`; `async get_issue(key) -> Issue`; `async get_project(key) -> Project`; `async search(jql, page_token=None, max_results=100) -> SearchPage`; `async list_projects(start_at=0) -> tuple[list[Project], bool]`.
  - `jira/fake.py`: `FakeJira(issues, projects, account_id="557058:00000000-0000-0000-0000-0000000000aa", display_name="Example User", delay=0.0, blocking_delay=0.0, page_size=100)`. `search`: if `jql` in `self.jql_results: dict[str, list[Issue]]` use it; else filter by `creator_account_id == account_id` when `"creator = currentUser()"` in jql, else `assignee_account_id == account_id` when `"assignee = currentUser()"`, and substring on `text ~ "<t>"`; paginates by `page_size` with opaque tokens. `fail_next(method, error)`, `fail_on_page(n, error)`. `blocking_delay` uses `time.sleep` (to expose event-loop blocking). Not-found → `JbenchError(NOT_FOUND, "not_found", ...)`.
  - `context.py`: `AppContext(config_loader=…, token_getter=…, adapter_factory=…, env=os.environ)`; `config_or_none() -> Config | None`; `require_config() -> Config` (None → `JbenchError(USAGE, "not_configured", "jbench is not configured — run `jbench init`")`); `async adapter() -> JiraAdapter` (lazy, cached; token fetched via `asyncio.to_thread` on first call only); `actionlog() -> ActionLog`; `classmethod for_tests(adapter, config=None, actionlog=None)`. Config/token/ActionLog loaders are wired in Tasks 8, 11, 12 (default loaders until then raise `not_configured`).
  - `executor.py`: `Executor(ctx: AppContext)`; `register(request_type: type[CommandRequest], handler: Callable[[CommandRequest, AppContext, Ui], Awaitable[Result]]) -> None`; `async run(request, ui) -> Result` — enforces `request.needs` (`config` → `ctx.require_config()` first) then dispatches; unknown type → `JbenchError(INTERNAL, ...)`. Module-level `default_executor(ctx)` registers all product handlers.
  - `services/workload.py`: `WorkloadService(adapter, capabilities: dict[str,bool] | None = None)`; `async show(key) -> IssueDetail` (more in Task 11).

- [ ] **Step 1: Write failing tests** — `test_executor_show_returns_detail`; `test_executor_show_not_found`; `test_executor_needs_config_raises_not_configured` (`LogRequest` with no config → `USAGE`, category `not_configured`); `test_executor_register_custom_handler`; `test_tty_ui_noninteractive_raises_needs_input` (all three methods); `test_fake_filters_assignee_vs_creator`; `test_fake_paginates`.
- [ ] **Step 2: Run** `uv run pytest tests/test_executor.py tests/test_tty_ui.py tests/jira -v` — FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: command requests, lazy app context, executor and ui port`

### Task 3: Click parse layer, standalone main, provisional renderer

**Files:**
- Create: `src/jbench/cli/__init__.py`, `cli/commands.py`, `cli/main.py`, `cli/render.py`
- Test: `tests/cli/test_parse.py`, `tests/cli/test_main.py`

**Interfaces:**
- Consumes: Task 2.
- Produces:
  - `commands.py`: Click group `cli` with a custom help option (no echo; help is returned). A decorator `common_options` adds `--links [auto|always|never]` and `--no-input` to **every** command (accepted after the subcommand); read commands also get `--json`/`--csv`. Callbacks only return a `CommandRequest`. `@dataclass Parsed(request: CommandRequest | None, help: HelpText | None, output: Literal["human","json","csv"], links: str | None, no_input: bool)`. `parse_line(args: list[str]) -> Parsed`: bad args → `JbenchError(USAGE, "usage", msg)`; `help`, `--help`, `<cmd> --help` → `Parsed.help` via `ctx.get_help()`; writes nothing to stdout/stderr. `def wants_json(args) -> bool` pre-scans for `--json` so usage errors can be rendered as JSON. `def split_line(line: str) -> list[str]` = `shlex.split` with `ValueError` → `JbenchError(USAGE, "usage", "unbalanced quotes")`.
  - Commands now: `show KEY`, `--version` (→ `VersionRequest`).
  - `main.py`: `main(argv=None, ctx_factory: Callable[[], AppContext] | None = None, stdin_tty=None, stdout_tty=None) -> int`. Interactive iff stdin and stdout are TTYs and not `--no-input`. Flow: parse → `asyncio.run(default_executor(ctx).run(req, TtyUi(interactive)))` → `render(...)` to stdout → exit code from result (`IssueList.complete is False` → 9; `DoctorReport.exit_code`; else 0). `JbenchError` → `render_error` to stderr, return `code`. `KeyboardInterrupt` → stderr `interrupted`, 130. Other exceptions → one stderr line, 1 (traceback only with `JBENCH_DEBUG=1`). `run()` → `sys.exit(main())`. **Must not import `textual`** (checked by test).
  - `render.py` (provisional; Task 7 completes): `render(result, output, site: str | None, links: bool) -> str` handling `HelpText`, `Message`, `IssueDetail` (plain key/summary/status), `VersionRequest` result `Message("jbench 0.1.0")`; `render_error(err, as_json) -> str` (JSON `{"error": {"code", "category", "message", **extra}}`).

- [ ] **Step 1: Write failing tests** — `test_parse_show`; `test_parse_options_after_subcommand` (`["show","DEMO-1","--no-input","--links","never"]` → `no_input` True, links `"never"`); `test_parse_help_no_output(capsys)`; `test_parse_usage_error`; `test_split_line_unbalanced_quote`; `test_main_show_json_error_on_stderr` (returns 6, stdout empty, JSON error code 6); `test_main_usage_error_json` (`["show","--json"]` → stderr JSON with code 2); `test_main_not_configured_exit2` (default ctx, no config → 2, message mentions `jbench init`); `test_keyboard_interrupt_exit_130`; `test_version`; `test_help_does_not_import_textual` (subprocess `python -c "import sys; from jbench.cli.main import main; main(['--help']); print('textual' in sys.modules)"` prints `False`).
- [ ] **Step 2: Run** `uv run pytest tests/cli -v` — FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: click parse layer, standalone entry point and exit codes`

### Task 4: Textual PoC — console dispatch, overlay prompt, cancellation, live navigation

**Files:**
- Create: `src/jbench/tui/__init__.py`, `tui/app.py`, `tui/console.py`, `tui/tui_ui.py`
- Test: `tests/tui/test_poc.py`

**Interfaces:**
- Consumes: `split_line`, `parse_line`, `default_executor`, `AppContext.for_tests`, `FakeJira`, `render(..., links=False)`.
- Produces:
  - `JbenchApp(App)`: `__init__(self, ctx: AppContext)`; composes placeholder board (`ListView` of issue keys, id `board`) above `Console` (id `console`).
  - `Console(Widget)`: `Input` subclass (id `console-input`) with a **priority** `ctrl+c` binding → cancel; `RichLog` (id `console-output`). Submit → `split_line` → `parse_line` → run executor in an async worker (group `command`). **While a command runs, a new submission is rejected** with log line `busy: a command is running (ctrl+c to cancel)` and the input is kept. Output written as `rich.text.Text` built from `render(...)` strings via `Text(...)` (never `Text.from_markup`). Cancel → worker cancelled, any open prompt modal dismissed, log `cancelled`.
  - `TuiUi(Ui)`: `interactive=True`; `choose` pushes `ModalScreen[int | None]` with `OptionList` and awaits dismissal (`push_screen_wait` from the worker); Esc → `None` → raises `Cancelled`.
  - Test-only command `poc-prompt` registered in the test module (Click command on `cli` + `executor.register`), removed after the test.

- [ ] **Step 1: Write failing Pilot tests** (`app.run_test(size=(100,24))`; waits use `pilot.pause()` loops on conditions with a generous 10 s cap, no fixed sub-second deadlines):
  - `test_console_help`; `test_console_usage_error_keeps_running`; `test_console_unbalanced_quote_is_usage_error`;
  - `test_console_async_command` (`FakeJira(delay=0.2)`);
  - `test_overlay_prompt` (down+enter → `picked 1`); `test_overlay_escape_cancels` (Esc → `cancelled`, no modal left on stack);
  - `test_cancel_while_prompt_open` (ctrl+c with modal open → modal dismissed, `cancelled`);
  - `test_cancel_running_command` (`FakeJira(delay=30)`, ctrl+c → `cancelled` logged before the delay elapses);
  - `test_second_command_rejected_while_busy` (input text retained);
  - `test_navigation_during_command` (`FakeJira(delay=2)`) and `test_navigation_during_blocking_adapter` (`FakeJira(blocking_delay=2)` called through `asyncio.to_thread` by the handler → board highlight changes before completion);
  - `test_console_renders_markup_literally` (summary `"[bold]x[/bold] [@click=app.quit]y[/]"` shown verbatim; clicking it does not exit).
- [ ] **Step 2: Run** `uv run pytest tests/tui/test_poc.py -v` — FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: textual console proof of concept on shared executor`

### Task 5: Record the command-engine verdict

**Files:** Create `docs/decisions/0001-command-engine.md`

- [ ] **Step 1:** `uv run pytest -v` — all PASS.
- [ ] **Step 2:** Record: context (design §4.1), each PoC case and result, Click/Textual versions used, verdict (**Click confined to parsing: confirmed**, or **argparse fallback** keeping `Parsed`/`Executor`/`Ui` interfaces), the busy-rejection decision, and any interface adjustments.
- [ ] **Step 3:** If any interface named in this plan changes, stop and report to the human before Task 6.
- [ ] **Step 4: Commit** `docs: command engine proof-of-concept verdict`

---

## Slice 1 — Init and read-only cross-project CLI

### Task 6: Sanitizer, URL resolver, OSC 8, link mode

**Files:** Create `src/jbench/links.py`; Test `tests/test_links.py`

**Interfaces:**
- Produces:
  - `sanitize(text: str) -> str`: `\n`, `\r`, `\t`, U+2028, U+2029 → space; drop `Cc` chars, U+FEFF, U+061C, U+200E, U+200F, U+202A–U+202E, U+2066–U+2069.
  - `issue_url(site, key) -> str | None`, `project_url(site, key) -> str | None` → `https://{site}/browse/{key}` when key and site match the regexes, else `None`. Site must be the configured browser host, never `api.atlassian.com`.
  - `osc8(url, text) -> str` → `"\x1b]8;;" + url + "\x1b\\" + text + "\x1b]8;;\x1b\\"`.
  - `resolve_link_mode(flag: str | None, env: Mapping[str,str], config_mode: str | None) -> Literal["auto","always","never"]` (flag > `JBENCH_LINKS` > config > `auto`; invalid env value ignored).
  - `links_enabled(mode, is_tty: bool, env) -> bool`: `always` True; `never` False; `auto` False unless `is_tty`, `TERM != "dumb"`, no `TMUX`/`STY`, `TERM` not starting `screen`/`tmux`, and one of `TERM_PROGRAM in {"iTerm.app","WezTerm","vscode","ghostty"}`, `KITTY_WINDOW_ID`, `WT_SESSION`, `VTE_VERSION >= 5000`.
  - `fit(text, width) -> str` using `rich.cells.cell_len` (truncate with `…`, pad with spaces).

- [ ] **Step 1: Write failing tests** — `test_sanitize_strips_osc8_injection` (`"a\x1b]8;;https://evil.example\x07b\x1b]8;;\x07c"` → no `\x1b`/`\x07`); `test_sanitize_bidi_and_separators`; `test_sanitize_keeps_markup_text`; `test_issue_url_valid` / `_invalid_key` / `_invalid_site` (`"evil.com"`, `"api.atlassian.com"` → None); `test_osc8_format`; parametrized `test_link_mode_precedence`; parametrized `test_links_enabled` (tmux, dumb, non-tty, kitty, WT); `test_fit_cjk` (`fit("日本語テキスト", 6)` → cell width 6, ends `…`).
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: sanitizer, jira url resolver and osc8 links`

### Task 7: Output renderers (human, JSON, CSV)

**Files:** Modify `src/jbench/cli/render.py`; Test `tests/cli/test_render.py`

**Interfaces:**
- Produces full `render(result, output, site, links) -> str`:
  - Human `IssueList`: per project header `KEY  Name` (both linked via `project_url` when `links`), rows `  {key:<12} {status:<14} {summary}` (via `fit`), key and summary linked via `issue_url`; trailer `(partial result)` when `complete is False`, `(showing first N results)` when `truncated`. `IssueDetail`: key, summary, status, type, project, parent, subtasks, links — each reference linked. Also `ProjectList`, `Opened`, `DoctorReport` (`✓`/`✗` name — detail), `LogLines`, `InitDone` (+ warnings), `HelpText`, `Message`.
  - JSON `IssueList`: `{"complete": bool, "truncated": bool, "issues": [{key, url, summary, status, status_category, type, project: {key, name, url}, parent: {key, url} | null, updated}]}`; `IssueDetail` same object plus `subtasks`, `links` arrays of `{key, summary, relation, url}`.
  - CSV columns `key,project,status,status_category,type,summary,url,parent,updated`; any cell starting with `=`, `+`, `-`, `@`, `\t`, `\r` is prefixed with `'` (formula-injection guard).
  - JSON/CSV never call `osc8`.

- [ ] **Step 1: Write failing tests** — `test_human_list_links_exact_urls` (5 issues across DEMO/OPS/WEB, `links=True`: extract all OSC 8 URLs; multiset equals 5×2 issue URLs + 3×2 project URLs, each for its own entity); `test_human_list_no_links_when_disabled`; `test_json_has_no_escape_and_urls`; `test_csv_header_no_escape_and_formula_guard` (summary `=HYPERLINK(...)` → `'=HYPERLINK(...)`); `test_human_list_wide_chars` (CJK, emoji, 300 chars: summary column starts at same cell offset on every row; OSC 8 opens == closes); `test_partial_and_truncated_trailers`.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: human, json and csv renderers with jira links`

### Task 8: Config, identity paths, secrets

**Files:** Create `src/jbench/config.py`, `src/jbench/secrets.py`; Modify `src/jbench/context.py` (wire default `config_loader`, `token_getter`); Test `tests/test_config.py`, `tests/test_secrets.py`

**Interfaces:**
- Produces:
  - `Config(BaseModel)`: `site_host, api_base, token_type: Literal["classic","scoped"], email, cloud_id, account_id, display_name, token_env: str = "JBENCH_API_TOKEN", links: Literal["auto","always","never"] = "auto", capabilities: dict[str,bool] = {}`; validators enforce site/cloud/account regexes; property `identity`.
  - `config_path() -> Path` (`platformdirs.user_config_dir("jbench") / "config.toml"`); `load_config() -> Config | None` (missing → None; invalid TOML/schema → `JbenchError(USAGE, "config_invalid", "<path> is invalid: …; run `jbench init`")`); `save_config(cfg)` (atomic temp + `os.replace`, tomli-w).
  - `identity_dir(kind: Literal["cache","data"], identity) -> Path` → `platformdirs.user_{kind}_dir("jbench") / f"{cloud_id}-{account_id.replace(':','_')}"`, created 0700.
  - `secrets.get_token(cfg, env=os.environ) -> str`: env `cfg.token_env` if set, else `keyring.get_password("jbench", f"{cloud_id}:{account_id}")`; none → `JbenchError(AUTH, "no_token", ...)`; any `keyring.errors.KeyringError` → `JbenchError(AUTH, "keychain_unavailable", "OS keychain unavailable; set JBENCH_API_TOKEN instead")`. `store_token(identity, token)`, `delete_token(identity)` with the same mapping.

- [ ] **Step 1: Write failing tests** — `test_config_roundtrip`; `test_corrupt_config`; `test_config_rejects_path_traversal_ids` (cloud_id `"../x"` → validation error); `test_identity_dir_colon_account` (account with `:` → dir name contains `_`, no `:`; two accounts same cloud → different dirs; mode 0700 on POSIX); `test_token_env_wins`; `test_token_from_keychain`; `test_keychain_unavailable` (backend raising `KeyringError` → `AUTH`, mentions `JBENCH_API_TOKEN`); `test_config_never_contains_token`.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: config, identity-scoped paths and token storage`

### Task 9: Destination trust and REST client foundation

**Files:** Create `src/jbench/trust.py`, `src/jbench/jira/rest.py` (client + error mapping); Test `tests/test_trust.py`, `tests/jira/test_rest_client.py`; Fixtures `tenant_info.json` (`{"cloudId": "00000000-0000-0000-0000-000000000001"}`), `server_info.json` (`{"baseUrl": "https://example.atlassian.net", ...}`)

**Interfaces:**
- Produces:
  - `normalize_site(raw) -> str` (lowercase host; accepts bare host, trailing slash, path); `http://` → `JbenchError(USAGE, "insecure_url", ...)`; host failing the site regex → `JbenchError(AUTH, "untrusted_host", "only <name>.atlassian.net Jira Cloud sites are supported")`.
  - `validate_cloud_id(s) -> str`, `validate_account_id(s) -> str` (regexes; failure → `JbenchError(AUTH, "invalid_identity", ...)`).
  - `async preflight(host, client: httpx.AsyncClient) -> str` — unauthenticated `GET https://{host}/_edge/tenant_info` → validated cloudId; `GET https://{host}/rest/api/3/serverInfo` → `baseUrl` host must equal `host` (else `AUTH "preflight_failed"`); connect/DNS/timeout → `NETWORK`.
  - `api_base(host, token_type, cloud_id) -> str` → `https://{host}` or `https://api.atlassian.com/ex/jira/{cloud_id}` (cloud_id validated).
  - `RestJira(api_base, email, token, transport=None, on_auth_failure: Callable[[int], None] | None = None)`; `async _request(method, path, *, idempotent: bool, **kw) -> Any` — Basic auth, `follow_redirects=False`, timeout 20 s. Mapping: 3xx → `AUTH "redirect_refused"`; 401 → `AUTH` (calls `on_auth_failure(401)`); 403 → `PERMISSION`; 404 → `NOT_FOUND`; 400 → `REJECTED` (sanitized `errorMessages`/`errors`); 409 → `CONFLICT`; 429 → if `idempotent`: wait `Retry-After` (cap 30 s, max 3 attempts) then `NETWORK "rate_limited"`, else `NETWORK "rate_limited"` immediately (429 means not processed); `httpx.ConnectError`/`ConnectTimeout` → `NETWORK` (not sent); other `TransportError`/`ReadTimeout`/5xx → `NETWORK` if `idempotent`, else `UNKNOWN_OUTCOME "unknown_outcome"`. No automatic retry of non-idempotent requests, ever.

- [ ] **Step 1: Write failing tests** — `test_normalize_site_variants`; `test_http_is_usage_error`; `test_untrusted_host_refused`; `test_preflight_ok` / `_baseurl_mismatch` / `_invalid_cloud_id` / `_dns_failure_is_network`; `test_api_base_scoped`; `test_redirect_not_followed` (302 → `evil.example` never requested); parametrized `test_status_mapping`; `test_429_retry_only_when_idempotent`; `test_read_timeout_nonidempotent_is_unknown_outcome`; `test_connect_error_is_network_not_sent`; `test_on_auth_failure_called`; `test_auth_header_never_in_error_message`.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: destination trust checks and rest client error mapping`

### Task 10: REST read endpoints and shared adapter contract

**Files:** Modify `src/jbench/jira/rest.py`, `jira/fake.py`; Test `tests/jira/test_contract.py` (parametrized over `RestJira`+respx and `FakeJira`), `tests/jira/test_mapping.py`; Fixtures `issue_full.json`, `issue_sparse.json`, `search_page1.json`, `search_page2.json`, `project.json`, `projects_page1.json`, `myself.json` (synthetic; timestamps in `2026-12-13T17:02:11.123+0000` form)

**Interfaces:**
- Produces (all `idempotent=True`):
  - `myself()` → `GET /rest/api/3/myself` → `(validate_account_id(accountId), sanitize(displayName))`.
  - `get_issue(key)` → `GET /rest/api/3/issue/{key}?fields=summary,status,issuetype,project,parent,assignee,creator,updated,subtasks,issuelinks`.
  - `get_project(key)` → `GET /rest/api/3/project/{key}`.
  - `search(jql, page_token, max_results)` → `POST /rest/api/3/search/jql` body `{"jql", "fields": [summary,status,issuetype,project,parent,assignee,creator,updated], "maxResults"}` plus `"nextPageToken"` only when given → `SearchPage(issues, nextPageToken, isLast)`.
  - `list_projects(start_at)` → `GET /rest/api/3/project/search?startAt=&maxResults=50` → `(projects, isLast)`.
  - `issue_from_json(data) -> Issue`: unknown/`"undefined"` category → `"unknown"`; missing `hierarchyLevel` → None; null assignee/creator/parent → None; timestamps parsed with `datetime.strptime(..., "%Y-%m-%dT%H:%M:%S.%f%z")` (fallback without `.%f`); every string sanitized. `project_from_json` sanitizes name.

- [ ] **Step 1: Write failing tests** — contract (both adapters): `test_get_issue`, `test_get_issue_not_found`, `test_get_project`, `test_search_pages_until_last`, `test_list_projects_is_last`, `test_myself`; mapping: `test_issue_from_full_payload`, `test_issue_from_sparse_payload`, `test_mapping_sanitizes_all_strings` (summary, project name, display name); REST-only: `test_first_search_request_omits_next_page_token`.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: jira read endpoints with shared adapter contract`

### Task 11: Workload service and read commands

**Files:** Modify `src/jbench/services/workload.py`, `executor.py`, `context.py` (default `adapter_factory` = `RestJira(cfg.api_base, cfg.email, get_token(cfg), on_auth_failure=<actionlog hook from Task 12, no-op until then>)`), `cli/commands.py`, `cli/main.py`; Test `tests/services/test_workload.py`, `tests/cli/test_read_commands.py`

**Interfaces:**
- Produces on `WorkloadService`:
  - Constants: `DONE_WINDOW = "statusCategoryChangedDate >= -7d"`, `DONE_WINDOW_FALLBACK = "resolutiondate >= -7d"`. `def board_jql(created: bool, projects: list[str], done_window: str) -> str` → `"{who} = currentUser() AND (statusCategory != Done OR {done_window})" + (" AND project in (A, B)" if projects) + " ORDER BY updated DESC"` (`who` = `creator` or `assignee`; project keys validated by regex else `USAGE`).
  - `async list_issues(created, projects) -> IssueList`: done window from `capabilities.get("done_window_field", True)`; loop pages until `is_last` or no token; guards: repeated token or > 100 pages → stop, `complete=False`; de-duplicate by id. Page 1 failure → raise. Later page: `NETWORK` → return `complete=False` with collected issues; `AUTH`/`PERMISSION` → raise. A `REJECTED` error whose message mentions `statusCategoryChangedDate` → retry once with fallback and report `capabilities_changed={"done_window_field": False}` on the result for the caller to persist.
  - `async search(text) -> IssueList`: `text ~ "<escaped>" ORDER BY updated DESC`, one page of 50; `truncated = not is_last`; escaping: `\` → `\\`, `"` → `\"`; if text matches issue key regex, prepend `get_issue` (ignore `NOT_FOUND`).
  - `async projects(all) -> ProjectList`: `all` pages `list_projects`; else unique projects of assigned + created lists by issue count desc.
  - `async open(ref, site) -> Opened`: issue key → `get_issue` → `issue_url`; project key → `get_project` → `project_url`; invalid → `USAGE`; `webbrowser.open` via `asyncio.to_thread`.
- `main` persists `capabilities_changed` into config (`save_config`) when present. Commands: `list [--created] [-p KEY]...`, `search TEXT`, `show KEY`, `projects [--all]`, `open REF` (with `--json/--csv` on read commands). Render receives `site=cfg.site_host` and `links=links_enabled(resolve_link_mode(...), stdout_tty, env)`.

- [ ] **Step 1: Write failing tests** — `test_board_jql_exact` (assigned, created, `-p DEMO -p OPS`: exact strings incl. project clause before `ORDER BY`); `test_list_created_uses_creator` (assignee ≠ creator fixtures); `test_list_partial_on_later_page_network_failure` (exit 9, page-1 issues printed); `test_list_auth_failure_on_page2_exit4`; `test_list_repeated_token_guard`; `test_done_window_fallback_persisted` (second run sends fallback JQL first); `test_search_escapes_quotes` (input `a"b\c` → JQL contains `text ~ "a\"b\\c"` as raw characters); `test_search_truncated_flag`; `test_search_key_direct_hit`; `test_projects_relevant_order`; `test_open_issue_and_project` (monkeypatched `webbrowser.open` receives exact URLs); `test_open_rejects_invalid_ref`; `test_cli_list_json_no_escape` (`stdout_tty=True`, `--json`); `test_cli_list_no_input_flag_never_prompts`; `test_scoped_config_links_use_site` (scoped config with gateway api_base → URLs use `example.atlassian.net`).
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: cross-project list, search, show, projects and open`

### Task 12: Action log, retention, `log` and `log clear`

**Files:** Create `src/jbench/actionlog.py`; Modify `executor.py`, `context.py` (wire `actionlog()` and the `on_auth_failure` hook), `cli/commands.py`; Test `tests/test_actionlog.py`

**Interfaces:**
- Produces:
  - `ActionLog(path: Path, retention_days: int = 90, clock: Callable[[], datetime] = utcnow)`.
  - `append(op, action, state, **fields) -> None`: line `"{ts} op={op} action={action} state={state} k=v…"`, ts `%Y-%m-%dT%H:%M:%SZ`; values sanitized, quoted when containing space/`=`/`"` (escape `\` and `"`), `None` → `-`; keys matching `token|password|authorization|secret` (case-insensitive) → `ValueError`. Append-open, `flush` + `os.fsync`; file 0600. Concurrency: POSIX `O_APPEND`; Windows `msvcrt.locking` on `<path>.lock` around the write.
  - `parse(line) -> dict[str,str]`; `lines(limit) -> list[str]`; `unresolved_ops() -> list[str]` (ops whose last state ∈ {`sent`,`unknown`}).
  - `prune() -> int`: drop lines older than retention **except** all lines of unresolved ops; atomic rewrite (temp + `os.replace`); called by `AppContext.actionlog()` once per process.
  - `clear(force: bool) -> None`: unresolved ops and not `force` → `JbenchError(USAGE, "unresolved_ops", "N unresolved operations; see `jbench log pending` or use --force")`.
  - `new_op_id() -> str`: 10 chars, Crockford base32, first 6 from milliseconds since epoch (sortable), last 4 random.
  - Location `identity_dir("data", identity) / "actions.log"`. `on_auth_failure(401)` → `append(new_op_id(), "auth", "failed", status=401)`.
- Commands: `log [--limit N]` → `LogLines`; `log clear [--force]` → `Message`.

- [ ] **Step 1: Write failing tests** — `test_append_format` (fixed clock: exactly `2026-12-13T17:02:11Z op=01JF7Q8M00 action=create state=sent project=DEMO summary="Draft rollback steps"`); `test_parse_roundtrip_quotes_and_backslashes`; `test_newlines_sanitized`; `test_secret_keys_rejected`; `test_file_mode_0600`; `test_prune_keeps_unresolved_and_recent` (lines 100 days old for a confirmed op removed; 100-day-old `sent` op kept); `test_clear_refuses_with_unresolved` / `_force`; `test_op_ids_sortable_and_unique`; `test_auth_failure_logged` (RestJira 401 via respx → log has `action=auth state=failed status=401`); `test_log_command_shows_last_lines`.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: action log with retention, auth events, log and log clear`

### Task 13: `jbench init`

**Files:** Create `src/jbench/services/init.py`; Modify `executor.py`, `cli/commands.py`; Test `tests/services/test_init.py`

**Interfaces:**
- Consumes: `trust.*`, `RestJira`, `config.*`, `secrets.*`, `ActionLog`, `Ui`, `WorkloadService.board_jql`.
- Produces: `InitService(http_transport=None, env=os.environ, jira_cli_config: Path | None = None)`; `async run(req: InitRequest, ui) -> InitDone`. Order (design §8.1):
  1. Notice: Jira Cloud only.
  2. Site from `--site`, jira-cli import, or prompt. Import (`--import-jira-cli`): read `JIRA_CONFIG_FILE` or `~/.config/.jira/.config.yml` with `yaml.safe_load`; use only `server`, `login`; if `installation` is `Local` or `auth_type` is `bearer` → `JbenchError(USAGE, "unsupported_import", ...)`. Everything else ignored.
  3. `normalize_site` (refuses non-`atlassian.net` before any request) → `preflight`.
  4. Email; token type (classic/scoped; `--scoped` flag or prompt); token from env var `--token-env` (recorded as `token_env`) or hidden prompt — held in memory.
  5. `RestJira(api_base(...)).myself()` → validated account; capability probe: `search(board_jql(False, [], DONE_WINDOW), max_results=1)`; on `REJECTED` mentioning the field retry with fallback and set `capabilities["done_window_field"] = False`. Probe failure other than that → abort (nothing saved).
  6. **Commit** (only now): `store_token` (unless env mode) → `save_config`. If `store_token` fails → abort with its error; nothing saved. If the identity changed from a previous config, interactively offer to `delete_token(old_identity)`.
  7. `ActionLog.append(op, "identity", "verified", account=..., site=...)`; failure here → add warning to `InitDone.warnings` (config stays committed).
  8. Print a one-line note that board columns follow Jira status categories and where per-project mapping can be edited in `config.toml`.
  - Never prompts for a project. Non-interactive with missing site/email/token → `NEEDS_INPUT`.

- [ ] **Step 1: Write failing tests** — `test_init_noninteractive_classic`; `test_init_scoped_uses_gateway`; `test_init_refuses_untrusted_host_with_zero_requests` (respx records no request of any kind); `test_init_failed_verify_keeps_previous_config` (pre-existing config + keychain unchanged after 401); `test_init_probe_failure_saves_nothing`; `test_init_keychain_unavailable_at_commit` (exit 4, no config file written); `test_init_missing_values_noninteractive_exit3`; `test_import_jira_cli_reads_only_server_login` (synthetic yml with `api_token` and `*_cmd` keys → neither value appears in config); `test_import_rejects_local_installation`; `test_init_never_asks_for_project`; `test_init_logs_identity_event`; `test_init_log_failure_is_warning`; `test_init_colon_account_id` (account `557058:…` works end-to-end).
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: guided init with trust checks and staged identity commit`

### Task 14: `jbench doctor` and identity verification

**Files:** Create `src/jbench/services/doctor.py`; Modify `services/__init__.py`, `executor.py`, `cli/commands.py`; Test `tests/services/test_doctor.py`

**Interfaces:**
- Produces:
  - `async verify_identity(adapter, cfg, log: ActionLog) -> None` in `services/__init__.py`: `myself()` account ≠ `cfg.account_id` → `log.append(new_op_id(), "identity", "mismatch", expected=..., actual=...)` and raise `JbenchError(AUTH, "identity_mismatch", "token belongs to a different account — run `jbench init`")`. Used by doctor now; by writes (slice 3) and TUI start (slice 2).
  - `DoctorService(ctx).run() -> DoctorReport` (request `needs="none"`), checks in order, each with `code` on failure: config present/valid (`USAGE`); token source `env:<NAME>` or `keychain` — availability only, never value (`AUTH`); connectivity + `verify_identity` (`NETWORK`/`AUTH`); capabilities; effective link mode; file locations (config, cache dir, data dir, action log). Later checks report "skipped" when an earlier one failed.

- [ ] **Step 1: Write failing tests** — `test_doctor_all_ok`; `test_doctor_identity_mismatch_exit4`; `test_doctor_never_prints_token` (human and JSON); `test_doctor_no_config_exit2`; `test_doctor_keychain_unavailable_exit4`.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: doctor diagnostics and identity verification`

### Task 15: Public hygiene, docs, CI

**Files:** Create `LICENSE` (MIT, "jbench contributors"), `README.md`, `CONTRIBUTING.md`, `SECURITY.md`, `docs/troubleshooting.md`, `docs/verification-register.md`, `docs/support-matrix.md`, `.github/workflows/ci.yml`, `tests/test_hygiene.py`

**Interfaces:**
- Verification register: `| ID | Fact | Status | Source | Used by |`, seeded with every design §7.1 row plus: `/search/jql` returns `isLast`; `statusCategory.key` may be `undefined`; `text ~` escaping/Lucene specials (assumed); `reconcileIssues` on `/search/jql` (assumed, candidate for slices 2–3); custom-domain sites (unsupported); `--allow-host` (deferred); perf section. Statuses: documented / community / assumed / verified-synthetic / verified-live / unsupported-deferred.
- Support matrix: design §11 terminals and shells, every cell "not yet verified".
- README: install (`uv tool install`, `pipx`), init (classic vs scoped, keychain vs `JBENCH_API_TOKEN`), commands, exit codes, `--links` precedence, data locations and clearing (config, action log, `log clear`), synthetic examples. CONTRIBUTING: uv workflow, tests, no live Jira, synthetic data. SECURITY: reporting, token handling, action-log contents. Troubleshooting: keychain unavailable, untrusted host, 401, identity mismatch.
- CI: matrix `ubuntu-latest, macos-latest, windows-latest` × Python `3.12, 3.13`: `uv sync --group dev`, `uv run ruff check`, `uv run pytest`; job `openspec validate --all` via the OpenSpec npm package (builder confirms package name; if unavailable in CI, document the local check).

- [ ] **Step 1: Write failing test** `test_no_real_hosts_or_emails` — scans `git ls-files` text files: `*.atlassian.net` hosts must be `example.atlassian.net` or `example-b.atlassian.net`; emails must be `@example.com`, `@example.org` or `noreply@anthropic.com`.
- [ ] **Step 2: Run** `uv run pytest tests/test_hygiene.py -v`; fix any offending file until PASS.
- [ ] **Step 3: Write** docs and CI.
- [ ] **Step 4: Run** `uv run pytest -v && uv run ruff check` — PASS.
- [ ] **Step 5: Commit** `docs: license, readme, security, verification register, support matrix and ci`

### Task 16: Slice 1 acceptance verification

**Files:** Create `tests/acceptance/test_slice1.py`, `tests/perf/bench_cli.py`, `tests/perf/fake_launcher.py`

- [ ] **Step 1: Write acceptance tests** (fake adapter / respx only):
  - `test_ac1_init_then_list_without_default_project` — init non-interactively (respx), then `main(["list"])` with the real default `AppContext` (respx) works; config has no project field; monkeypatched `shutil.which` is never called with `"jira"` or `"acli"`. Host refusal and redirect parts of AC1: covered by `test_init_refuses_untrusted_host_with_zero_requests` (Task 13) and `test_redirect_not_followed` (Task 9) — re-run here by node ID.
  - `test_ac2_list_links_and_clean_structured` — exact URL multiset (as Task 7) through `main`; `--json`, `--csv`, non-TTY human output contain no `\x1b`.
  - `test_ac3_second_site_no_code_change` — configs for `example.atlassian.net` and `example-b.atlassian.net` produce their own URLs.
  - `test_ac3_same_site_two_accounts_isolated_log` — account B's `log` shows none of account A's lines; data dirs differ. **Scope note:** cache and history isolation are verified in slice 2 (they are created there).
  - `test_ac3_wrong_account_token_exit4` — `doctor` → 4.
- [ ] **Step 2: Run** `uv run pytest tests/acceptance -v` — PASS (fix gaps in the owning module).
- [ ] **Step 3: Benchmark** `uv run python tests/perf/bench_cli.py` — 3 warm-ups + 20 cold subprocess runs of `jbench --help` and of `fake_launcher.py list` (dataset M: 200 issues/30 projects in FakeJira); print p95; targets `--help` ≤ 500 ms, `list` ≤ 1.0 s; record in the register's perf section. A miss is reported to the human, not a test failure.
- [ ] **Step 4: Run** `uv run pytest -v && uv run ruff check && openspec validate jbench-mvp` — all PASS/valid.
- [ ] **Step 5: Manual check request** — ask the human to click one issue link and one project link from `jbench list` in their terminal against mock output (`fake_launcher.py list --links always`) and record the result in `docs/support-matrix.md`.
- [ ] **Step 6: Commit** `test: slice 1 acceptance and cli performance baseline`

---

## Roadmap — Slices 2–4 (detailed plans written after Task 5's verdict)

**Slice 2 — Split workspace** (design §3, §4.6, §5.3; AC4–AC6b, **plus AC3 cache and history isolation**)
Snapshot cache per identity (`cache.py`, `cache clear`, written only after `verify_identity`); store with ordering/collection rules (consider `reconcileIssues` if verified); board (lanes × status-category columns, post-it + compact, grouping rule, collapse, pins first, empty lanes hidden); focus layers, keymap, footer hints, `?` help; console history/completion/history search/privacy; modes, resize, small-terminal fallbacks; preview with numbered references; right-click context menu; background refresh (60 s, backoff), stale/partial header; identity check at start; semantic colour roles, theme override, `NO_COLOR`; `webbrowser.open` must not hand the terminal to a text-mode browser while the TUI runs (detect and show URL instead); snapshot tests at 120×40, 100×24, 80×24, 60×15; then the taste/Impeccable pass in a real terminal.

**Slice 3 — Capture** (design §3.6, §4.3–4.5, §6.5–6.7; AC7–AC9)
Writes through `_request(..., idempotent=False)` (no retries; ambiguous failures → `unknown`); create with `properties` marker, createmeta, operation states; `JBENCH_CONTEXT`/`context`; destination resolution with no fall-through; inbox (offered in `init`); picker; inline editors with session-kept text; assignee modes; field-support matrix and loop guard; recovery scan, `log pending`, `reconcile`, duplicate guard; command echo; `verify_identity` before writes.

**Slice 4 — Transitions, project selection, `jb`** (design §3.7, §6.5, §8.3; AC10–AC11)
`status`/`done`, transition picker with required fields, transition reconciliation (`observed`); pins/aliases/recents ranking and alias collision rules (offered in `init`); `shell install|uninstall` (offered in `init`) with detection boundary, preview-and-confirm and modified-block protection.

---

## Requirements Traceability (CLAUDE.md → spec → slice/AC)

| CLAUDE.md requirement | OpenSpec capability | Slice / AC | Status |
|---|---|---|---|
| `jbench` canonical, `jb` optional, safe conflict detection | onboarding-identity | 4 / AC11 | planned |
| No-arg launches split workspace; modes, resize, preserve state | workspace | 2 / AC5 | planned |
| Commands run in console without prefix; same definitions/services | command-line-contract | 0 (PoC), 2 / AC4 | planned |
| Standalone CLI scripting | command-line-contract | 1 (exit codes, streams, `--no-input`), 3 (writes) | planned |
| Board and console share live state; external refresh policy | workspace, workload-view | 2 / AC6a | planned |
| Project discovery: assigned/created, pins, recency, search | workload-view, task-capture | 1 (`projects`, `search`), 4 (pins/aliases/recents) | planned |
| Selection vs filter vs context; visible destination | workspace, task-capture | 2, 3 / AC7 | planned |
| Lane create inherits project; card action inherits parent; conflicts rejected | task-capture | 3 / AC7 | planned |
| Unknown ownership policy (picker + optional inbox, no drafts) | task-capture | 3 | planned |
| Required fields asked minimally; input preserved | task-capture | 3 / AC8 | planned |
| Assigned vs created views | workload-view | 1 | planned |
| Clickable Jira references in CLI and TUI; keyboard equivalents | jira-links-output | 1 / AC2, 2 / AC6b | planned |
| OSC 8 + detection/override + plain fallback; clean structured output | jira-links-output | 1 / AC2 | planned |
| Sanitize untrusted text and URLs | jira-links-output | 1 (adapter boundary, CSV guard), 0/2 (literal rendering) | planned |
| Keyboard-first, mouse-capable, text state indicators | workspace | 2 | planned |
| Collapsible/pinnable lanes, filtering, compact/expanded cards | workspace | 2 | planned |
| Completion, help, scrollable output, history + privacy | command-line-contract | 2 | planned |
| Visual status changes (keyboard and mouse) | workflow-transitions, workspace | 2 (context menu), 4 / AC10 | planned |
| Drag and drop evaluated | — | deferred (design §3.5) | accepted deferral |
| Non-blocking network; pending/confirmed/failed/stale/uncertain states | write-safety, workload-view | 0 (PoC), 2, 3 / AC9 | planned |
| Measurable performance targets | — | 1 (CLI baseline), 2 (TUI) | planned |
| Replaceable adapter; direct REST chosen; no JiraCLI dependency | — | 1 | planned |
| Normalized columns; valid transitions only; unmapped fallback | workload-view, workflow-transitions | 2, 4 | planned |
| Project reassignment separate and validated | — | deferred (design §1) | accepted deferral |
| Pagination, rate limits, auth expiry, network failure, partial failures | workload-view, write-safety | 1 (reads), 2, 3 | planned |
| Uncertain writes reconciled; no duplicates | write-safety | 1 (client mapping), 3 / AC9 | planned |
| Cloud first; tested support matrix | — | 1 (register + matrix) | planned |
| Guided init; no default project; optional jira-cli import | onboarding-identity | 1 / AC1 | planned |
| Init optional offers: pins, aliases, inbox, `jb` | onboarding-identity | 3 (inbox), 4 (pins, aliases, `jb`) | planned |
| Workflow mappings offered at init | — | 1 (default explained); mapping UI deferred (design §6.8) | accepted deferral |
| Platform dirs; secrets separate; noninteractive setup; reconfiguration; diagnostics | onboarding-identity | 1 | planned |
| Identity isolation of cache/history/log (AC3) | onboarding-identity | 1 (log), 2 (cache, history) | planned |
| macOS/Linux/Windows with documented limits | — | 1 (CI), manual matrix | planned |
| No hardcoded people/orgs/hosts; synthetic fixtures; license; contribution docs | — | 1 (hygiene test, MIT, CONTRIBUTING, SECURITY) | planned |
| History/cache privacy, retention, clearing; no telemetry | command-line-contract, write-safety | 1 (action log retention/clear), 2 (history/cache) | planned |
| No live Jira writes without approval | — | all (autouse isolation, Global Constraints) | enforced |
| Personal focus | — | deferred (product owner) | accepted deferral |
| Every Jira action logged (product owner, 2026-12-13) | write-safety | 1 (log, auth events), 3 (writes, recovery) | planned |
| Non-`atlassian.net` hosts via `--allow-host` | onboarding-identity | deferred (plan review P11) | accepted deferral — confirmed by product owner 2026-12-14 |

---

## Plan review disposition (revision 1 → 2)

Independent review (fresh agent, Opus 5.5, high effort): no BLOCKER, 6 MAJOR, 12 MINOR, 4 OBSERVATION. All accepted.

| ID | Resolution |
|---|---|
| P1 | `AppContext` with lazy config/token/adapter; `needs` per request; doctor/init outside adapter path; `DoctorReport.exit_code` (Tasks 2, 3, 8, 11, 14) |
| P2 | cloud/account ID validation; `:`→`_` dir encoding; colon fixture IDs (Global, Tasks 8, 9, 13) |
| P3 | AC3 split: log in slice 1, cache/history in slice 2 exit criteria (Task 16, roadmap, traceability) |
| P4 | Retention prune, `log clear`, 401 events, Windows lock in Task 12 |
| P5 | Autouse network/keyring/platformdirs isolation from Task 1; respx `assert_all_mocked` |
| P6 | `idempotent` flag; no retries for writes; ambiguous write failures → `UNKNOWN_OUTCOME` (Task 9, roadmap slice 3) |
| P7 | FakeJira JQL handling defined in Task 2; provisional renderer in Task 3; `Executor.register` |
| P8 | Busy rejection, Esc/cancel-with-modal tests, blocking-delay test, `to_thread` rule, priority ctrl+c, version pins, custom help |
| P9 | Common options on every command |
| P10 | Link precedence flag > env > config > auto; `always` is explicit exception (spec wording updated) |
| P11 | `--allow-host` deferred; design §8.1 updated |
| P12 | `http://` → 2; network failures in preflight → 11; code 4 includes destination trust (design §4.7 updated) |
| P13 | JSON usage errors via pre-scan; not-configured → 2; page-failure rules; `truncated`; `--no-input` test |
| P14 | `undefined` category, timestamp format, `isLast`, loop guard, JQL builder, persisted capability probed at init |
| P15 | CSV formula guard; sanitize at adapter boundary; U+2028/2029/FEFF |
| P16 | Init failure tests, log-failure warning, PyYAML dependency, unsupported jira-cli configs, broad `KeyringError` |
| P17 | Hygiene allowlist matches fixtures; event-driven Pilot waits; dependency groups |
| P18 | AC1 references, exact URL multiset, manual click-through step, scoped-link test, `--version`, CONTRIBUTING/SECURITY/troubleshooting, init offers in roadmap, no-textual-import test |
| P19 | `rich.cells.cell_len`; `get_project` for `open` |
| P20 | Offer old keychain item removal on identity change (Task 13) |
| P21 | `reconcileIssues` added to register as assumed; noted for slice 2 |
| P22 | Text-browser hazard and cache-after-verify in slice 2 roadmap; custom domains unsupported in register |
