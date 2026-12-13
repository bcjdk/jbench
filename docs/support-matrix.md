# Support matrix

Only rows marked verified are claimed to work. As of this release nothing has
been verified on real terminals or against a live Jira site; automated tests use
synthetic fixtures and a fake adapter (see
[verification-register.md](verification-register.md)).

## Terminals (OSC 8 links, mouse)

| Terminal | OSC 8 links | Mouse |
|---|---|---|
| iTerm2 | not yet verified | not yet verified |
| Terminal.app | not yet verified | not yet verified |
| WezTerm | not yet verified | not yet verified |
| kitty | not yet verified | not yet verified |
| Ghostty | not yet verified | not yet verified |
| GNOME Terminal | not yet verified | not yet verified |
| Windows Terminal | not yet verified | not yet verified |
| Inside tmux | not yet verified | not yet verified |

## Shells (`jb` shorthand, not yet implemented)

| Shell | Detection and install |
|---|---|
| zsh | not yet verified |
| bash | not yet verified |
| fish | not yet verified |
| PowerShell | not yet verified |

## Jira

| Target | Status |
|---|---|
| Jira Cloud (`*.atlassian.net`) | not yet verified live |
| Custom-domain Cloud sites | unsupported |
| Data Center | unsupported / deferred |

## Pending manual checks

| Check | Command | Verify | Result |
|---|---|---|---|
| OSC 8 link click-through (slice 1) | `uv run python tests/perf/fake_launcher.py list --links always` | In a hyperlink-capable terminal, click one issue link and one project link; each opens the matching `https://example.atlassian.net/browse/<KEY>` page (issue key or project key). | pending |
