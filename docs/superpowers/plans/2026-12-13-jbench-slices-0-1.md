# jbench Slices 0–1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Prove the shared command engine inside a Textual TUI (slice 0), then ship `jbench init`, `doctor` and the read-only cross-project CLI (`list`, `projects`, `search`, `show`, `open`, `log`) with safe credentials, identity scoping, Jira links and a stable scripting contract (slice 1).

**Architecture:** One Python package (`src/jbench`). Click only parses argv/console lines into typed `CommandRequest` models; one async `Executor` runs application services against a `JiraAdapter` (REST or fake); a `Ui` port handles prompts (`TtyUi` for the CLI, `TuiUi` for Textual overlays); renderers turn typed results into human/OSC 8, JSON or CSV output.

**Tech Stack:** Python ≥ 3.12, uv, Click, Textual, httpx, Pydantic v2, platformdirs, keyring, tomli-w; dev: pytest, pytest-asyncio, respx, ruff.

**Spec:** `docs/superpowers/specs/2026-12-13-jbench-design.md` (revision 2, approved). Behavioural specs: `openspec/changes/jbench-mvp/specs/`. Executors read the design sections cited in each task.

## Global Constraints

- Python floor 3.12; build with `uv`; src layout `src/jbench`, tests in `tests/`.
- Jira Cloud only; REST API v3; **no live Jira calls of any kind** — all tests use `FakeJira` or `respx` with synthetic fixtures.
- Synthetic data only: site `example.atlassian.net`, projects `DEMO`, `OPS`, `WEB`, emails `user@example.com`. No real names, orgs, hosts or paths anywhere.
- Secrets: never in config, logs, action log, history, cache, error text, fixtures. Token sources: OS keychain or env var only (no token commands).
- Untrusted Jira text: always passed through `links.sanitize()` and rendered literally (never as Rich/Textual markup).
- Exit codes (public contract, design §4.7): 0 ok, 1 internal, 2 usage, 3 input required, 4 auth/identity/trust, 5 permission, 6 not found, 7 changed in Jira, 8 rejected by validation, 9 partial, 10 outcome unknown, 11 network/safe to retry, 12 acknowledged-details-unavailable. KeyboardInterrupt → 130.
- stdout = result data only; stderr = diagnostics. `--json`/`--csv`/non-TTY output contains no `\x1b`.
- Env vars: `JBENCH_API_TOKEN` (default token var), `JBENCH_LINKS` (`auto|always|never`), `JBENCH_CONTEXT` (later slices).
- Site host regex `^[a-z0-9][a-z0-9-]*\.atlassian\.net$`; issue key regex `^[A-Z][A-Z0-9_]+-\d+$`; project key regex `^[A-Z][A-Z0-9_]+$`.
- Local files per identity under `<platformdir>/jbench/<cloudId>-<accountId>/`; dirs 0700, files 0600 (POSIX).
- Keychain service `jbench`, account `<cloudId>:<accountId>`.
- License MIT. Commit messages end with the repository's attribution line.

## Review Focus

1. **Sparse Jira payloads** (null assignee, missing `parent`, missing `statusCategory`, unknown issue type, no `hierarchyLevel`) must map without crashing — test `test_issue_from_sparse_payload` in Task 10.
2. **Wide and odd text** (CJK, emoji, 300-char summaries) in human list output must not break column alignment or OSC 8 sequences — test `test_human_list_wide_chars` in Task 7.
3. **Keychain unavailable** (headless Linux, no secret service) must give exit 4 with a hint to use `JBENCH_API_TOKEN`, not a traceback — test `test_keychain_unavailable` in Task 8.
4. **Ctrl+C during a standalone request** must exit 130 with a one-line message, no traceback — test `test_keyboard_interrupt_exit_130` in Task 3.
5. **Corrupt or hand-edited config.toml** must give a clear message naming the file and `jbench init`, exit 2 — test `test_corrupt_config` in Task 8.

---

## File Structure

```
pyproject.toml                    uv project, deps, entry points jbench=jbench.cli.main:run
LICENSE                           MIT
README.md                         install, init, usage (synthetic examples)
.github/workflows/ci.yml          pytest + ruff + openspec-free checks on ubuntu/macos/windows
docs/verification-register.md     external facts + status (design §7.1)
docs/support-matrix.md            terminals/shells, verified rows only
docs/decisions/0001-command-engine.md   slice 0 verdict
src/jbench/
  __init__.py  __main__.py
  errors.py        ExitCode, JbenchError, NeedsInput
  models.py        Project, IssueRef, Issue, Identity, SearchPage
  requests.py      CommandRequest models
  results.py       Result models
  ui.py            Ui protocol, TtyUi
  executor.py      Executor
  links.py         sanitize, resolver, osc8, link-mode detection, display_width
  config.py        Config model, paths, load/save, identity dirs
  secrets.py       token get/store
  trust.py         site normalisation, host check, preflight
  actionlog.py     ActionLog
  services/__init__.py   Services container, build_services()
  services/workload.py   WorkloadService
  services/init.py       InitService
  services/doctor.py     DoctorService
  jira/adapter.py  JiraAdapter protocol
  jira/rest.py     RestJira
  jira/fake.py     FakeJira
  cli/commands.py  Click group → CommandRequest; parse_line()
  cli/main.py      main(argv) -> int, run()
  cli/render.py    human/json/csv/error renderers
  tui/app.py       JbenchApp (slice 0 PoC shell; grown in slice 2)
  tui/console.py   Console widget
  tui/tui_ui.py    TuiUi
tests/  (mirrors modules; fixtures/ holds synthetic JSON)
```

---

## Slice 0 — Command engine proof of concept

### Task 1: Project scaffold, errors and models

**Files:**
- Create: `pyproject.toml`, `src/jbench/__init__.py`, `src/jbench/__main__.py`, `src/jbench/errors.py`, `src/jbench/models.py`, `.gitignore` (append `.venv/`, `__pycache__/`, `.DS_Store`)
- Test: `tests/test_errors.py`, `tests/test_models.py`

