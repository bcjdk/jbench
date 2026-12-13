# jbench slices 0–1 — carry-over for slice 2+

Execution of `2026-12-13-jbench-slices-0-1.md` is complete (branch `jbench-mvp`, 344 tests, ruff clean, `openspec validate` valid). Final whole-branch review: approved after one fix wave. This file preserves everything not yet done so a fresh session can plan slice 2 without the execution ledger.

## Must do first in slice 2 (Task 0 — engine hardening)
- Make `tests/cli/test_main.py::test_broken_pipe_subprocess_no_traceback` deterministic: close the read end before spawning (`r, w = os.pipe(); os.close(r); Popen(..., stdout=w)`). Likely source of one unexplained CI-style failure.
- Add exit codes 130 (interrupted/cancelled) and 141 (broken pipe, best-effort) to design §4.7 and the command-line-contract spec as conventional signal-derived codes.
- `AppContext.reset()` / `main._execute`: clear cached state before/regardless of `aclose()` failure; suppress close errors so they never replace the real result.
- `TtyUi`: don't override a deliberately ignored SIGINT (`SIG_IGN`) during prompts.
- `KeyboardInterrupt` under `--json` should emit the JSON error object.
- Windows: closed pipe may raise `OSError(EINVAL)` instead of `BrokenPipeError`.
- Slice-2 TUI items from the PoC (decision record 0001): route sync work via `to_thread`; prompt overlay needs its own ctrl+c; app/screen-level cancel binding when the board has focus; non-top prompt left open on cancel; cancel logs before worker unwinds; focus return after modal close untested; on_auth_failure hook does prune/append on the loop (move to `to_thread` if a refresh 401 triggers a large prune).
- Cache and history identity isolation (AC3 remainder) must be implemented and tested in slice 2.

## Must do before slice 3 (writes)
- Validate issue/project keys with `links.ISSUE_RE`/`PROJECT_RE` before building any write path (quoting alone leaves `..` dot segments).
- Action log: fsync the directory after first creation; `fchmod(0o600)` on an existing looser file.
- Cancellation/KeyboardInterrupt during a non-idempotent request must become `unknown` (exit 10), not 130.

## Before first public push
- Pin GitHub Actions (`checkout`, `setup-uv`, `setup-node`) to commit SHAs (needs network).
- Init: a clearer hint when a scoped token is used without `--scoped` (401 during init).
- Run the manual checks in `docs/support-matrix.md` (pending).

