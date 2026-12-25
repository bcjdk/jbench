# workload-view Specification

## Purpose

Show the user's personal workload across all accessible Jira projects — assigned work and, separately, work they created — without requiring a default project, and keep it honestly synchronized with Jira.

## Requirements

### Requirement: Cross-project assigned and created views
jbench SHALL list issues assigned to the current user across all projects, and SHALL provide a separate view of issues whose creator is the current user. Neither view SHALL require a configured project.

#### Scenario: Assigned work across projects
- **WHEN** the user is assigned five issues in three projects and runs `jbench list`
- **THEN** all five issues are listed, grouped or labelled by project

#### Scenario: Created view is separate
- **WHEN** the user created an issue assigned to someone else and runs `jbench list --created`
- **THEN** that issue appears in the created view and not in the assigned view

### Requirement: Board columns by status category
The board SHALL place each issue in a column by its Jira status category (To Do, In Progress, Done) unless a user mapping applies, SHALL show the real status name where it differs, and SHALL show in Done only issues that entered a Done-category status within the last 7 days.

#### Scenario: Unmapped custom status
- **WHEN** an issue has custom status "Blocked" in the In Progress category
- **THEN** it appears in In Progress labelled "Blocked"

#### Scenario: Old completed issue
- **WHEN** an issue entered Done 10 days ago
- **THEN** it is not shown on the board

### Requirement: Honest synchronization state
The workspace SHALL show when data was last completely synchronized and SHALL distinguish stale and partial states. A refresh that fails part-way SHALL NOT remove previously known issues. Data from a request started before a confirmed jbench write SHALL NOT overwrite that write's result.

#### Scenario: Partial refresh
- **WHEN** the third of five result pages fails during a refresh
- **THEN** no issues are removed, the header shows "partial", and the last-synced time is unchanged

#### Scenario: Out-of-order response
- **WHEN** a background refresh started before a transition finishes after the transition was confirmed
- **THEN** the board keeps showing the confirmed post-transition status

#### Scenario: Startup from cache
- **WHEN** the workspace starts with a cached snapshot
- **THEN** the cached board is shown marked "stale" until a complete refresh succeeds

### Requirement: Refresh policy
The workspace SHALL refresh in the background at a configurable interval (default 60 seconds), back off on errors and rate limiting, and support an immediate manual refresh. Changes made outside the running workspace SHALL appear after the next successful refresh. Issues created by jbench SHALL remain visible during search index lag.

#### Scenario: External change
- **WHEN** an issue is reassigned to the user in the Jira web UI
- **THEN** it appears on the board after the next successful refresh without restarting

#### Scenario: Index lag after capture
- **WHEN** jbench created an issue one minute ago and a complete refresh does not yet return it
- **THEN** the issue remains on the board
