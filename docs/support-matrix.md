# Support matrix

Only rows marked verified are claimed to work. Automated tests use synthetic
fixtures and a fake adapter and run in CI on Linux and Windows with Python 3.12
and 3.13 for every pull request, and on macOS (Python 3.13) after each merge to
`main` (see [verification-register.md](verification-register.md)).
Manual checks so far: one maintainer session on 2026-12-15, macOS with iTerm2,
against one live Jira Cloud site (read-only commands). On 2026-12-16 a second
maintainer session ran task capture against one live Jira Cloud site (macOS):
`add`, `sub`, `context`, project names, board `n`/`N`/`[+]`, error messages,
and recovery after a create was killed mid-flight (`log pending`, the duplicate
guard, `reconcile` with "create again"). `reconcile` finding a lost issue by
its marker has only been exercised against the mock.
On 2026-12-24/25 a third session (macOS) ran the 0.2.0 acceptance test on
one team-managed project: capture again, required-field prompts, status
changes (`status`, `done`, board `s` and the menu, "changed in Jira", an
interrupted change and its reconcile), and pins. It found three faults, fixed
before release (a missing `[+]` on the top lane; transitions to the current
status offered and sent; ambiguous picker labels). Not run live: `--field`,
board `tab`, and 4c's board drafts (automated tests only).

## Terminals (OSC 8 links, mouse)

| Terminal | OSC 8 links | Mouse |
|---|---|---|
| iTerm2 | not yet verified | partial (2026-12-15): board navigation works; right-click goes to iTerm2's own menu, so use `m`; text copy needs the fixes in this release |
| Terminal.app | not yet verified | not yet verified |
| WezTerm | not yet verified | not yet verified |
| kitty | not yet verified | not yet verified |
| Ghostty | not yet verified | not yet verified |
| GNOME Terminal | not yet verified | not yet verified |
| Windows Terminal | not yet verified | not yet verified |
| Inside tmux | not yet verified | not yet verified |

## Workspace (TUI)

| Feature | Status |
|---|---|
| Mouse (click, right-click menu, wheel) in each terminal above | not yet verified |
| In-app link click (opens the Jira page) | not yet verified |
| Terminal resize / small-terminal fallbacks (automated at 120x40, 100x24, 80x24, 60x15 only) | verified-synthetic; real terminals not yet verified |
| F1-F8 keys inside tmux and in each terminal above | not yet verified |
| Windows Terminal / Windows console | not yet verified |

## Shells

The optional `jb` shorthand and its shell matrix were dropped by the maintainer on
2026-12-23 (see `docs/superpowers/specs/2026-12-23-jbench-slice-4c-design.md`);
users who want `jb` set their own alias. No shell row is claimed.

## Jira

| Target | Status |
|---|---|
| Jira Cloud (`*.atlassian.net`) | read-only smoke test by the maintainer on one site (2026-12-15); task capture checked by hand on one site (2026-12-16; scope above, open items in the [verification register](verification-register.md)); status transitions checked by hand on one team-managed project (2026-12-24/25); `--field`/board `tab` (4b) and board drafts (4c) against a mock Jira only |
| Custom-domain Cloud sites | unsupported |
| Data Center | unsupported / deferred |

## Pending manual checks

| Check | Command | Verify | Result |
|---|---|---|---|
| OSC 8 link click-through (slice 1) | `uv run python tests/perf/fake_launcher.py list --links always` | In a hyperlink-capable terminal, click one issue link and one project link; each opens the matching `https://example.atlassian.net/browse/<KEY>` page (issue key or project key). | pending |
| Workspace in a real terminal (slice 2) | `jbench` (after `jbench init` against a test site) | Resize the window; use F2/F3/F4/F7/F8; click a card link and right-click a card; repeat inside tmux. | pending |