**Interfaces:**
- Produces:
  - `class ExitCode(IntEnum)`: `OK=0, INTERNAL=1, USAGE=2, NEEDS_INPUT=3, AUTH=4, PERMISSION=5, NOT_FOUND=6, CONFLICT=7, REJECTED=8, PARTIAL=9, UNKNOWN_OUTCOME=10, NETWORK=11, ACKED_DETAILS_UNAVAILABLE=12, INTERRUPTED=130`
  - `class JbenchError(Exception)`: `__init__(self, code: ExitCode, category: str, message: str, **extra)`; attrs `code, category, message, extra: dict`
  - `class NeedsInput(JbenchError)`: code fixed to `NEEDS_INPUT`, category `"needs_input"`
  - Pydantic (frozen): `Project(id: str, key: str, name: str)`; `IssueRef(key: str, summary: str = "", relation: str = "")`; `Issue(id: str, key: str, summary: str, status: str, status_category: Literal["new","indeterminate","done","unknown"], issue_type: str, hierarchy_level: int | None, project: Project, parent: IssueRef | None = None, assignee_account_id: str | None = None, creator_account_id: str | None = None, updated: datetime, subtasks: list[IssueRef] = [], links: list[IssueRef] = [])`; `Identity(site_host: str, cloud_id: str, account_id: str, display_name: str)`; `SearchPage(issues: list[Issue], next_page_token: str | None)`

- [ ] **Step 1: Write failing tests** — `test_exit_codes_match_contract` asserts every value above; `test_needs_input_code` asserts `NeedsInput("x").code == ExitCode.NEEDS_INPUT`; `test_issue_minimal` builds an `Issue` with only required fields and asserts defaults (`parent is None`, `subtasks == []`).
- [ ] **Step 2: Run** `uv run pytest tests/test_errors.py tests/test_models.py -v` — Expected: FAIL (import errors).
- [ ] **Step 3: Implement** `pyproject.toml` (deps listed in Tech Stack; `[project.scripts] jbench = "jbench.cli.main:run"`; pytest `asyncio_mode = "auto"`), `errors.py`, `models.py`, `__init__.py` (`__version__ = "0.1.0"`), `__main__.py` (calls `jbench.cli.main.run`).
- [ ] **Step 4: Run** `uv sync && uv run pytest tests/test_errors.py tests/test_models.py -v` — Expected: PASS.
- [ ] **Step 5: Commit** `feat: project scaffold, exit codes and core models`

### Task 2: Requests, results, Ui port, Executor, minimal FakeJira

**Files:**
- Create: `src/jbench/requests.py`, `src/jbench/results.py`, `src/jbench/ui.py`, `src/jbench/executor.py`, `src/jbench/jira/adapter.py`, `src/jbench/jira/fake.py`, `src/jbench/services/__init__.py`, `src/jbench/services/workload.py`
- Test: `tests/test_executor.py`, `tests/test_tty_ui.py`

**Interfaces:**
- Consumes: Task 1 models/errors.
- Produces:
  - `requests.py`: Pydantic base `CommandRequest`; `ShowRequest(key: str)`; `ListRequest(created: bool = False, projects: list[str] = [])`; `SearchRequest(text: str)`; `ProjectsRequest(all: bool = False)`; `OpenRequest(ref: str)`; `DoctorRequest()`; `LogRequest(limit: int = 50)`; `InitRequest(site: str | None, email: str | None, token_env: str | None, scoped: bool | None, allow_host: str | None, yes: bool, import_jira_cli: bool)`
  - `results.py`: `IssueDetail(issue: Issue)`; `IssueList(issues: list[Issue], complete: bool, title: str)`; `ProjectList(projects: list[Project])`; `Opened(url: str)`; `DoctorReport(checks: list[Check])` with `Check(name: str, ok: bool, detail: str)`; `LogLines(lines: list[str])`; `InitDone(identity: Identity)`; `HelpText(text: str)`; type alias `Result`
  - `ui.py`: `class Ui(Protocol)`: `interactive: bool`; `async def choose(self, title: str, options: list[str]) -> int`; `async def ask_text(self, prompt: str, secret: bool = False) -> str`; `async def confirm(self, prompt: str) -> bool`. `class TtyUi(Ui)`: `__init__(self, interactive: bool)`; when not interactive every method raises `NeedsInput(message=<prompt>)`; interactive uses `click.prompt`/`click.confirm` (`hide_input=secret`) on stderr.
  - `jira/adapter.py`: `class JiraAdapter(Protocol)` with async `myself() -> tuple[str, str]` (account_id, display_name), `get_issue(key: str) -> Issue`, `search(jql: str, page_token: str | None = None, max_results: int = 100) -> SearchPage`, `list_projects(start_at: int = 0) -> tuple[list[Project], bool]` (projects, is_last)
  - `jira/fake.py`: `FakeJira(issues: list[Issue], projects: list[Project], account_id: str = "acc-1", display_name: str = "Example User", delay: float = 0.0)`; `fail_next(method: str, error: Exception)`; `get_issue` raises `JbenchError(NOT_FOUND, "not_found", ...)`. `search` supports only the JQL strings defined in Task 11 plus `text ~` (filter by substring).
  - `services/__init__.py`: `@dataclass Services(adapter: JiraAdapter, workload: WorkloadService, config: Config | None = None, actionlog: ActionLog | None = None)` — `Config`/`ActionLog` are imported under `TYPE_CHECKING` (defined in Tasks 8 and 12)
  - `services/workload.py`: `WorkloadService(adapter: JiraAdapter, capabilities: dict[str, bool] | None = None)` with `async def show(self, key: str) -> IssueDetail` (others added in Task 11)
  - `executor.py`: `class Executor: __init__(self, services: Services)`; `async def run(self, request: CommandRequest, ui: Ui) -> Result` dispatching by request type (dict `type → handler`); unknown type → `JbenchError(INTERNAL, ...)`

