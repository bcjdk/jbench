# jbench Slice 4b — Project selection and optional fields at capture — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Pins and aliases for naming projects, and optional fields (above all a Description) on a create from the board's capture card (`tab`) and the CLI (`--field`), with one path to Jira.

**Architecture:** Pins and aliases are config preferences (`[projects]`) read by the existing project lookup (`resolve_project`) and picker; every config write is serialized by an inter-process lock. Optional fields are a `--field NAME=VALUE` list on `add`/`sub`, resolved against createmeta inside `CaptureService` before the `sent` line; the board's `tab` runs a new read-only `fields` command through the console, collects values in the card, and composes `add … --field <id>=<value>` (slice-3 D1), so the board never talks to Jira directly.

**Tech Stack:** Python ≥3.12, Click (parse only), Textual 8.2.x (pinned `~=8.2.0`), httpx, Pydantic v2, tomllib/tomli_w, pytest + pytest-asyncio + respx, ruff. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-21-jbench-slice-4b-design.md` (approved 2026-12-21; review record next to it), extending `docs/superpowers/specs/2026-12-13-jbench-design.md` §3.6, §4.3, §4.4, §6.2, §6.6, §6.7.

**Status:** approved by the maintainer 2026-12-22 after one adversarial review pass (record: `2026-12-21-jbench-slice-4b-plan-review.md`, all seven findings accepted). Execution: subagent-driven.

**Branch / base:** `jbench-slice-4b`, rebased onto `main` at `57cff61` (slice 4a merged, PR #4). 4a's `on_write_done` hook (`tui/console.py`) and the board's create line (`tui/board.py`, `add -p` for lanes, `sub PARENT` for child cards) are the base Task 8 extends.

## Global Constraints

- **No live Jira calls.** Every test uses `FakeJira` or `respx` (`assert_all_mocked=True`); the conftest network guard stays on.
- **Synthetic data only:** `example.atlassian.net`, projects `DEMO`/`OPS`/`WEB`, `user@example.com`, people `Example User` (me) and `Alex Example` (someone else). Fields: Description (`description`), Priority (`priority`, options High id `1` / Medium id `2` / Low id `3`, required with a default), Region (`customfield_10010`, options `North, South` id `1` / `1` id `2`), Labels (`labels`, free-text tags), Teams (`customfield_10030`, multi-option, options `Red` id `1` / `Blue` id `2`), Due date (`duedate`), Approver (`customfield_10020`, user picker — unsupported).
- **Untrusted Jira text** (project, field, option and type names, display names, error messages) passes `links.sanitize` and is rendered as `Text`, never markup.
- **Exit codes (public, §4.7):** unknown field, field jbench sets itself, duplicate field, unknown/ambiguous option or bad value → 2; known field of an unsupported kind → 3 `unsupported_fields`; unknown or inaccessible project for `pin`/`alias` → 6. Nothing is logged or sent on any of these.
- **Public contract additions only:** `fields` JSON `{project, type, parent, fields: [{id, name, kind, required, options: [{id, name}]}]}`; `pin`/`alias` JSON `{pins: [...], aliases: {name: key}}`; `sent` action-log lines gain `fields=<id>,<id>` when fields were given (ids only, never values). `add`/`sub` JSON keeps its six keys.
- **Option values:** `id:<id>` is always an option id and never matched as a name; a plain value is only ever a name (exact, casefold + NFC). The board always composes `id:<id>` and field **ids** as NAME.
- **Config writes:** every writer goes through `config.update_config` or `config.save_config`, both under the exclusive lock `config.toml.lock`; the lock is not re-entrant.
- **Textual pinned `~=8.2.0`**; TUI tests via Pilot at 120×40 and 80×24; modal waits use `wait_for_screen`.
- Commits: small, conventional, ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; author is the repo-local `bcjdk` noreply (never change git config). Run `uv run pytest`, `uv run ruff check`, `openspec validate jbench-mvp` before each commit.

## Review Focus

1. **`--field` value containing `=`** (`--field "Description=a=b"`) — split on the first `=` only; an empty NAME or a missing `=` is exit 2 naming the argument. Test: Task 5 `test_field_arg_splits_on_first_equals`.
2. **An option gone stale between `tab` and `enter`.** An option **removed** in Jira is still in the cached createmeta, so jbench sends it and Jira rejects the create: the existing rejected-create path (exit 8, logged, never resent); on the board the card reopens with its summary and fields. An option **added** since the cache was filled (a value that doesn't resolve against the cache) → createmeta is refetched once and resolved again; still unknown → exit 2 listing current options, nothing sent. Tests: Task 5 `test_removed_option_rejected_by_jira_not_resent`, `test_new_option_refetches_once_then_exit_2`; Task 8 `test_failed_create_reopens_with_fields`.
3. **Windows line endings in a CLI description** (`"a\r\n\r\nb"`) — treated like `\n`: two paragraphs, no stray `\r`. Test: Task 5 `test_textarea_crlf_paragraphs`.
4. **An alias whose name later becomes a project key** (`ops` → WEB, then project `OPS` appears) — the key wins and a warning names the shadowed alias; the create goes to `OPS`, never silently to WEB. Test: Task 2 `test_key_shadows_alias_with_warning`.
5. **`tab` while the console is busy, or the `fields` read fails** — the card keeps its summary and added fields; busy → the existing busy note; failure → the error in the console and on the card's subtitle, no picker. Test: Task 8 `test_tab_when_fields_read_fails_keeps_card`.

---

### Task 1: Serialized config writes

**Files:**
- Create: `src/jbench/filelock.py`
- Modify: `src/jbench/actionlog.py` (use the shared lock), `src/jbench/config.py`, `src/jbench/services/init.py` (no change if it keeps calling `save_config`)
- Test: `tests/test_config.py`, `tests/test_actionlog.py` (unchanged, must stay green)

**Interfaces:**
- Produces:
  ```python
  @contextlib.contextmanager
  def exclusive(path: Path) -> Iterator[None]       # filelock.py: moved from actionlog._lock, same POSIX/Windows code; locks f"{path}.lock"
  def save_config(cfg: Config) -> None              # now: mkdir 0700, then under exclusive(config_path()) -> _write(cfg)
  def update_config(running, change) -> Config | None   # now: whole load -> identity check -> change -> _write under ONE exclusive(config_path())
  def _write(cfg: Config) -> None                   # the old save body (mkstemp + os.replace); never takes the lock
  ```
  `actionlog._lock` becomes `exclusive` (import); its "not re-entrant" note stays.

- [ ] **Step 1: Failing tests** (`tests/test_config.py`)

```python
def test_update_config_serializes_concurrent_writers(tmp_config): ...
    # start thread A; wait (timeout=5) for A's `entered` Event — A's change then blocks on Event `go`, set only by the test;
    # only then start B (so A holds the lock, whatever the scheduler does); assert B's `entered` not set after 0.2 s; set `go`;
    # join both with timeout=5 (assert not alive); on disk: A's ui.compact AND B's capture.inbox both present
    # (replaces the design's barrier recipe: with a barrier either thread may take the lock first — plan review finding 7)
