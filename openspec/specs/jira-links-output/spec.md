# jira-links-output Specification

## Purpose

Make every resolvable Jira reference open the native Jira web page from both the CLI and the TUI, keep machine-readable output clean, and prevent untrusted Jira content from controlling the terminal or interface.

## Requirements

### Requirement: Links to Jira for resolvable references
In human-readable CLI output and in the TUI, issue keys, issue titles, project keys, project names, parent, subtask/child, epic and linked-issue references SHALL be activatable links to the corresponding Jira web page, built from the configured browser-facing site URL (never the API gateway). References without a valid key or configured site SHALL be plain text.

#### Scenario: List output links
- **WHEN** `jbench list` prints five issues across three projects to a supporting terminal
- **THEN** each issue key, title, project key and project name is an OSC 8 link to `https://<site>/browse/<KEY>`

#### Scenario: Scoped token uses gateway
- **WHEN** the API is accessed through `api.atlassian.com`
- **THEN** links still use `https://<site>.atlassian.net`

### Requirement: Link rendering modes
Standalone output SHALL use OSC 8 only when the terminal supports it, overridable with `--links=auto|always|never` and `JBENCH_LINKS`, and SHALL fall back to plain text. Inside the TUI, clicking a link region SHALL open the browser, distinct from selecting a card.

#### Scenario: Piped output
- **WHEN** `jbench list | cat` runs
- **THEN** output contains no escape sequences

#### Scenario: Click versus select
- **WHEN** the user clicks an issue key on a card, then clicks the card's empty area
- **THEN** the first click opens the issue in the browser and the second only selects the card

### Requirement: Keyboard access to every reference
Every reference reachable by mouse SHALL be reachable by keyboard.

#### Scenario: Linked issue by keyboard
- **WHEN** the user opens a card preview and presses the number shown next to a linked issue
- **THEN** that issue opens in the browser

### Requirement: Clean structured output
`--json` and `--csv` output SHALL never contain terminal escape sequences, and human output to a non-TTY SHALL contain none unless the user explicitly requested `--links=always`. CSV cells beginning with `=`, `+`, `-` or `@` SHALL be prefixed so spreadsheets do not evaluate them. JSON SHALL include a `url` field for each entity with a resolvable destination.

#### Scenario: JSON
- **WHEN** `jbench list --json` runs in an OSC 8-capable terminal
- **THEN** stdout contains no ESC byte and each issue has a `url`

### Requirement: Untrusted content is inert
Jira-sourced text SHALL be stripped of control and bidi-override characters and SHALL be displayed literally, never interpreted as markup, links or actions. Links SHALL be constructed only from validated keys and the configured site.

#### Scenario: Escape sequence in summary
- **WHEN** an issue summary contains `\x1b]8;;https://evil.example\x07click\x1b]8;;\x07`
- **THEN** no hyperlink or escape sequence reaches the terminal and the remaining text is shown literally

#### Scenario: Markup in summary
- **WHEN** an issue summary contains `[@click=app.quit]x[/]`
- **THEN** it is displayed literally and clicking it does not trigger any action