- [ ] **Step 1: Write failing tests** — `test_executor_show_returns_detail` (FakeJira with DEMO-1 → `IssueDetail.issue.key == "DEMO-1"`); `test_executor_show_not_found` raises `JbenchError` with `code == NOT_FOUND`; `test_tty_ui_noninteractive_raises_needs_input` for `choose`, `ask_text`, `confirm`.
- [ ] **Step 2: Run** `uv run pytest tests/test_executor.py tests/test_tty_ui.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** the files above.
- [ ] **Step 4: Run** same command — Expected: PASS.
- [ ] **Step 5: Commit** `feat: command requests, executor and Ui port`

### Task 3: Click parse layer and standalone main

**Files:**
- Create: `src/jbench/cli/__init__.py`, `src/jbench/cli/commands.py`, `src/jbench/cli/main.py`, `src/jbench/cli/render.py` (error rendering only in this task)
- Test: `tests/cli/test_parse.py`, `tests/cli/test_main.py`

**Interfaces:**
- Consumes: Task 2 requests/results/executor/TtyUi.
- Produces:
  - `commands.py`: Click group `cli` (global options `--links [auto|always|never]`, `--no-input`; per-command `--json`/`--csv` on read commands) whose callbacks **only return** a `CommandRequest` and never print. `@dataclass Parsed(request: CommandRequest | None, help: HelpText | None, output: Literal["human","json","csv"], links: str, no_input: bool)`. `def parse_line(args: list[str]) -> Parsed` — raises `JbenchError(USAGE, "usage", <click message>)` on bad args; `--help`/`help [cmd]` → `Parsed.help` with text from `ctx.get_help()`. Must not write to stdout/stderr (verified by `capsys`).
  - `main.py`: `def main(argv: list[str] | None = None, services_factory: Callable[[], Services] | None = None, stdin_tty: bool | None = None, stdout_tty: bool | None = None) -> int` — interactive iff both TTYs and not `--no-input`; runs `asyncio.run(Executor(services).run(req, TtyUi(interactive)))`; renders result to stdout; `JbenchError` → `render_error` to stderr, return `code`; `KeyboardInterrupt` → stderr `"interrupted"`, return 130; unexpected exception → stderr one line + return 1 (traceback only with `JBENCH_DEBUG=1`). `def run() -> None: sys.exit(main())`.
  - `render.py`: `def render_error(err: JbenchError, as_json: bool) -> str` — JSON form `{"error": {"code": int, "category": str, "message": str, **extra}}`.
- Commands registered now: `show KEY`. (Others added by later tasks with the same pattern.)

- [ ] **Step 1: Write failing tests**
  - `test_parse_show` → `Parsed.request == ShowRequest(key="DEMO-1")`.
  - `test_parse_help_no_output(capsys)` → `parse_line(["--help"]).help.text` contains `"show"`; `capsys.readouterr()` both empty.
  - `test_parse_usage_error` → `parse_line(["show"])` raises `JbenchError` with `code == USAGE`.
  - `test_main_show_json_error_on_stderr(capsys)` → `main(["show","NOPE-1","--json"], services_factory=fake)` returns 6; stdout empty; `json.loads(stderr)["error"]["code"] == 6`.
  - `test_keyboard_interrupt_exit_130` → services whose adapter raises `KeyboardInterrupt` → `main(...) == 130`, stderr has no `"Traceback"`.
- [ ] **Step 2: Run** `uv run pytest tests/cli -v` — Expected: FAIL.
- [ ] **Step 3: Implement** the files above.
- [ ] **Step 4: Run** `uv run pytest tests/cli -v` — Expected: PASS.
- [ ] **Step 5: Commit** `feat: click parse layer and standalone entry point`

### Task 4: Textual PoC — console dispatch, overlay prompt, cancellation, live navigation

**Files:**
- Create: `src/jbench/tui/__init__.py`, `src/jbench/tui/app.py`, `src/jbench/tui/console.py`, `src/jbench/tui/tui_ui.py`
- Test: `tests/tui/test_poc.py`

**Interfaces:**
- Consumes: `parse_line`, `Executor`, `Services`, `FakeJira`, `Ui`.
- Produces:
  - `JbenchApp(App)`: `__init__(self, services: Services)`; composes a placeholder board (`ListView` of issue keys from `FakeJira`, id `board`) above `Console` (id `console`).
  - `Console(Widget)`: `Input` (id `console-input`) + `RichLog` (id `console-output`); on submit: `shlex.split` → `parse_line` → run `Executor.run(req, TuiUi(app))` in an async worker (`exclusive=True`, group `command`); writes results/errors to the log as `rich.text.Text` objects (never markup strings). `ctrl+c` while focused cancels the `command` worker and logs `"cancelled"`.
  - `TuiUi(Ui)`: `interactive = True`; `choose` pushes a `ModalScreen[int]` with an `OptionList` and awaits dismissal; `ask_text`/`confirm` analogous.
- Test-only command: in `tests/tui/test_poc.py` register a Click command `poc-prompt` on `cli` returning a `PocPromptRequest` and an executor handler that calls `ui.choose("Pick", ["a","b"])` and returns `HelpText(text=f"picked {i}")` (fixture adds/removes it; product code unchanged).

- [ ] **Step 1: Write failing Pilot tests** (`app.run_test(size=(100,24))`):
  - `test_console_help` — type `help` + enter → output log contains `"show"`.
  - `test_console_usage_error` — `show` + enter → log contains usage message; app still running.
  - `test_console_async_command` — `show DEMO-1` with `FakeJira(delay=0.2)` → log eventually contains `"DEMO-1"`.
  - `test_overlay_prompt` — `poc-prompt` + enter → modal visible; press `down`, `enter` → log contains `"picked 1"`.
  - `test_cancel_running_command` — `FakeJira(delay=5)`, `show DEMO-1`, press `ctrl+c` → log contains `"cancelled"` within 1 s.
  - `test_navigation_during_command` — `FakeJira(delay=2)`, start `show DEMO-1`, focus board, press `down` → board highlighted index changes before command completes.
  - `test_console_renders_markup_literally` — FakeJira issue summary `"[bold]x[/bold] [@click=app.quit]y[/]"` → `show` output contains that exact text and app keeps running after clicking it.
- [ ] **Step 2: Run** `uv run pytest tests/tui/test_poc.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** the files above.
- [ ] **Step 4: Run** same — Expected: PASS.
- [ ] **Step 5: Commit** `feat: textual console proof of concept on shared executor`

