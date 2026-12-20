# AGENTS.md — handover for AI coding agents

Read this first, then `CLAUDE.md` (the product requirements and non-negotiables;
it applies to every agent, not only Claude).

## Where things stand (2026-12-20)

- Slices 0–3 are done and on `main`: read-only CLI and the split board/console
  workspace (slices 0–2), and task capture with safe recovery (slice 3:
  `add`, `sub`, `context`, `log pending`, `reconcile`, board `n`/`N`/`[+]`,
  project names, status label on cards).
- All tests pass on Linux, macOS and Windows (Python 3.12/3.13). Capture has
  been checked by hand against one live Jira Cloud site; see
  `docs/verification-register.md` for what is `verified-live` and what is still
  `assumed`.
- **Next step:** tracker task 5.1 in `openspec/changes/jbench-mvp/tasks.md` —
  write the slice 4 plan (status transitions from the board, `jb` shorthand,
  plus the items deferred from slice 3). The plan must be reviewed and approved
  by the human before any implementation.

## Read in this order

1. `CLAUDE.md` — vision, principles, security and privacy rules.
2. `docs/superpowers/specs/2026-12-13-jbench-design.md` — the approved design
   (section numbers like §6.5 refer to it). Acceptance criteria are in §10.
3. `docs/superpowers/plans/2026-12-15-jbench-slice-3-carryover.md` — latest
   decisions, deferred findings and the slice 4 entry conditions. Earlier
   carry-overs sit next to it.
4. `openspec/changes/jbench-mvp/` — the change being built (specs per area,
   `tasks.md` tracker).
5. `docs/verification-register.md`, `docs/support-matrix.md` — what is verified,
   and against what.

## Build and check

```sh
uv sync --group dev
uv run pytest            # ~960 tests, ~2 min
uv run ruff check
openspec validate jbench-mvp
```

Run all three before saying anything is done, and report their actual output.
This includes documentation-only changes: `tests/test_hygiene.py` scans every
committed file for real hosts and emails.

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