def test_save_config_takes_the_lock(tmp_config): ...   # while the test holds exclusive(config_path()) in a thread, save_config waits (event-based, bounded)
def test_update_config_skips_other_account_under_lock(tmp_config): ...  # unchanged semantics: None, file untouched
```
- [ ] **Step 2: Run** `uv run pytest tests/test_config.py -q` — the concurrency test fails (B enters while A is held).
- [ ] **Step 3: Implement** as above; `save_config` creates the config dir before locking (the lock file lives there).
- [ ] **Step 4: Run** `uv run pytest tests/test_config.py tests/test_actionlog.py -q`, then the full suite — pass.
- [ ] **Step 5: Commit** `fix(config): serialize config read-modify-write across processes`

---

### Task 2: Project preferences and lookup by alias

**Files:**
- Modify: `src/jbench/config.py`, `src/jbench/services/destination.py`, `src/jbench/executor.py` (`apply_context`), `src/jbench/services/workload.py` (`list -p`, `open`), `src/jbench/services/capture.py` (passes aliases to `resolve`)
- Test: `tests/test_config.py`, `tests/services/test_project_names.py`, `tests/services/test_destination.py`, `tests/services/test_workload.py`, `tests/cli/test_context.py`

**Interfaces:**
- Produces:
  ```python
  ALIAS_RE = re.compile(r"[a-z0-9_-]{1,32}")           # config.py
  class ProjectPrefs(BaseModel):                         # config.py; Config.projects: ProjectPrefs = ProjectPrefs()
      pins: list[str] = []                               # project keys (PROJECT_RE), config order, no duplicates
      aliases: dict[str, str] = {}                       # ALIAS_RE name -> PROJECT_RE key; names lower-case
  def alias_name_problem(name: str) -> str | None       # config.py: None if valid, else the reason:
  #   not ALIAS_RE (after lower()) / shaped like an issue key (links.ISSUE_RE on name.upper())
  async def resolve_project(adapter, ref, source=None, exact_key=False,
                            aliases: Mapping[str, str] = {}) -> Resolved
  #   order: exact key -> alias (ref.casefold() in aliases) -> exact name (slice 3); exact_key skips alias and name.
  #   key found AND alias of that name exists -> Resolved(..., notes=[f'project {KEY} now exists; alias "{name}" (→ {target}) is ignored — remove it with jbench alias --remove {name}'])
  #   alias hit -> get_project(target) (_validated when source is set); its NOT_FOUND/PERMISSION names the alias:
  #   'alias "front" points to WEB, which is not available: …'
  ```
  Every caller passes `aliases=cfg.projects.aliases` (`resolve` for `-p`, `apply_context`, `list -p`, `open`).
- Config TOML: `[projects] pins = ["OPS"]` and `[projects.aliases] front = "WEB"`; absent table = defaults. Invalid entries → `config_invalid` (exit 2) like other config errors.

- [ ] **Step 1: Failing tests**

```python
def test_project_prefs_roundtrip_and_validation(): ...      # pins PROJECT_RE; alias names ALIAS_RE; "demo-1" refused by alias_name_problem
async def test_alias_resolves_after_key_before_name(): ...  # alias front->WEB, no project key FRONT, project OPS named "front": -p front -> WEB (alias beats name)
async def test_key_shadows_alias_with_warning(): ...        # alias ops->WEB, project OPS exists: -p ops -> OPS + note naming the alias
async def test_alias_target_gone_names_alias(): ...         # alias front->WEB, WEB deleted: exit 6, message names alias and target
async def test_exact_key_ignores_aliases(): ...             # board path (project_is_key) never consults aliases
async def test_open_list_context_accept_alias(): ...        # open front, list -p front, context front all resolve WEB (add -p front: Task 3)
```
- [ ] **Step 2–4:** `uv run pytest tests/test_config.py tests/services -q` fail → implement → pass; full suite.
- [ ] **Step 5: Commit** `feat: project aliases in every project lookup; [projects] config`

---

### Task 3: `pin`, `unpin`, `alias` commands

**Files:**
- Create: `src/jbench/services/prefs.py`
- Modify: `src/jbench/requests.py`, `src/jbench/results.py`, `src/jbench/cli/commands.py`, `src/jbench/executor.py`, `src/jbench/cli/render.py`, `src/jbench/tui/rich_render.py`
- Test: `tests/services/test_prefs.py` (create), `tests/cli/test_prefs_commands.py` (create)

**Interfaces:**
- Produces:
  ```python
  class PinRequest(CommandRequest):   needs = "config"; project: str | None = None   # None -> list
  class UnpinRequest(CommandRequest): needs = "config"; project: str
  class AliasRequest(CommandRequest): needs = "config"; name: str | None = None; project: str | None = None; remove: bool = False
  #   name+project -> set; --remove NAME -> remove; nothing -> list; other combinations -> USAGE
  class ProjectPrefsResult(BaseModel):   # results.py; JSON exactly {"pins": [...], "aliases": {...}}
      pins: list[str]; aliases: dict[str, str]; notes: list[str] = Field([], exclude=True)
  class PrefsService:
      def __init__(self, ctx: AppContext)
      async def pin(self, req: PinRequest) -> ProjectPrefsResult
      async def unpin(self, req: UnpinRequest) -> ProjectPrefsResult
      async def alias(self, req: AliasRequest) -> ProjectPrefsResult
  ```
- Rules:
  - `pin X`: `resolve_project(adapter, X, aliases=…)` (needs the adapter only when pinning), append its key if absent (note `OPS is already pinned` otherwise); save with `update_config`; `ctx.set_config(new)`.
  - `unpin X` and `alias --remove NAME`: **local first** — match stored pin keys / alias names case-insensitively, no Jira call; only `unpin` with no stored match resolves `X` against Jira and removes that key, or says `X is not pinned` (exit 0, nothing saved).
  - `alias NAME PROJECT`: `alias_name_problem` → exit 2 with the reason; `get_project(NAME.upper())` succeeds → exit 2 `"ops" is a project key; aliases cannot shadow project keys`; resolve PROJECT → key; overwriting an alias notes `front now points to WEB (was OPS)`.
  - `update_config` returning `None` (file missing / other account) → exit 2 `config_changed` "the configuration changed on disk; nothing saved — run the command again".
  - Human output: pins one per line (`OPS`), aliases `front → WEB`; empty → `no pins` / `no aliases`.

- [ ] **Step 1: Failing tests** — service: pin by name/alias stores the key; duplicate pin noted; unpin of a deleted project works with the fake's network failing (`fake.fail_next` for every call: no Jira call made); `alias demo-1 OPS` exit 2; `alias ops WEB` with project OPS existing exit 2 (and `alias web WEB`: an alias can never equal a project key); overwrite note; remove unknown alias exit 0 with note `no alias "x"`. CLI: `pin --json` exactly `{"pins", "aliases"}`; `alias front WEB` (no project FRONT) then `add -p front X` creates in WEB (FakeJira); `unpin` offline exits 0.
- [ ] **Step 2–4:** `uv run pytest tests/services/test_prefs.py tests/cli/test_prefs_commands.py -q` fail → implement → pass; full suite.
- [ ] **Step 5: Commit** `feat(cli): pin, unpin and alias commands`

---

### Task 4: Picker order and alias completion

**Files:**
- Modify: `src/jbench/services/destination.py` (`_pick_project`, `resolve`), `src/jbench/services/capture.py` (call site), `src/jbench/tui/complete.py`, `src/jbench/tui/app.py` (completion sources)
- Test: `tests/services/test_destination.py`, `tests/tui/test_complete.py`

**Interfaces:**
- `_pick_project(adapter, ui, pinned: Sequence[str], recent: Sequence[str], relevant: list[Project]) -> str`: options in order pinned (config order) → recent (newest first) → relevant (by count) → `Search all projects…`; each key once (first occurrence wins); a key shows `KEY  name` when its `Project` is known from `relevant`, else the bare key. `resolve(..., pinned: Sequence[str] = ())`; capture passes `cfg.projects.pins`.
- Completion: `ConsoleInput.sources` returns project keys **plus alias names**; `complete.py`'s project-flag filter accepts `PROJECT_RE` or `ALIAS_RE` values; `open` (argument `ref`) offers alias names too.

- [ ] **Step 1: Failing tests** — `test_picker_pinned_then_recent_then_relevant` (pins WEB, recent OPS, relevant DEMO, OPS → options `WEB…, OPS…, DEMO…, Search…`, OPS once); `test_picker_without_pins_unchanged_order`; `test_completion_offers_alias_names` (`add -p f` → `front`; `add -p W` → `WEB`).
- [ ] **Step 2–4:** focused tests fail → implement → pass; full suite.
- [ ] **Step 5: Commit** `feat: pinned projects first in the picker; aliases in completion`

---

### Task 5: `--field` on `add`/`sub`

**Files:**
- Create: `src/jbench/services/field_args.py`
- Modify: `src/jbench/requests.py` (`_CreateRequest.fields`), `src/jbench/cli/commands.py` (`_create_options`), `src/jbench/services/fields.py` (`offerable`, textarea paragraphs), `src/jbench/services/capture.py`
- Test: `tests/services/test_field_args.py` (create), `tests/services/test_fields.py`, `tests/services/test_capture.py`, `tests/cli/test_capture_commands.py`

**Interfaces:**
- Produces:
  ```python
  _CreateRequest.fields: list[str] = []     # raw "NAME=VALUE"; validator: contains "=", NAME non-empty after strip,
                                            # VALUE <= 32768 chars, no control chars except \n \r \t -> USAGE "invalid_field_arg"
  def offerable(fields: list[FieldMeta]) -> list[FieldSpec]     # fields.py: (not required or has_default), not in JBENCH_SET,
                                                                # _kind known; FieldSpec(required=False); createmeta order
  class FieldArg(NamedTuple): name: str; value: str              # field_args.py
  def parse_field_args(raw: list[str]) -> list[FieldArg]         # split on the FIRST "="
  def resolve_field_args(args: list[FieldArg], meta: list[FieldMeta]) -> list[tuple[FieldSpec, str | list[str]]]
  #   NAME -> field: exact id match, else exact name (casefold+NFC); several names -> exit 2 listing "Name (id)";
  #   unknown -> exit 2 listing offerable names; in JBENCH_SET -> exit 2 naming the option (-p, --type, --assignee, sub PARENT,
  #   or "the summary argument"); supported kind required -> counted; _kind None -> exit 3 unsupported_fields; same field twice -> exit 2.
  #   option VALUE: "id:<id>" -> that id (must exist); plain -> option names (casefold+NFC), several/none -> exit 2 listing "name (id:<id>)";
  #   multi_option: comma-separated, each item resolved by the option rule above.
  #   labels: free-text tags, NEVER matched against options ("id:1" is the label "id:1"); passed to serialize, whose
  #   existing rules split on commas and refuse spaces.
  #   Returns (spec, raw) pairs, raw in the shape fields.serialize takes (option ids, label text), so the caller
  #   serializes with the existing serialize(spec, raw).
  ```
- `fields.serialize` textarea: normalise `\r\n`/`\r` to `\n`; split on blank lines into paragraphs; single `\n` inside a paragraph → ADF `hardBreak` nodes; empty after strip → "required" error as today.
- `CaptureService.create`: after `create_fields`, `supplied = resolve_field_args(parse_field_args(req.fields), meta)` (a ValueError from `serialize` → exit 2 `invalid_field` as today); required specs already in `supplied` are not asked; payload `extra = {**serialized_supplied, **asked}`. A supplied option value (id or name) that doesn't resolve against the cached createmeta → refetch `create_fields(..., refresh=True)` once, then resolve again (an option added in Jira since the cache was filled). An option removed in Jira still resolves against the cache and is sent; Jira's rejection takes the existing rejected-create path (exit 8, never resent). `sent` line gains `fields=<id>,<id>` (sorted ids) when `supplied` is non-empty.

- [ ] **Step 1: Failing tests**

```python
def test_field_arg_splits_on_first_equals(): ...            # "Description=a=b" -> ("Description", "a=b"); "=x", "Description" -> USAGE
def test_field_by_name_or_id_casefold(): ...                 # "description=x", "Description=x" same; ambiguous name -> exit 2 listing ids
def test_option_id_prefix_never_a_name(): ...                # Region options "North, South"(1), "1"(2): "id:1" -> {"id":"1"}; "1" -> {"id":"2"}
def test_option_unknown_or_ambiguous_exit_2(): ...           # message lists "name (id:…)"
def test_jbench_set_field_exit_2_names_option(): ...         # "assignee=x" -> mentions --assignee
def test_unsupported_kind_exit_3(): ...                      # Approver (user picker)
def test_duplicate_field_exit_2(): ...
def test_textarea_crlf_paragraphs(): ...                     # "a\r\n\r\nb" -> two paragraphs; "a\nb" -> one paragraph with hardBreak
def test_offerable_includes_required_with_default(): ...     # Priority (required, has_default) offered; summary not
async def test_field_answers_required_prompt(): ...          # project requires Due date: --field duedate=2026-01-31 -> no ask_fields call
async def test_new_option_refetches_once_then_exit_2(): ...       # cached meta lacks id 3 / name "Low", fresh meta has it -> sent; absent in both -> exit 2, no sent line
async def test_removed_option_rejected_by_jira_not_resent(): ...  # cached meta has id 3, Jira rejects it (400, errors[priority]) -> exit 8, exactly one POST, outcome logged
def test_labels_literal_multi_option_resolved(): ...              # labels "urgent,triage" -> ["urgent","triage"], "id:1" -> ["id:1"]; Teams "id:1,Blue" -> ids 1, 2
async def test_sent_line_records_field_ids_not_values(): ...      # fields=description,priority; the description text not in the log file
def test_cli_add_field_repeatable(): ...                     # jbench add -p DEMO --field Description=x --field Priority=High X -> payload has both
```
- [ ] **Step 2–4:** `uv run pytest tests/services/test_field_args.py tests/services/test_fields.py tests/services/test_capture.py tests/cli/test_capture_commands.py -q` fail → implement → pass; full suite.
- [ ] **Step 5: Commit** `feat: --field NAME=VALUE on add and sub; multi-paragraph text fields`

---

### Task 6: `fields` command

**Files:**
- Modify: `src/jbench/requests.py`, `src/jbench/results.py`, `src/jbench/cli/commands.py`, `src/jbench/executor.py`, `src/jbench/services/capture.py` (or a small function next to `resolve`), `src/jbench/cli/render.py`, `src/jbench/tui/rich_render.py`
- Test: `tests/cli/test_fields_command.py` (create)

**Interfaces:**
- Produces:
  ```python
  class FieldsRequest(CommandRequest):   needs = "adapter"; project: str | None = None; parent: str | None = None
                                         type: str | None = None; project_is_key: bool = False   # -p and --parent exclusive -> USAGE
  class FieldList(BaseModel):            # results.py
      project: str; type: str; type_id: str = Field(exclude=True); parent: str | None
      fields: list[FieldSpec]            # offerable(...) plus supported required fields (required=True), createmeta order
  async def list_fields(ctx, req: FieldsRequest, ui: Ui) -> FieldList
  #   destination via destination.resolve exactly as add/sub (same precedence, picker, issue-type choice and its remembering);
  #   then create_fields(...) (cached) -> offerable + classify; nothing written to Jira or the action log.
  ```
- JSON (public addition): `{project, type, parent, fields: [{id, name, kind, required, options: [{id, name}]}]}` (`FieldSpec.field_id` rendered as `id`). Human: one line per field `Description (description) · text`; options indented `High (id:1)`; sanitized.
- Help: `fields` has a Click docstring and option help like `add` (Click orders the command list itself; slice 4a found no ordering hook). The console hook that hands a `FieldList` to the board is Task 8's.

- [ ] **Step 1: Failing tests** — `jbench fields -p DEMO --json` exact keys and Priority offered; `fields --parent DEMO-1` lists the subtask type's fields; `fields -p DEMO --parent DEMO-1` exit 2; non-interactive without `-p`/context/inbox → exit 3 (same as add); no POST and no action-log file created.
- [ ] **Step 2–4:** `uv run pytest tests/cli/test_fields_command.py -q` fail → implement → pass; full suite.
- [ ] **Step 5: Commit** `feat(cli): fields command lists what --field accepts`

---

### Task 7: Create-again wording, assignee name in the board note

**Files:**
- Modify: `src/jbench/models.py` (`Issue.assignee_name`), `src/jbench/jira/rest.py` (`_account` mapping), `src/jbench/jira/fake.py`, `tests/helpers.py` (`mk(..., assignee_name=None)`), `src/jbench/services/capture.py` (`confirm` note), `src/jbench/services/reconcile.py`
- Test: `tests/services/test_capture.py`, `tests/services/test_reconcile.py`, `tests/jira/test_mapping.py`

**Interfaces:**
- `Issue.assignee_name: str | None = None` from `fields.assignee.displayName` (REST; already requested); FakeJira fills it from a `names: dict[account_id, str]` constructor param (default `{ME: display_name}`).
- `confirm` note: `f"{key} was created assigned to {sanitize(name)}, so it is not on your board"`; no name → `assigned to someone else`; unassigned → `f"{key} was created unassigned, so it is not on your board"`.
- `_create_again`: when the old `sent` line has `fields=`, both create-again choices read `Create again without Description, Priority? Add them in Jira afterwards` — names from cached createmeta (`ctx.field_cache`) when present, else the ids; the new request carries no fields (so its `sent` line has no `fields=`). Without `fields=` the wording is unchanged.

- [ ] **Step 1: Failing tests** — note with name; note unassigned; REST maps `displayName`; create-again prompt names the fields and the new sent line lacks `fields=`; create-again without fields unchanged text.
- [ ] **Step 2–4:** focused tests fail → implement → pass; full suite.
- [ ] **Step 5: Commit** `feat: name the assignee in the not-on-your-board note; create-again names dropped fields`

---

### Task 8: Board — `tab` fields in the capture card

**Files:**
- Modify: `src/jbench/tui/capture.py`, `src/jbench/tui/board.py`, `src/jbench/tui/console.py`, `src/jbench/tui/app.py`, `src/jbench/tui/tui_ui.py` (`FieldsScreen` heading)
- Test: `tests/tui/test_capture_fields.py` (create)

**Interfaces:**
- `HINT = "enter create · tab fields · esc keep · ctrl+u clear"`; `CaptureEditor` binding `tab` → posts `CaptureEditor.FieldsRequested(draft_key)`.
- Console: `RESULT_HOOKS = WRITES | {"fields"}`; `on_fields_done: Callable[[str, FieldList | None, JbenchError | None], None] | None` fired for `fields` lines like `on_write_done` for writes.
- Board:
  - `tab` → `run_line(shlex.join(["fields", "-p", ref]))` for a lane card, `["fields", "--parent", ref]` for a child card (plus `--type NAME` once a type is known for the draft); busy → existing `BUSY_NOTE`; `_fields_inflight[line] = draft_key`.
  - On the `FieldList`: store `self.draft_meta[key] = list` (type name, specs); the picker's options are exactly the entries with `required=False` (optional, or required with a default), in createmeta order — supported required fields without a default stay with the existing required prompt on `enter`; `app.push_screen(PromptScreen(f"Add a field — {project} · {type}", options), cb)` where added fields read `Description (added)`; picking an added field → `PromptScreen(name, ["Edit", "Remove"])`; Edit/new → `FieldsScreen(title, [spec], values, heading="optional field")` via callback; Remove → drop it. Then focus returns to the editor.
  - On an error: subtitle shows the sanitized message; nothing else changes.
  - `self.draft_fields: dict[str, dict[str, str | list[str]]]` (field id → raw value as `serialize` takes it, option ids); card shows the type and the fields, `Task · + Description, Priority` (sanitized names, truncated to the card width).
  - Compose on `enter`: the base is today's split — `["add", "-p", ref]` for a lane card, `["sub", ref]` for a child card (standard parent or epic). If `tab` resolved a `FieldList` for this draft (`key in self.draft_meta`), append `--type <type name>` **even when no field is left** (the card shows that type), then `--field <fid>=<value>` per field: option `id:<id>`, multi-option comma-joined `id:<id>` items, labels comma-joined as typed. Then `--`, summary. Without a resolved `FieldList` the line is exactly today's.
  - `_inflight[line]` also keeps the draft's fields and meta; `write_done` failure (not unknown outcome) restores summary **and** fields.
- `FieldsScreen(title, specs, values, heading: str = "required fields")`; label `f"{title}: {heading} (tab next, ctrl+s submit, esc cancel)"`.

- [ ] **Step 1: Failing tests** (Pilot, FakeJira with DEMO and OPS createmeta incl. Description, Priority, Region, Labels, Teams and Approver (unsupported); OPS also requires Due date without a default)

```python
async def test_tab_runs_fields_through_console_and_opens_picker(): ...   # echo "› fields -p DEMO   (from board)"; PromptScreen options include Description, Priority
async def test_added_field_shows_on_card_and_composes_ids(): ...         # Region "North, South" chosen -> line has --field customfield_10010=id:1 and --type Task
async def test_option_id_survives_metadata_change(): ...                 # fake renames id 1 between tab and enter -> payload {"id": "1"}
async def test_remove_added_field(): ...                                 # Edit/Remove -> Remove: card line gone, composed line without it, summary kept
async def test_failed_create_reopens_with_fields(): ...                  # Region id 1 removed in Jira but cached; fake rejects (400): card reopens with summary and fields, nothing resent
async def test_child_card_fields_use_sub(): ...                           # child of DEMO-1: 'sub DEMO-1 --type <subtask type> --field … -- X'; FakeJira: parent DEMO-1, subtask type
async def test_epic_child_card_fields_use_sub(): ...                      # child of epic DEMO-2: 'sub DEMO-2 --type Task --field … -- X'; FakeJira: parent DEMO-2, type Task
async def test_type_kept_after_last_field_removed(): ...                  # tab -> add Region -> Remove -> enter: 'add -p DEMO --type Task -- X'
async def test_picker_lists_exactly_optional_fields(): ...                # OPS adds Due date (required, no default): picker == Description, Priority, Region, Labels, Teams
async def test_tab_when_fields_read_fails_keeps_card(): ...              # fake.fail_next on create_fields: subtitle shows error, no picker, card intact; busy console -> BUSY_NOTE
async def test_enter_without_tab_line_unchanged(): ...                   # exactly 'add -p DEMO -- X'
async def test_card_fields_line_at_80x24(): ...                          # line truncated, key/summary still visible
```
- [ ] **Step 2–4:** `uv run pytest tests/tui/test_capture_fields.py -q` fail → implement → pass; full suite; manual run of `uv run python scripts/demo_workspace.py --interactive --readme` to check the card, picker and echo by eye.
- [ ] **Step 5: Commit** `feat(tui): tab adds optional fields to a capture card`

---

### Task 9: Acceptance, docs, specs, tracker

**Files:**
- Create: `tests/acceptance/test_slice4b.py`, `docs/superpowers/plans/2026-12-21-jbench-slice-4b-carryover.md`
- Modify: `README.md`, `docs/troubleshooting.md`, `docs/verification-register.md`, `openspec/changes/jbench-mvp/specs/task-capture/spec.md`, `openspec/changes/jbench-mvp/specs/command-line-contract/spec.md`, `openspec/changes/jbench-mvp/tasks.md`, `SECURITY.md`, `scripts/demo_workspace.py` (createmeta with optional fields), `docs/screenshots/readme-*.png` (only if the board's look changed)

- [ ] **Step 1: Acceptance tests** driving `main` and Pilot against FakeJira: `test_4b_alias_and_pin_route_creates`, `test_4b_board_tab_description_reaches_jira`, `test_4b_cli_field_parity_with_board` (board and CLI payloads equal for the same choices), `test_4b_create_again_names_dropped_fields`, `test_4b_concurrent_config_writes_survive`.
- [ ] **Step 2: Run** `uv run pytest -q && uv run ruff check && openspec validate jbench-mvp` — all pass.
- [ ] **Step 3: Docs and specs.**
  - Register (status `assumed`): V35 "createmeta marks optional fields `required: false`; Priority may be `required: true` with `hasDefaultValue: true`"; V36 "`fields.assignee.displayName` is present in issue reads"; V37 "a textarea field accepts ADF with several paragraphs and `hardBreak`".
  - Specs (OpenSpec deltas): task-capture gains pins/aliases lookup order, `tab` fields, `--field`; command-line-contract gains `fields`, `pin`, `unpin`, `alias`, the `--field` grammar (`id:` rule) and the JSON shapes. Each requirement under 500 characters.
  - README: `pin`/`alias`, `fields`, `--field`, board `tab`. Troubleshooting: "a field name matches several fields", "an option name contains a comma (use `jbench fields` and `id:`)", "config lock held". Privacy (README and SECURITY data list): (corrected after implementation) commands typed in the console, `--field` values included, are kept in the console history (0600, per identity, `jbench history clear`); board actions (capture summaries, `tab` fields) are echoed in the console but not saved to history; the action log records field ids only.
  - Tracker: tick 5.4. Carry-over doc: decisions, deferred (team conventions: templates, outcome on done, staleness hints; multi-line board editor).
- [ ] **Step 4: Commit** `test: slice 4b acceptance; docs, register and specs`
- [ ] **Step 5: Human gate** — stop. Report results, list anything unverified, and ask before any live-Jira check (V35–V37 stay `assumed` until then).