### Task 5: Record the command-engine verdict

**Files:**
- Create: `docs/decisions/0001-command-engine.md`

- [ ] **Step 1:** Run `uv run pytest -v` — Expected: all Task 1–4 tests PASS.
- [ ] **Step 2:** Write the decision record: context (design §4.1), the seven PoC cases and their result, verdict **Click confined to parsing: confirmed** or, if any case needed Click to write to the terminal or block the loop, **fallback to argparse** with the same `Parsed`/`Executor` interfaces, plus any interface adjustments later tasks must use.
- [ ] **Step 3:** If the verdict changes an interface named in this plan, stop and report to the human before continuing (plan revision needed).
- [ ] **Step 4: Commit** `docs: command engine proof-of-concept verdict`

---

## Slice 1 — Init and read-only cross-project CLI

### Task 6: Sanitizer, URL resolver, OSC 8, link-mode detection, display width

**Files:**
- Create: `src/jbench/links.py`
- Test: `tests/test_links.py`

**Interfaces:**
- Produces:
  - `def sanitize(text: str) -> str` — replace `\n`, `\r`, `\t` with a space; drop every char with `unicodedata.category == "Cc"` and U+061C, U+200E, U+200F, U+202A–U+202E, U+2066–U+2069.
  - `def issue_url(site: str, key: str) -> str | None` → `f"https://{site}/browse/{key}"` iff key matches issue regex and `site` matches host regex, else `None`.
  - `def project_url(site: str, key: str) -> str | None` → `f"https://{site}/browse/{key}"` under the project regex (provisional — register entry).
  - `def osc8(url: str, text: str) -> str` → `"\x1b]8;;" + url + "\x1b\\" + text + "\x1b]8;;\x1b\\"`.
  - `def links_enabled(mode: Literal["auto","always","never"], is_tty: bool, env: Mapping[str,str]) -> bool` — `always`→True, `never`→False; `auto`: False unless `is_tty`, `TERM != "dumb"`, no `TMUX`/`STY` and `TERM` not starting with `screen`/`tmux`, and one of `TERM_PROGRAM in {"iTerm.app","WezTerm","vscode","ghostty"}`, `KITTY_WINDOW_ID`, `WT_SESSION`, `VTE_VERSION >= 5000`. `JBENCH_LINKS` overrides `mode` when set.
  - `def display_width(text: str) -> int` (East Asian W/F = 2, combining = 0) and `def fit(text: str, width: int) -> str` (truncate with `…`, pad with spaces).

- [ ] **Step 1: Write failing tests** — `test_sanitize_strips_osc8_injection` (input `"a\x1b]8;;https://evil.example\x07b\x1b]8;;\x07c"` → no `\x1b`, no `\x07`); `test_sanitize_bidi`; `test_sanitize_keeps_markup_text` (`"[bold]x"` unchanged); `test_issue_url_valid`/`_invalid_key`/`_invalid_site` (`"evil.com"` → None); `test_osc8_format`; parametrized `test_links_enabled` covering tmux, dumb, non-tty, kitty, override env; `test_fit_cjk` (`fit("日本語テキスト", 6)` has display width 6 and ends with `…`).
- [ ] **Step 2: Run** `uv run pytest tests/test_links.py -v` — FAIL.
- [ ] **Step 3: Implement** `links.py`.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: sanitizer, jira url resolver and osc8 links`

### Task 7: Output renderers (human, JSON, CSV)

**Files:**
- Modify: `src/jbench/cli/render.py`
- Test: `tests/cli/test_render.py`

**Interfaces:**
- Consumes: `links.*`, results.
- Produces: `def render(result: Result, output: Literal["human","json","csv"], site: str | None, links: bool) -> str`.
  - Human `IssueList`: per project a header line `KEY  Name` (each linked via `project_url` when `links`), then rows `  {key:<12} {status:<14} {summary}` using `fit`, key and summary linked via `issue_url`; trailer `"(partial result)"` when `complete is False`. `IssueDetail`: key, summary, status, type, project, parent, subtasks, links — each reference linked. `ProjectList`, `Opened`, `DoctorReport` (`✓`/`✗` + name + detail), `LogLines`, `HelpText`, `InitDone`.
  - JSON `IssueList`: `{"complete": bool, "issues": [issue_json]}` with `issue_json = {key, url, summary, status, status_category, type, project: {key, name, url}, parent: {key, url} | null, updated}`.
  - CSV columns: `key,project,status,status_category,type,summary,url,parent,updated`.
  - All Jira strings pass through `sanitize` before output; JSON/CSV never call `osc8`.

- [ ] **Step 1: Write failing tests** — `test_human_list_links_five_issues_three_projects` (5 issues across DEMO/OPS/WEB, `links=True`: count of `"\x1b]8;;https://example.atlassian.net/browse/"` equals 5 keys + 5 titles + 3 project keys + 3 project names = 16); `test_human_list_no_links_when_disabled` (no `\x1b`); `test_json_has_no_escape_and_urls`; `test_csv_header_and_no_escape`; `test_human_list_wide_chars` (CJK+emoji+300-char summaries: every row has the same display width up to the summary column and each OSC 8 open has a matching close); `test_partial_trailer`.
- [ ] **Step 2: Run** `uv run pytest tests/cli/test_render.py -v` — FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: human, json and csv renderers with jira links`

### Task 8: Config, paths, identity directories, secrets

**Files:**
- Create: `src/jbench/config.py`, `src/jbench/secrets.py`
- Test: `tests/test_config.py`, `tests/test_secrets.py`

