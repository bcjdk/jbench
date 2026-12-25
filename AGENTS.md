# AGENTS.md — handover for AI coding agents

Read this first, then `CLAUDE.md` (the product requirements and non-negotiables;
it applies to every agent, not only Claude).

## Where things stand (2026-12-25)

- **jbench 0.2.0 is released** (tag `v0.2.0`, GitHub release; not on PyPI or
  Homebrew). The MVP (slices 0–4) is complete: read-only CLI, the split
  board/console workspace, task capture with safe recovery, `status`/`done`,
  `pin`/`unpin`/`alias`, `fields`/`--field`, and board draft handling. The
  `jb` shorthand was dropped (2026-12-23).
- The OpenSpec change `jbench-mvp` is archived
  (`openspec/changes/archive/2026-12-25-jbench-mvp/`); its requirements are
  now the main specs in `openspec/specs/`. New work starts with a new change.
- Still `assumed` (not checked on a live site): V10, V13, V22, V29, V33–V37
  in `docs/verification-register.md` — notably optional fields (`--field`,
  board `tab`) and 4c's board drafts, which the 0.2.0 acceptance test did not
  run live.
- **Next step:** none scheduled; the maintainer has paused the project. When
  it resumes, start from the follow-ups and deferred items in
  `docs/superpowers/plans/2026-12-23-jbench-slice-4c-carryover.md` and the
  README roadmap, each as a new OpenSpec change.

## Read in this order

1. `CLAUDE.md` — vision, principles, security and privacy rules.
2. `docs/superpowers/specs/2026-12-13-jbench-design.md` — the approved design
   (section numbers like §6.5 refer to it). Acceptance criteria are in §10.
3. `docs/superpowers/plans/2026-12-23-jbench-slice-4c-carryover.md` — latest
   decisions, acceptance test results, deferred findings and follow-ups. Earlier
   carry-overs sit next to it.
4. `openspec/specs/` — the current requirements per area (from the archived
   `jbench-mvp` change; its design and tracker are in
   `openspec/changes/archive/2026-12-25-jbench-mvp/`).
5. `docs/verification-register.md`, `docs/support-matrix.md` — what is verified,
   and against what.

## Build and check

```sh
uv sync --group dev
uv run pytest            # ~1,550 tests, ~6 min
uv run ruff check
openspec validate --all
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
