# Tasks

Step-level detail for each task lives in the linked Superpowers plan; this file tracks progress. Slices 2–4 are expanded into plan tasks when their plans are written (after task 1.5).

Plan for groups 1–2: `docs/superpowers/plans/2026-12-13-jbench-slices-0-1.md`

## 1. Slice 0 — Command engine proof of concept

- [x] 1.1 Project scaffold, exit codes and core models (plan Task 1) — verify `uv run pytest tests/test_errors.py tests/test_models.py` passes
- [x] 1.2 Requests, results, Ui port, Executor, minimal FakeJira (plan Task 2) — verify `tests/test_executor.py` and `tests/test_tty_ui.py` pass
- [x] 1.3 Click parse layer and standalone main (plan Task 3) — verify `tests/cli` passes incl. no-output help and exit 130 on interrupt
- [x] 1.4 Textual PoC: console dispatch, overlay prompt, cancellation, live navigation, literal rendering (plan Task 4) — verify `tests/tui/test_poc.py` passes
- [x] 1.5 Command-engine verdict recorded (plan Task 5) — verify `docs/decisions/0001-command-engine.md` exists; human informed if interfaces change

## 2. Slice 1 — Init and read-only cross-project CLI

- [x] 2.1 Sanitizer, resolver, OSC 8, link detection (plan Task 6) — verify `tests/test_links.py` passes
- [x] 2.2 Human/JSON/CSV renderers (plan Task 7) — verify `tests/cli/test_render.py` passes
- [x] 2.3 Config, identity paths, token storage (plan Task 8) — verify `tests/test_config.py tests/test_secrets.py` pass
- [x] 2.4 Destination trust and REST client foundation (plan Task 9) — verify `tests/test_trust.py tests/jira/test_rest_client.py` pass
- [x] 2.5 REST read endpoints and adapter contract (plan Task 10) — verify `tests/jira` passes for both adapters
- [x] 2.6 Workload service and read commands (plan Task 11) — verify `tests/services tests/cli` pass
- [x] 2.7 Action log and `log` command (plan Task 12) — verify `tests/test_actionlog.py` passes
- [x] 2.8 `jbench init` (plan Task 13) — verify `tests/services/test_init.py` passes
- [x] 2.9 `jbench doctor` and identity verification (plan Task 14) — verify `tests/services/test_doctor.py` passes
- [x] 2.10 License, README, verification register, support matrix, CI, hygiene test (plan Task 15) — verify `uv run pytest && uv run ruff check` pass
- [x] 2.11 Slice 1 acceptance (AC1–AC3) and CLI performance baseline (plan Task 16) — verify `tests/acceptance` passes and `openspec validate jbench-mvp` is valid

## 3. Slice 2 — Split workspace

- [x] 3.1 Write the slice 2 plan — `docs/superpowers/plans/2026-12-14-jbench-slice-2.md` (pending human review)
- [x] 3.2 Execute slice 2 plan — verify AC4, AC5, AC6, AC6a, AC6b tests pass

## 4. Slice 3 — Capture

- [x] 4.1 Write the slice 3 plan from design §3.6, §4.3–4.5, §6.5–6.7 — verify plan file exists and is reviewed by the human
- [x] 4.2 Execute slice 3 plan — verify AC7, AC8, AC9 tests pass

Deferred from slice 3 to slice 4 (decision D2, accepted 2026-12-15): capture-time optional fields (`tab` in the board editor, with a matching `--field` option on `add`/`sub`); required fields are supported now.

## 5. Slice 4 — Transitions, project selection, `jb` shorthand (dropped 2026-12-23; see the 4c design)

Split into three plans, each reviewed, approved and merged on its own (decided by the human 2026-12-20).

- [x] 5.1 Write the slice 4a plan (status transitions) from design §3.7, §4.6, §6.5 — `docs/superpowers/plans/2026-12-20-jbench-slice-4a-transitions.md`; verify it is reviewed and approved by the human
- [x] 5.2 Execute slice 4a — verify AC10 tests pass
- [x] 5.3 Write the slice 4b plan (pins, aliases, recents ranking; optional fields at capture with `--field`, decision D2) — verify it is reviewed and approved by the human
- [x] 5.4 Execute slice 4b
- [x] 5.5 Write the slice 4c plan (board-draft fix, acceptance test, 0.2.0; `jb` dropped 2026-12-23) — `docs/superpowers/plans/2026-12-23-jbench-slice-4c.md`; verify it is reviewed and approved by the human
- [x] 5.6 Execute slice 4c plan tasks 1–6 (board draft handling, `jb` withdrawal, carry-over) — verify tests, ruff and `openspec validate jbench-mvp` pass
- [ ] 5.7 Run the maintainer's acceptance test (FUT) on the release candidate, record the results in `docs/verification-register.md` and `docs/support-matrix.md`, and release 0.2.0 (version bump, tag, GitHub release) — FUT run 2026-12-24/25 and recorded; version bumped; tag and release after merge