**Interfaces:**
- Produces:
  - `class Config(BaseModel)`: `site_host: str; api_base: str; token_type: Literal["classic","scoped"]; email: str; cloud_id: str; account_id: str; display_name: str; token_env: str = "JBENCH_API_TOKEN"; allow_hosts: list[str] = []; links: Literal["auto","always","never"] = "auto"; capabilities: dict[str, bool] = {}`. Property `identity -> Identity`.
  - `def config_path() -> Path` (`platformdirs.user_config_dir("jbench")/config.toml`); `def load_config() -> Config | None` (missing → None; invalid TOML or schema → `JbenchError(USAGE, "config_invalid", "<path> is invalid: …; run `jbench init`")`); `def save_config(cfg: Config) -> None` (atomic write via temp file + `os.replace`, tomli-w).
  - `def identity_dir(kind: Literal["cache","data"], identity: Identity) -> Path` → `<user_{kind}_dir("jbench")>/<cloud_id>-<account_id>`, created 0700.
  - `secrets.py`: `def get_token(cfg: Config, env: Mapping[str,str] = os.environ) -> str` — env var `cfg.token_env` if set, else `keyring.get_password("jbench", f"{cloud_id}:{account_id}")`; none → `JbenchError(AUTH, "no_token", ...)`; keyring backend error → `JbenchError(AUTH, "keychain_unavailable", "OS keychain unavailable; set JBENCH_API_TOKEN instead")`. `def store_token(identity: Identity, token: str) -> None` (same error mapping).

- [ ] **Step 1: Write failing tests** (platformdirs redirected to `tmp_path` via monkeypatch; keyring replaced by an in-memory backend) — `test_config_roundtrip`; `test_corrupt_config` (garbage file → `USAGE`, message contains path and `jbench init`); `test_identity_dirs_are_separate_and_0700` (two account IDs, same cloud → different dirs; mode check skipped on Windows); `test_token_env_wins`; `test_token_from_keychain`; `test_keychain_unavailable` (backend raising `keyring.errors.NoKeyringError` → `AUTH`, message mentions `JBENCH_API_TOKEN`); `test_config_never_contains_token` (save after store → file text lacks token).
- [ ] **Step 2: Run** `uv run pytest tests/test_config.py tests/test_secrets.py -v` — FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: config, identity-scoped paths and token storage`

### Task 9: Destination trust and REST client foundation

**Files:**
- Create: `src/jbench/trust.py`, `src/jbench/jira/rest.py` (client + error mapping only)
- Test: `tests/test_trust.py`, `tests/jira/test_rest_client.py`
- Fixtures: `tests/fixtures/tenant_info.json` (`{"cloudId": "00000000-0000-0000-0000-000000000001"}`), `tests/fixtures/server_info.json` (`baseUrl: "https://example.atlassian.net"`)

**Interfaces:**
- Produces:
  - `def normalize_site(raw: str) -> str` → lowercase host only (accepts `example.atlassian.net`, `https://Example.atlassian.net/`, `https://example.atlassian.net/jira/your-work`); `http://` → `JbenchError(AUTH, "insecure_url", ...)`.
  - `def check_host(host: str, allow_hosts: list[str]) -> None` → raises `JbenchError(AUTH, "untrusted_host", "... use --allow-host")` unless regex match or in `allow_hosts`.
  - `async def preflight(host: str, client: httpx.AsyncClient) -> str` — unauthenticated `GET https://{host}/_edge/tenant_info` → cloudId; `GET https://{host}/rest/api/3/serverInfo` → `baseUrl` host must equal `host`; mismatch/any failure → `JbenchError(AUTH, "preflight_failed", ...)`. Returns cloud_id.
  - `def api_base(host: str, token_type: str, cloud_id: str) -> str` → `https://{host}` or `https://api.atlassian.com/ex/jira/{cloud_id}`.
  - `class RestJira`: `__init__(self, api_base: str, email: str, token: str, transport: httpx.AsyncBaseTransport | None = None)`; internal `async def _request(self, method: str, path: str, **kw) -> Any` with Basic auth, `follow_redirects=False`, timeout 20 s. Mapping: 3xx → `AUTH "redirect_refused"` (credentials not forwarded); 401 → `AUTH`; 403 → `PERMISSION`; 404 → `NOT_FOUND`; 400 → `REJECTED` (Jira `errorMessages`/`errors` sanitized into message); 409 → `CONFLICT`; 429 → wait `Retry-After` (cap 30 s, max 3 attempts) then `NETWORK "rate_limited"`; 5xx, `httpx.TransportError`, timeouts → `NETWORK`.

- [ ] **Step 1: Write failing tests** — `test_normalize_site_variants`; `test_http_rejected`; `test_check_host_rejects_other` / `_allows_override`; `test_preflight_ok` / `_baseurl_mismatch` (respx); `test_api_base_scoped`; `test_redirect_not_followed` (respx 302 to `https://evil.example/` → `AUTH`, and respx asserts no call to `evil.example`); parametrized `test_status_mapping` for 401/403/404/400/409/500; `test_429_retry_after` (first 429 `Retry-After: 0`, then 200 → success, 2 calls); `test_auth_header_never_in_error_message`.
- [ ] **Step 2: Run** `uv run pytest tests/test_trust.py tests/jira/test_rest_client.py -v` — FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: destination trust checks and rest client error mapping`

### Task 10: REST read endpoints and shared adapter contract

**Files:**
- Modify: `src/jbench/jira/rest.py`, `src/jbench/jira/fake.py`
- Test: `tests/jira/test_contract.py` (parametrized over `RestJira`+respx and `FakeJira`), `tests/jira/test_mapping.py`
- Fixtures: `tests/fixtures/issue_full.json`, `issue_sparse.json`, `search_page1.json`, `search_page2.json`, `projects_page1.json`, `myself.json` (all synthetic, shaped from Atlassian v3 reference)

**Interfaces:**
- Produces on `RestJira` (and `FakeJira` equivalents):
  - `myself()` → `GET /rest/api/3/myself` → `(accountId, displayName)`.
  - `get_issue(key)` → `GET /rest/api/3/issue/{key}?fields=summary,status,issuetype,project,parent,assignee,creator,updated,subtasks,issuelinks`.
  - `search(jql, page_token, max_results)` → `POST /rest/api/3/search/jql` body `{"jql", "fields": [<same list minus subtasks,issuelinks>], "maxResults", "nextPageToken"?}` (omit `nextPageToken` on first page) → `SearchPage`.
  - `list_projects(start_at)` → `GET /rest/api/3/project/search?startAt=&maxResults=50` → `(projects, isLast)`.
  - `def issue_from_json(data: dict) -> Issue` in `rest.py` — tolerant: missing `statusCategory` → `"unknown"`, missing `hierarchyLevel` → `None`, null assignee/creator/parent → `None`; all strings sanitized.
  - `FakeJira` gains `fail_after_pages(n: int, error: JbenchError)` for pagination failure tests.

- [ ] **Step 1: Write failing tests** — contract (both adapters): `test_get_issue`, `test_get_issue_not_found`, `test_search_pages_until_no_token` (two pages → caller loop collects all), `test_list_projects_is_last`; mapping: `test_issue_from_full_payload`, `test_issue_from_sparse_payload` (Review Focus 1), `test_mapping_sanitizes_summary`; REST-only: `test_first_search_request_omits_next_page_token`.
- [ ] **Step 2: Run** `uv run pytest tests/jira -v` — FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: jira read endpoints with shared adapter contract`

