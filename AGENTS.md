# AGENTS.md — handover for AI coding agents

Read this first, then `CLAUDE.md` (the product requirements and non-negotiables;
it applies to every agent, not only Claude).

## Where things stand (2026-12-25)

- Slices 0–4 are done on the branch `jbench-slice-4c` (slices 0–3 and 4a/4b
  are on `main`): read-only CLI, the split board/console workspace, task
  capture with safe recovery, `status`, `pin`/`unpin`/`alias`, `fields`, and
  4c's board draft handling. The `jb` shorthand was dropped (2026-12-23).
- The maintainer's acceptance test (FUT) ran on 2026-12-24/25; its faults
  were fixed and re-tested (transitions to the current status are never
  offered or sent, picker labels, the top lane's `[+]`, a console selection
  crash). Results: `docs/verification-register.md` and the "Acceptance test
  results" section of
  `docs/superpowers/plans/2026-12-23-jbench-slice-4c-carryover.md`. Not run
  live: `--field`/board `tab` (V35–V37) and 4c's board drafts.
- **Next step:** merge the 0.2.0 PR, then plan task 9 in
  `docs/superpowers/plans/2026-12-23-jbench-slice-4c.md` (tag `v0.2.0` after
  green CI incl. macOS on `main`, GitHub release, handover docs, ask about
  archiving the OpenSpec change). Then the follow-ups in the 4c carry-over.

## Read in this order

1. `CLAUDE.md` — vision, principles, security and privacy rules.
2. `docs/superpowers/specs/2026-12-13-jbench-design.md` — the approved design
   (section numbers like §6.5 refer to it). Acceptance criteria are in §10.
3. `docs/superpowers/plans/2026-12-23-jbench-slice-4c-carryover.md` — latest
   decisions, acceptance test results, deferred findings and follow-ups. Earlier
   carry-overs sit next to it.
4. `openspec/changes/jbench-mvp/` — the change being built (specs per area,
   `tasks.md` tracker).
5. `docs/verification-register.md`, `docs/support-matrix.md` — what is verified,
   and against what.

## Build and check

```sh
uv sync --group dev
uv run pytest            # ~1,325 tests, ~3.5 min
uv run ruff check
openspec validate jbench-mvp
```

Run all three before saying anything is done, and report their actual output.
This includes documentation-only changes: `tests/test_hygiene.py` scans every
committed file for real hosts and emails.

Pull-request CI runs Linux and Windows only (GitHub's macOS runners are often
unavailable); macOS runs after merge to `main`. So run the full suite on macOS
locally before opening a PR, or trigger it with `gh workflow run ci --ref BRANCH`.

## Working rules

- **Classify every change by risk before starting.** Small (typo, isolated
  fix): understand → implement → test → review. Standard (feature, behaviour
  change): spec → design → plan → implement → verify. **Critical** — anything
  that writes to Jira, decides where a write goes, touches credentials, identity
  or security boundaries: design review, explicit human approval before
  implementing, independent review of the result. Never downgrade a change to
  skip review.
- **No live Jira calls without explicit human approval** for the specific site,
  project and operation. Tests use the fake adapter and `respx` fixtures.
- **Synthetic data only** in code, tests and docs (`example.atlassian.net`,
  projects `DEMO`/`OPS`/`WEB`, `user@example.com`). No real names, hosts,
  emails, project keys or local paths.
- **Test first.** Write the failing test, show it failing, then fix. A flaky
  test is a bug to find, not to retry (two "flakes" here were real bugs).
- **Never claim a check you did not run.** Say what passed, failed, or was not
  run.
- **Don't silently change requirements, architecture or public contracts**
  (exit codes in design §4.7, the action-log format, the JSON output). Raise
  it with the human.
- Plans in `docs/superpowers/plans/` mention Claude-specific skills (e.g.
  `superpowers:subagent-driven-development`). Without them, follow the same
  method: one task at a time, test-first, a review after each task, a review of
  the whole branch at the end. Record decisions in the slice's carry-over doc.

## Git and publishing (public repository)

- The repo is public at `github.com/bcjdk/jbench`. Every commit must be
  authored and committed as `bcjdk <41323828+bcjdk@users.noreply.github.com>`.
  The repo-local git config already sets this; do not change git config.
  Check `git log -1 --format='%an %ae'` before every push.
- **Never push the local branch `backup/pre-public`** (it holds an old private
  identity), never push `refs/original/`, and never use `git push --all` or
  `--mirror`. Push only the branch you mean.
- Work on a branch; don't commit or push unless the human asks. Never
  `git stash`, never discard uncommitted work, never force-push without an
  explicit request.