## Deferred minors (from task reviews; final reviewer triaged these as "can wait")
- Task 6: minor (deferred): sanitize keeps other Cf/tag chars (U+200B-200D, U+2060, U+E0000-E007F) — final review to decide on dropping Cf.
- Task 6: minor (deferred): osc8 does not validate url/text (callers must pass resolver output) — consider guard.
- Task 6: minor (deferred): Cc like NEL deleted not spaced (word joining); link-mode strings case-sensitive; tests lack C1/ST-terminated OSC cases.
- Task 7: minor (deferred): _ref unused `links` param + redundant url override; detail summary not fit; `site and issue_url` → "" vs None; _human_ref spacing. (Reviewer's claim that sanitize keeps U+2028/2029 is incorrect — Task 6 converts them to spaces.)
- Task 7: minor (deferred): summary-link assertion loose; wide_chars test strength relies on key-length variation.
- Task 8: minor (deferred): platformdirs base dirs created 0755 (identity dir names listable); _get_token ignores AppContext.env; test_config_never_contains_token weak; no fsync before os.replace; keychain_unavailable text names JBENCH_API_TOKEN not cfg.token_env; tests import from tests.test_config (move make() to helpers).
- Task 9: minor (deferred): __context__ retains httpx exception; tests lack 307/308/same-host and preflight non-200; header-leak test checks __cause__ only; E303 blank lines config.py; deferred import cycle Config→trust.
- Task 10: minor (deferred): keys quoted but not validated ('..' dot segments, same host, read-only); malformed payloads raise raw ValueError/KeyError/ValidationError and bad assignee id → AUTH invalid_identity (should be NETWORK bad_response); respx routes don't match query; fake is_last/jql contract trivial; preflight sends client cookies.
- Task 11: minor (deferred): projects relevant-mode never persists done-window fallback (4 searches each run); project keys unquoted in JQL (-p ORDER → exit 8); save_config failure before print loses output (exit 1); open ignores webbrowser.open return; RestJira AsyncClient never closed; no tests for 100-page cap / projects --all cap / default adapter_factory respx path / no-input prompting; empty search text not rejected; import order main.py.
- Task 12: minor (deferred): pre-existing file keeps looser mode (fchmod); no dir fsync; `log --limit 5 clear` ignores limit; tests call private _request; for_tests prunes injected log.
- Task 12: minor (deferred): os.open lacks O_BINARY on Windows (CRLF in log).
- Task 13: minor (deferred): Cloud-only notice not shown when --site/import given; reset() drops RestJira without aclose; scoped token without --scoped gives confusing init 401 hint; preflight before missing-value check; keychain token left when same identity switches to env mode; same-identity config-write failure leaves new token in keychain (documented).
- Task 14: minor (deferred): untested network exit 11 / keychain label / log-failure-doesn't-suppress-mismatch / doctor --json invalid config; main computes links without config; _links check ignores --links and injected tty; OSError from actionlog escapes connectivity check.
- Task 15: minor (deferred): register combined status strings (V04,V08,V17,V19); setup-uv/setup-node also need SHA pinning (TODO human); hygiene email regex skips 1-letter/numeric TLDs; CONTRIBUTING stricter wording.
- Task 16: minor (deferred): wrong-account AC asserts only exit 4 (add identity_mismatch check); loose 'project' substring check; fake_launcher lacks actionlog injection; bench_cli no __main__ guard.

## Rulings made during execution (controller decisions on the product owner's behalf)
- Ruling: execute on branch jbench-mvp in the main checkout, no separate worktree — branch is already isolated from default; user chose this branch — cost if wrong: none (no main branch exists).
- | T2→T11 | IssueList fields (issues, complete, truncated, title) vs T11 `capabilities_changed` on result | field missing | Ruling: T11 adds `capabilities_changed: dict[str,bool] = {}` to IssueList — spec §6.4 persists capability — cost: trivial |
- | T11→T13 | `board_jql` listed under WorkloadService; T13 calls `WorkloadService.board_jql` | ambiguous placement | Ruling: module-level function `board_jql` in services/workload.py — cost: rename |
- | T15 hygiene vs historical docs | review package / design review docs may contain non-allowlisted hosts | could force editing historical records | Ruling: hygiene test may exclude `docs/superpowers/specs/*review*` files with a code comment if they violate; never rewrite review records — cost: small gap in scan |
- Task 4: implementer DONE_WITH_CONCERNS fe51377. Accepted findings for slice 2: (1) sync work in handlers/board load must go via to_thread — real REST adapter is async; (2) prompt overlay needs its own ctrl+c binding, TuiUi closes modal on cancel; (3) priority binding no observable effect; (5) small Console interface additions. Ruling: concern 4 (input cleared on error) violates CLAUDE.md input-preservation — fix round 1 sent to implementer: restore input on any error/cancel, clear only on success. Pyright IDE diagnostics mostly unresolved-imports (IDE env); console.py Optional typing noted for reviewer.
- Task 4 fix: 96d817e. Ruling: restore failed text only if input is empty — never overwrite text typed meanwhile; failed text then recoverable via slice-2 history — cost if wrong: one lost line before history exists.
- Ruling: all jbench validation regexes are ASCII-only (use [0-9] or re.ASCII), overriding the plan's literal `\d` — Jira keys/IDs are ASCII; spec forbids fabricated URLs — cost if wrong: none. Carry into Tasks 8, 9, 11 dispatches.
- Ruling: carry minor #2 into Task 9 dispatch as a requirement (Config validator: api_base must equal trust.api_base(site_host, token_type, cloud_id); token_env must match ^[A-Z_][A-Z0-9_]*$) — destination-trust boundary; Task 9 defines api_base — cost: small.
- Ruling: carry Task 9 minors 2-5 into Task 10 dispatch (Task 10 edits rest.py): Retry-After nan → finite guard; non-JSON 2xx → JbenchError (reads NETWORK; writes ACKED_DETAILS_UNAVAILABLE semantics noted for slice 3); catch httpx.RequestError (DecodingError); _detail shape guard; preflight wraps InvalidURL and forces auth=None — cost: small.
- Task 10 fix round 1: d56cabf. Ruling revised: isLast:false with no token → raise JbenchError NETWORK bad_response (not silent truncation) — design §4.6 honest sync state; Task 11 maps later-page NETWORK to partial (exit 9) — cost: one extra round. Security plugin review of this commit did not complete (HTTP 429) — noted for final review.
- Ruling (brief defect, op-id): 6 Crockford chars = 30 bits wraps every 12.4 days → lengthen new_op_id to 13 chars: 9 time chars (45 bits of ms) + 4 random; drop the 10-char requirement — spec needs unique, sortable ids — cost: ids 3 chars longer.
- Ruling: sync on_auth_failure hook doing prune/append on the event loop during a 401 is accepted — rare, terminal path, ms of I/O — cost if wrong: brief UI stall on auth failure. Parked.
- Ruling: include key validation (minor 3) in fix round since it touches the same append path — keys fullmatch [a-z][a-z0-9_]*, reject `ts`.
- Ruling I1: get_token strips surrounding whitespace from env-var tokens (same normalization as init) — secret managers often append newlines — cost: none.
- Ruling: include rename config._ENV_RE → public TOKEN_ENV_RE in this round (same import line, avoids private import) — cost trivial.
- Task 14: implementer DONE_WITH_CONCERNS 2f160de (296 passed). Ruling: concern 1 (invalid config → main re-calls config_or_none after run → report lost, exit 2) is correctness for a diagnostics command → fix before review: main must tolerate config_invalid when resolving render site/links (site=None, links from flag/env only). Concern 2: remove --csv from doctor (not a read command).
- Security (plugin) on Task 15 ci.yml: unpinned npx package. Verified locally: package is @fission-ai/openspec, installed 1.13.1. Ruling: fold into Task 15 fix round — pin @fission-ai/openspec@1.13.1, workflow-level permissions: contents: read, checkout persist-credentials: false; action SHA pinning needs network → pin to major tags with a TODO comment, deferred to human (cannot resolve SHAs offline).
- Task 16: dispatched (base 4d25214, implementer sonnet). Ruling: Step 5 manual click-through is prepared by implementer (instructions + pending row in support-matrix); controller asks the human.
- FINAL REVIEW (opus, high): With fixes. 0 Critical, 7 Important (I1 Ctrl-C ignored at TtyUi prompts; I2 --csv not produced for projects/log + links in non-human output; I3 unexpected-error path not JSON/sanitized; I4 capability persistence/site wiring only in cli/main → console diverges; I5 AppContext lifecycle: adapter race, no aclose, _get_token ignores env; I6 malformed issue payload → raw exception / AUTH; I7 Windows 0o600 assertion in test_actionlog). Ruling disputed: main-level capability persistence (plan line 269) is the wrong layer → fixed via I4.
- Ruling: one fix wave covers I1–I7 plus cheap minors (SECURITY.md wording, README install-from-checkout, log-clear message, BrokenPipe, V25 wording, uv sync --locked, case-insensitive key refs, T16 identity_mismatch assertion, console line capture) — slice 2 builds directly on I4–I6 — cost: larger fix wave.
- Ruling: residuals carried into slice 2 plan Task 0 (engine hardening) together with the reviewer's must-fix-before-slice-2/3 lists — flaky test is cheap, docs edit is a contract clarification — cost if wrong: one possibly flaky CI run before slice 2 starts.