### Task 11: Workload service and read commands

**Files:**
- Modify: `src/jbench/services/workload.py`, `src/jbench/executor.py`, `src/jbench/cli/commands.py`, `src/jbench/services/__init__.py`
- Test: `tests/services/test_workload.py`, `tests/cli/test_read_commands.py`

**Interfaces:**
- Consumes: adapters, renderers, `Config.capabilities`.
- Produces on `WorkloadService(adapter, capabilities: dict[str,bool])`:
  - JQL constants: `DONE_WINDOW = "statusCategoryChangedDate >= -7d"`, fallback `DONE_WINDOW_FALLBACK = "resolutiondate >= -7d"`; `ASSIGNED_JQL = "assignee = currentUser() AND (statusCategory != Done OR {done}) ORDER BY updated DESC"`; `CREATED_JQL` same with `creator = currentUser()`.
  - `async def list_issues(self, created: bool, projects: list[str]) -> IssueList` — collects all pages; de-duplicates by issue id; `projects` adds `AND project in (<validated keys>)`; a page failure → `IssueList(complete=False)` with issues so far; a `REJECTED` error mentioning `statusCategoryChangedDate` → retry once with fallback and set `capabilities["done_window_field"] = False`.
  - `async def search(self, text: str) -> IssueList` — `text ~ "<escaped>" ORDER BY updated DESC`, one page of 50; escape `\` and `"`; if `text` matches issue key regex, prepend `get_issue` result (ignore NOT_FOUND).
  - `async def projects(self, all: bool) -> ProjectList` — `all`: page through `list_projects`; else unique projects of assigned + created lists ordered by issue count desc.
  - `async def open(self, ref: str, site: str) -> Opened` — issue key → `get_issue` then `issue_url`; project key → must appear in `list_projects` pages → `project_url`; calls `webbrowser.open(url)`; invalid ref → `USAGE`.
- Commands: `list [--created] [-p KEY]... [--json|--csv]`, `search TEXT [--json|--csv]`, `show KEY [--json]`, `projects [--all] [--json|--csv]`, `open REF`. `main()` returns `PARTIAL` (9) when an `IssueList.complete` is False, after printing results.
- `build_services(config: Config) -> Services` constructs `RestJira` via `get_token` and `api_base`.

- [ ] **Step 1: Write failing tests** — `test_list_assigned_jql`; `test_list_created_uses_creator` (fixtures where assignee, creator differ: issue appears only in matching view); `test_list_partial_on_page_failure` (exit 9, issues from page 1 printed); `test_done_window_fallback`; `test_search_escapes_quotes` (`'a"b\\c'` → JQL contains `a\"b\\\\c`); `test_search_key_direct_hit`; `test_projects_relevant_order`; `test_open_issue_calls_browser` (monkeypatched `webbrowser.open`); `test_open_rejects_invalid_ref`; CLI: `test_cli_list_json_no_escape` with `stdout_tty=True` and `--json`.
- [ ] **Step 2: Run** `uv run pytest tests/services tests/cli -v` — FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: cross-project list, search, show, projects and open`

### Task 12: Action log and `log` command

**Files:**
- Create: `src/jbench/actionlog.py`
- Modify: `src/jbench/executor.py`, `src/jbench/cli/commands.py`
- Test: `tests/test_actionlog.py`

**Interfaces:**
- Produces:
  - `class ActionLog`: `__init__(self, path: Path, retention_days: int = 90)`; `def append(self, op: str, action: str, state: str, **fields: str | int | None) -> None` — line `"{ts} op={op} action={action} state={state} k=v…"`, `ts` UTC `%Y-%m-%dT%H:%M:%SZ`; values sanitized, quoted with `"` when containing space, `=` or `"`, escaping `\` and `"`; `None` → `-`; file opened append, `flush` + `os.fsync` per line; created 0600. Keys named `token`, `password`, `authorization` (any case) → `ValueError`.
  - `def lines(self, limit: int) -> list[str]`; `def parse(line: str) -> dict[str, str]` (module function).
  - `def new_op_id() -> str` (time-ordered, 8+ chars, e.g. ULID-like base32 of time + random).
  - Location: `identity_dir("data", identity) / "actions.log"`.
- Command: `log [--limit N]` → `LogLines`.

