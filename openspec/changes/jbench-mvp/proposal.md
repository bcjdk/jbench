# Proposal

## Why

People working across many Jira projects discover tasks and subtasks continuously while executing work, but Jira is project-centric and capturing work interrupts their flow. jbench MVP provides a terminal-native, Jira-backed personal workspace — cross-project board above a command console, with an equivalent standalone CLI — that makes capture as cheap as a post-it while Jira remains the system of record.

## What Changes

- New greenfield Python application `jbench` targeting Jira Cloud.
- Guided `jbench init` with destination trust checks, credential storage in the OS keychain or an environment variable, and identity-scoped local data; `jbench doctor`.
- Read-only cross-project workload (`list`, `projects`, `search`, `show`, `open`) with clickable Jira references and escape-free structured output.
- Split TUI workspace (board + console) sharing one command engine with the standalone CLI.
- Rapid task/subtask capture with explicit destination resolution, assignee modes and bounded required-field support.
- Write safety: operation lifecycle, durable human-readable action log, reconciliation without duplicates.
- Status transitions limited to those Jira offers.
- Public distribution hygiene: MIT license, synthetic examples, verification register.

Authoritative design: `docs/superpowers/specs/2026-12-13-jbench-design.md` (revision 2, approved 2026-12-13).

## Capabilities

### New Capabilities
- `onboarding-identity`: initialization, credential handling, destination trust, identity-scoped local data, diagnostics.
- `workload-view`: cross-project assigned and created-by-me views, board columns, refresh/stale/partial semantics.
- `jira-links-output`: hyperlinks to Jira for every resolvable reference, OSC 8 and fallbacks, structured output, untrusted-text handling.
- `command-line-contract`: command parity between standalone CLI and console, non-interactive behaviour, output streams and exit codes.
- `workspace`: split TUI layout, modes, focus and keyboard model, mouse interaction, command echo.
- `task-capture`: task/subtask creation, destination precedence and validation, assignee modes, required fields, input preservation.
- `write-safety`: operation states, action log, crash recovery, reconciliation, duplicate prevention.
- `workflow-transitions`: status changes through Jira-available transitions and their failure handling.

### Modified Capabilities
- (none — greenfield)

## Impact

- New repository code under `src/jbench/`, tests under `tests/`, docs under `docs/`.
- Dependencies: Textual, Click, httpx, Pydantic, platformdirs, keyring (runtime); pytest, respx, pytest-textual-snapshot, pytest-asyncio (dev); uv for development.
- External system: Jira Cloud REST API v3 (read and write) — no live calls during development without explicit approval.
- User machine: config, cache, history and action log in platform directories.

Note (2026-12-23): the `jb` shorthand and its optional shell startup-file block
were dropped by the maintainer; see
`docs/superpowers/specs/2026-12-23-jbench-slice-4c-design.md`.
