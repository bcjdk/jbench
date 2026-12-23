# AGENTS.md — handover for AI coding agents

Read this first, then `CLAUDE.md` (the product requirements and non-negotiables;
it applies to every agent, not only Claude).

## Where things stand (2026-12-23)

- Slices 0–4 are done on the branch `jbench-slice-4c` (slices 0–3 and 4a/4b
  are on `main`): read-only CLI, the split board/console workspace, task
  capture with safe recovery, `status`, `pin`/`unpin`/`alias`, `fields`, and
  4c's board draft handling (a submitted draft leaves the card; a definite
  failure returns it to an empty card or shows it in the console; an unknown
  outcome stays viewable on its `?` card). The 4b known issue (board draft
  fields when a card has a pending create) is resolved. The `jb` shorthand was
  dropped by the maintainer on 2026-12-23; see
  `docs/superpowers/specs/2026-12-23-jbench-slice-4c-design.md`.
- Live Jira has not been used for 4a or 4b: V14 and V32–V37 in
  `docs/verification-register.md` are still `assumed`.
- **Next step:** the maintainer's hands-on acceptance test (FUT) on the
  release candidate, then 0.2.0. See
  `docs/superpowers/plans/2026-12-23-jbench-slice-4c-carryover.md` and tracker
  5.7 in `openspec/changes/jbench-mvp/tasks.md`.

## Read in this order

1. `CLAUDE.md` — vision, principles, security and privacy rules.
2. `docs/superpowers/specs/2026-12-13-jbench-design.md` — the approved design
   (section numbers like §6.5 refer to it). Acceptance criteria are in §10.
3. `docs/superpowers/plans/2026-12-21-jbench-slice-4b-carryover.md` — latest
   decisions, deferred findings and the 4c entry conditions. Earlier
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