- [ ] **Step 1: Write failing tests** — `test_append_format` (exact line for fixed clock: `2026-12-13T17:02:11Z op=01JF7Q8M action=create state=sent project=DEMO summary="Draft rollback steps"`); `test_parse_roundtrip_quotes_and_backslashes`; `test_newlines_sanitized`; `test_secret_keys_rejected`; `test_file_mode_0600` (POSIX); `test_log_command_shows_last_lines`.
- [ ] **Step 2: Run** `uv run pytest tests/test_actionlog.py -v` — FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: append-only action log and log command`

### Task 13: `jbench init` (interactive, non-interactive, staged, jira-cli import)

**Files:**
- Create: `src/jbench/services/init.py`
- Modify: `src/jbench/executor.py`, `src/jbench/cli/commands.py`
- Test: `tests/services/test_init.py`

**Interfaces:**
- Consumes: `trust.*`, `RestJira`, `config.*`, `secrets.*`, `ActionLog`, `Ui`.
- Produces: `class InitService`: `__init__(self, http_transport: httpx.AsyncBaseTransport | None = None, env: Mapping[str,str] = os.environ, jira_cli_config: Path | None = None)`; `async def run(self, req: InitRequest, ui: Ui) -> InitDone`.
  - Order (design §8.1): Cloud-only notice → site (`--site` or prompt; with `--import-jira-cli` read `server`, `login`, auth type from `JIRA_CONFIG_FILE` or `~/.config/.jira/.config.yml`, ignoring every other key) → `normalize_site` + `check_host` → `preflight` → email → token type (classic/scoped) → token from env var `--token-env` or hidden prompt (held in memory) → `RestJira(api_base(...)).myself()` → capability probe `search("assignee = currentUser()", max_results=1)` → **commit**: `store_token` (unless env mode), `save_config`, `ActionLog.append(op, "identity", "verified", account=account_id, site=host)` → `InitDone`.
  - Any failure before commit leaves existing config and keychain untouched.
  - CLI: `init [--site] [--email] [--token-env NAME] [--scoped/--classic] [--allow-host HOST] [--yes] [--import-jira-cli]`; non-interactive with missing values → `NEEDS_INPUT`.
  - Never prompts for or offers a default project.

- [ ] **Step 1: Write failing tests** (respx, in-memory keyring, tmp platformdirs) — `test_init_noninteractive_classic`; `test_init_scoped_uses_gateway` (myself called on `https://api.atlassian.com/ex/jira/<cloudId>/rest/api/3/myself`); `test_init_refuses_untrusted_host_before_any_auth_request` (respx: zero authenticated calls); `test_init_allow_host_override`; `test_init_failed_verify_keeps_previous_config` (pre-existing config + keychain unchanged after 401); `test_init_missing_values_noninteractive_exit3`; `test_import_jira_cli_reads_only_server_login` (synthetic yml with `api_token`-like and `*_cmd` keys → not present anywhere in config); `test_init_never_asks_for_project` (scripted Ui records prompts: none mention project); `test_init_logs_identity_event`.
- [ ] **Step 2: Run** `uv run pytest tests/services/test_init.py -v` — FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: guided init with trust checks and staged identity commit`

### Task 14: `jbench doctor` and identity verification helper

**Files:**
- Create: `src/jbench/services/doctor.py`
- Modify: `src/jbench/executor.py`, `src/jbench/cli/commands.py`, `src/jbench/services/__init__.py`
- Test: `tests/services/test_doctor.py`

**Interfaces:**
- Produces:
  - `async def verify_identity(adapter: JiraAdapter, cfg: Config, log: ActionLog) -> None` (in `services/__init__.py`) — `myself()` account ≠ `cfg.account_id` → log `identity mismatch` event and raise `JbenchError(AUTH, "identity_mismatch", "token belongs to a different account — run `jbench init`")`. Used by doctor now; by writes (slice 3) and TUI start (slice 2).
  - `DoctorService.run(cfg) -> DoctorReport` checks: config present/valid; token source (`env:<NAME>` or `keychain`, never value); connectivity + identity (`verify_identity`); capabilities; links mode effective value; file locations (config, cache, data dirs, action log).

- [ ] **Step 1: Write failing tests** — `test_doctor_all_ok`; `test_doctor_identity_mismatch_exit4`; `test_doctor_never_prints_token` (token string absent from human and JSON output); `test_doctor_no_config` (one failing check suggesting `jbench init`, exit 2).
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: doctor diagnostics and identity verification`

### Task 15: Public hygiene, docs, CI

**Files:**
- Create: `LICENSE` (MIT, copyright line "jbench contributors"), `README.md`, `docs/verification-register.md`, `docs/support-matrix.md`, `.github/workflows/ci.yml`, `tests/test_hygiene.py`

**Interfaces:**
- `docs/verification-register.md`: table `| ID | Fact | Status | Source | Used by |` seeded with every row of design §7.1 (statuses: documented / community / assumed / verified-synthetic / verified-live / unsupported-deferred); slice 1 marks `verified-synthetic` only where Task 9–11 tests cover jbench's handling.
- `docs/support-matrix.md`: terminals and shells from design §11 with every cell "not yet verified".
- README: install (`uv tool install`, `pipx`), `jbench init` (classic vs scoped token, keychain vs `JBENCH_API_TOKEN`), commands, exit codes table, links/`--links`, data locations and clearing, synthetic examples only.
- CI: matrix `ubuntu-latest, macos-latest, windows-latest` × Python `3.12, 3.13`: `uv sync --all-extras`, `uv run ruff check`, `uv run pytest`; separate job `npx @fission-ai/openspec validate --all` (or skip with a note if the package name differs — builder verifies).

- [ ] **Step 1: Write failing test** `test_no_real_hosts_or_emails` — scans tracked text files (`git ls-files`) for `*.atlassian.net` hosts other than `example.atlassian.net` and emails not `@example.com`/`@example.org`/`noreply@anthropic.com` → none.
- [ ] **Step 2: Run** `uv run pytest tests/test_hygiene.py -v` — PASS or FAIL depending on content; fix any offending file.
- [ ] **Step 3: Write** the docs and CI files.
- [ ] **Step 4: Run** `uv run pytest -v && uv run ruff check` — PASS.
- [ ] **Step 5: Commit** `docs: license, readme, verification register, support matrix and ci`

### Task 16: Slice 1 acceptance verification

**Files:**
- Create: `tests/acceptance/test_slice1.py`, `tests/perf/bench_cli.py`

