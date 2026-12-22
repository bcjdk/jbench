# Spec Delta

## Purpose
Guarantee that the standalone CLI, the optional `jb` shorthand and the integrated console share commands and semantics, and give scripts a stable, non-interactive contract.

## ADDED Requirements

### Requirement: Command parity
Every applicable command SHALL be available as `jbench <cmd>`, `jb <cmd>` (when installed) and `<cmd>` inside the TUI console, with the same arguments, validation and results. Exceptions SHALL be documented: standalone-only (`init`, `logout`, `shell install|uninstall`, `--version`, launching the TUI) and workspace-only (layout/mode commands, `quit`).

#### Scenario: Equivalent list
- **WHEN** `jbench list` and `list` in the console run against the same data
- **THEN** they produce the same result set

#### Scenario: Equivalent validation
- **WHEN** `add` is given both a parent and a conflicting `-p` project in the CLI and in the console
- **THEN** both reject with the same message and nothing is created

### Requirement: Non-interactive mode
When stdin or stdout is not a terminal, or `--no-input` is given, jbench SHALL never prompt; anything needing input SHALL fail with exit code 3 and a message describing what is missing.

#### Scenario: Missing destination in a script
- **WHEN** `echo | jbench add "X"` runs with no project, context or inbox
- **THEN** it exits 3 without prompting and nothing is created

### Requirement: Output streams
Result data SHALL go to stdout and diagnostics to stderr. With `--json`, errors SHALL be a JSON object on stderr containing `code`, `category` and `message`, and create commands SHALL return `op`, `state`, `key`, `url`, `project` and `assignee`; status changes (`status`, `done`) SHALL return `op`, `state`, `key`, `url`, `project`, `from`, `to` and `status`.

#### Scenario: JSON error
- **WHEN** `jbench show NOPE-1 --json` fails with not found
- **THEN** stdout is empty, stderr holds a JSON error with code 6, and the exit code is 6

#### Scenario: JSON status result
- **WHEN** `jbench status DEMO-123 Done --json` or `jbench done DEMO-123 --json` succeeds
- **THEN** stdout is one JSON object with exactly the keys `op`, `state`, `key`, `url`, `project`, `from`, `to` and `status` (no `assignee`)

### Requirement: Stable exit codes
Exit codes SHALL be: 0 success, 1 internal error, 2 usage error, 3 input required/ambiguous/unsupported field, 4 authentication or identity mismatch, 5 permission denied, 6 not found, 7 changed in Jira, 8 rejected by Jira validation, 9 partial result, 10 outcome unknown (do not retry blindly), 11 network unavailable before send (safe to retry), 12 acknowledged but details unavailable (do not resubmit). The conventional signal-derived codes SHALL also be used: 130 interrupted by the user (Ctrl-C), with `--json` reported on stderr with category `cancelled`; 141 stdout closed by its reader (broken pipe), exiting quietly without a traceback (best-effort, as platforms report a closed pipe differently).

#### Scenario: Interrupted
- **WHEN** the user presses Ctrl-C while a command with `--json` runs
- **THEN** the exit code is 130 and stderr carries a JSON error with category `cancelled`

#### Scenario: Reader closed the pipe
- **WHEN** stdout's reader exits before jbench writes its output
- **THEN** jbench exits with code 141 and writes no traceback

#### Scenario: Unknown outcome
- **WHEN** a create times out after the request was sent
- **THEN** the exit code is 10 and the message names `jbench reconcile <op>`

### Requirement: Console conveniences
The console SHALL provide completion for commands, flags, project keys/aliases and issue keys, contextual help, scrollable output, persistent per-identity history with search, and history privacy controls (`history.enabled`, `history.max_entries`, `history clear`). Secret-bearing input SHALL never be recorded.

#### Scenario: History privacy
- **WHEN** history is disabled in configuration
- **THEN** no console input is written to disk

### Requirement: Field listing and project preferences
`fields` SHALL list every field `--field` accepts for a destination, supported required ones marked, read-only, with `--json` `{project, type, parent, fields: [{id, name, kind, required, options: [{id, name}]}]}`. `pin`, `unpin` and `alias` SHALL manage `[projects]` and, with `--json`, print `{pins, aliases}`. An unknown or inaccessible project SHALL exit 6 for `pin` and an `alias` target; `unpin` of a project that is not pinned SHALL succeed with a note.

#### Scenario: Fields as JSON
- **WHEN** the user runs `fields -p DEMO --json`
- **THEN** stdout holds the object with exactly those four top-level keys

#### Scenario: Another account's token
- **WHEN** the token belongs to another account and the user runs `pin OPS`
- **THEN** the exit code is 4, while `unpin` of a stored pin still works

### Requirement: Field argument grammar
`--field NAME=VALUE` NAME SHALL be a field id or a case-insensitive name. An option value SHALL be a name, or `id:<id>` which is only ever an id. A multi-select value SHALL be comma-separated. Unknown, ambiguous or duplicate fields and bad values SHALL exit 2; fields jbench sets itself SHALL exit 2.

#### Scenario: Comma in an option name
- **WHEN** a multi-select option is named "North, South"
- **THEN** it can be chosen only as `id:<id>`, which `jbench fields` shows