- [ ] **Step 1: Write acceptance tests** (fake adapter / respx only):
  - `test_ac1_init_without_default_project` — init non-interactively, then `list` works; config has no project field; no `jira`/`acli` executable lookup occurs (monkeypatched `shutil.which` records no calls).
  - `test_ac2_list_links_and_clean_structured` — 5 issues/3 projects: 16 OSC 8 links with correct URLs in human output; `--json`, `--csv`, and non-TTY human output contain no `\x1b`.
  - `test_ac3_second_site_no_code_change` — two configs (`demo-a.atlassian.net`, `demo-b.atlassian.net`) in separate tmp homes produce URLs for their own site.
  - `test_ac3_same_site_two_accounts_isolated` — action logs and data dirs differ; account B's `log` shows none of A's lines.
  - `test_ac3_wrong_account_token_exit4` — `doctor` with a token resolving to another account → 4.
- [ ] **Step 2: Run** `uv run pytest tests/acceptance -v` — Expected: PASS (fix any gap in the owning task's module).
- [ ] **Step 3: Benchmark** `uv run python tests/perf/bench_cli.py` — runs 3 warm-ups + 20 cold subprocess runs each of `jbench --help` and `list` (dataset M = 200 issues/30 projects via a fake-adapter launcher script in `tests/perf/`), prints p95. Targets: `--help` ≤ 500 ms, `list` ≤ 1.0 s. Record results in `docs/verification-register.md` (perf section); a miss is reported to the human, not a failure.
- [ ] **Step 4: Run** `uv run pytest -v && uv run ruff check` — PASS; then `openspec validate jbench-mvp` — valid.
- [ ] **Step 5: Commit** `test: slice 1 acceptance and cli performance baseline`

---

## Roadmap — Slices 2–4 (detailed plans written after Task 5's verdict)

Each becomes `docs/superpowers/plans/YYYY-MM-DD-jbench-slice-N.md`, following this plan's conventions.

**Slice 2 — Split workspace on the same engine** (design §3, §4.6, §5.3; ACs AC4–AC6b)
Snapshot cache per identity (`cache.py`, `cache clear`); store with ordering/collection rules; board widget (lanes × status-category columns, post-it + compact, grouping rule, collapse, pins first, empty lanes hidden); focus layers and keymap with footer hints and `?` help; console history/completion/history search/privacy; modes, resize, small-terminal fallbacks; preview overlay with numbered references; right-click context menu; background refresh (60 s, backoff), stale/partial header; identity check at start; semantic colour roles + theme override + `NO_COLOR`; snapshot tests at 120×40, 100×24, 80×24, 60×15; then the taste/Impeccable visual pass in a real terminal.

**Slice 3 — Capture** (design §3.6, §4.3–4.5, §6.5–6.7; ACs AC7–AC9)
Adapter writes (create with `properties`, createmeta, transitions later), operation states, `JBENCH_CONTEXT` and `context`, destination resolution with no fall-through, inbox config, picker, inline lane/card editors with session-kept text, assignee modes, field-support matrix and loop guard, action-log recovery scan, `log pending`, `reconcile`, duplicate guard, command echo, `verify_identity` before writes.

**Slice 4 — Transitions, project selection, `jb`** (design §3.7, §6.5, §8.3; ACs AC10–AC11)
`status`/`done`, transition picker with required fields, transition reconciliation (`observed`), pins/aliases/recents ranking and `alias` collision rules, `shell install|uninstall` with detection boundary, preview-and-confirm and modified-block protection.

---

## Requirements Traceability (CLAUDE.md → spec → slice/AC)

| CLAUDE.md requirement | OpenSpec capability | Slice / AC | Status |
|---|---|---|---|
| `jbench` canonical, `jb` optional, safe conflict detection | onboarding-identity | 4 / AC11 | planned |
| No-arg launches split workspace; modes, resize, preserve state | workspace | 2 / AC5 | planned |
| Commands run in console without prefix; same definitions/services | command-line-contract | 0 (PoC), 2 / AC4 | planned |
| Standalone CLI scripting | command-line-contract | 1 (exit codes, streams), 3 (writes) | planned |
| Board and console share live state; external refresh policy | workspace, workload-view | 2 / AC6a | planned |
| Project discovery: assigned/created, pins, recency, search | workload-view, task-capture | 1 (`projects`, `search`), 4 (pins/aliases/recents) | planned |
| Selection vs filter vs context; visible destination | workspace, task-capture | 2, 3 / AC7 | planned |
| Lane create inherits project; card action inherits parent; conflicts rejected | task-capture | 3 / AC7 | planned |
| Unknown ownership policy (picker + optional inbox, no drafts) | task-capture | 3 | planned |
| Required fields asked minimally; input preserved | task-capture | 3 / AC8 | planned |
| Assigned vs created views | workload-view | 1 | planned |
| Clickable Jira references in CLI and TUI; keyboard equivalents | jira-links-output | 1 / AC2, 2 / AC6b | planned |
| OSC 8 + detection/override + plain fallback; clean structured output | jira-links-output | 1 / AC2 | planned |
| Sanitize untrusted text and URLs | jira-links-output | 1 (sanitizer), 2 (literal rendering) | planned |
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
| Uncertain writes reconciled; no duplicates | write-safety | 3 / AC9 | planned |
| Cloud first; tested support matrix | — | 1 (register + matrix) | planned |
| Guided init; no default project; optional jira-cli import | onboarding-identity | 1 / AC1 | planned |
| Workflow mappings offered at init | — | default explained; mapping UI deferred (design §6.8) | accepted deferral |
| Platform dirs; secrets separate; noninteractive setup; reconfiguration; diagnostics | onboarding-identity | 1 | planned |
| macOS/Linux/Windows with documented limits | — | 1 (CI), manual matrix | planned |
| No hardcoded people/orgs/hosts; synthetic fixtures; license | — | 1 (hygiene test, MIT) | planned |
| History/cache privacy, retention, clearing; no telemetry | command-line-contract | 2 (history/cache), 1 (action log) | planned |
| No live Jira writes without approval | — | all (Global Constraints) | enforced |
| Personal focus | — | deferred (product owner) | accepted deferral |
| Every Jira action logged (product owner, 2026-12-13) | write-safety | 1 (log), 3 (writes) | planned |
