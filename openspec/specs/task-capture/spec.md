# task-capture Specification

## Purpose

Let users capture tasks and subtasks into the right Jira project or parent with only a summary, from the board, the console or the standalone CLI, never writing to a destination they did not deliberately choose.

## Requirements

### Requirement: Summary-only capture
Creating a task SHALL require only a summary. Additional fields SHALL be requested only when Jira requires them or the user asks. The resolved destination (project, issue type, parent) SHALL be shown before submission in the workspace.

#### Scenario: Lane capture
- **WHEN** the user presses `n` in the OPS lane, types a summary and presses Enter
- **THEN** a pending card appears in OPS and becomes a real issue in OPS after Jira acknowledges it

### Requirement: Destination precedence
The destination SHALL be chosen in this order: explicit arguments; deliberate board action (lane create → lane project, card child action → that card); working context; configured inbox project; interactive project picker. Non-interactive use without a destination SHALL fail with exit code 3.

#### Scenario: Context and browsing
- **WHEN** context is DEMO, the user browses the OPS lane, then runs `add "X"` in the console
- **THEN** the issue is created in DEMO

#### Scenario: Explicit overrides context
- **WHEN** context is DEMO and the user runs `add -p OPS "X"`
- **THEN** the issue is created in OPS

### Requirement: Validated destinations without fall-through
A destination SHALL be validated (project accessible, create permitted, issue type available, parent valid) before submission. An invalid destination chosen at any precedence step SHALL produce an error naming it and SHALL NOT fall through to another project. A parent combined with a different explicit project SHALL be rejected.

#### Scenario: Stale inbox
- **WHEN** the configured inbox project no longer exists
- **THEN** capture fails naming the inbox, and nothing is created elsewhere

#### Scenario: Conflicting parent and project
- **WHEN** the user runs `sub DEMO-123 -p OPS "X"`
- **THEN** jbench rejects naming both, keeping the input

### Requirement: Projects named by key or exact name
Wherever a project is named (`add -p`, `context`, `list -p`, `open`), in the CLI and the console alike, the user SHALL be able to give the project key or the project's whole name. A name SHALL match only exactly, case-insensitively (Unicode casefold and NFC on both sides), ignoring leading and trailing whitespace; a partial or fuzzy match SHALL never select a project. An input that is the key of an existing project SHALL always select that project (Jira's own precedence); a name SHALL be looked up only when no project has that key. When the key's project is a write destination and a different project is named like the key, the result SHALL carry a note naming that project's key. A name shared by several projects (equal under casefold and NFC) SHALL be refused with a usage error listing them as `KEY  Name`. A project given by a caller that already holds its Jira key (a board lane, create again) SHALL NOT trigger a name lookup. Input that is empty, longer than 255 characters or contains control or format characters SHALL be rejected before any request. The name SHALL be sent to Jira only as an encoded query parameter of the project search, never in JQL or a URL path. Writes, the action log, the working context and its shell line SHALL carry the resolved key.

#### Scenario: Name whose key differs
- **WHEN** a project named "SANDBOX" has the key KAN and the user runs `add -p SANDBOX "X"`
- **THEN** the issue is created in KAN, the output reads `Created KAN-<n> in KAN SANDBOX` and the action log records `project=KAN`

#### Scenario: Partial name
- **WHEN** the user runs `add -p Billing "X"` and the closest project is named "Billing System Dev"
- **THEN** jbench exits with not found, lists up to five similar projects as `KEY  Name`, and creates nothing

#### Scenario: Context by name
- **WHEN** the user runs `jbench context "Billing System Dev"` for the project with key BIL
- **THEN** it prints `export JBENCH_CONTEXT=BIL`

#### Scenario: Key wins over a same-named project
- **WHEN** project KAN exists and another project ZED is named "kan", and the user runs `add -p KAN "X"`
- **THEN** the issue is created in KAN and a warning (stderr, not `--json` stdout) says `warning: a different project ZED (kan) is named 'KAN' — use -p ZED for that one`

#### Scenario: Unicode name twins
- **WHEN** projects are named "Straße" and "STRASSE" and the user runs `add -p straße "X"`
- **THEN** jbench refuses with a usage error listing both, and creates nothing

### Requirement: Children by parent kind
A child action on a standard issue SHALL create a subtask; on an epic it SHALL create a standard issue under the epic, labelled as such before submission; on a subtask it SHALL be rejected. Projects without an eligible type SHALL be rejected with an explanation.

#### Scenario: Child of an epic
- **WHEN** the user presses `N` on epic DEMO-100
- **THEN** the editor shows "Task under epic DEMO-100" and the created issue has DEMO-100 as parent

### Requirement: Assignee modes
Captures SHALL be assigned to the current user by default. `--assignee default` SHALL leave the project's default rule in effect and `--assignee none` SHALL request no assignee. If assignment to the user is rejected, jbench SHALL show the reason and offer the other modes. Board placement SHALL follow the assignee Jira reports.

#### Scenario: Assignment rejected
- **WHEN** Jira rejects the user as assignee in project OPS
- **THEN** jbench shows the reason, offers `default` or `none`, and preserves the summary

### Requirement: Bounded required-field support
jbench SHALL support prompting for required text, number, date/datetime, single-select, multi-select, priority, resolution, components, versions and labels fields, collected in one dialog. Other required field types SHALL produce an "unsupported field" outcome that names the field, preserves all input and offers to open the project in Jira. Repeated rejection naming an already-supplied field SHALL stop further prompting.

#### Scenario: Two missing fields
- **WHEN** a project requires a single-select "Team" and a text "Reason"
- **THEN** one dialog asks for both and the summary is preserved

#### Scenario: User-picker field required
- **WHEN** a project requires a user-picker field
- **THEN** jbench names the field as unsupported, keeps the input, and offers to open the project in Jira

### Requirement: Input preservation
Entered input SHALL never be discarded silently: it stays on the card until submitted; a submission that was certainly not created SHALL come back to the card if it is empty, otherwise it SHALL be printed in the console's scrollback; an uncertain submission SHALL be viewable on its `?` card for the session and shown in scrollback by `x`.

#### Scenario: Escape and reopen
- **WHEN** the user types a summary in the OPS lane editor, presses Escape, then presses `n` in OPS again
- **THEN** the summary is still there

#### Scenario: Not created on an empty card
- **WHEN** a board capture is rejected by Jira and the card has no newer draft
- **THEN** what was entered (summary, fields and issue type) is back on the card

#### Scenario: Not created with a newer draft
- **WHEN** a board capture fails definitely after a newer draft was started on the same card
- **THEN** the newer draft is unchanged and the failed submission is printed in the console scrollback

#### Scenario: Uncertain input on the ? card
- **WHEN** a board create's outcome is unknown and the user previews its `?` card
- **THEN** the preview shows what was entered this session (destination, summary and field values), or only the action log's summary and field ids after a restart or before the outcome arrived

#### Scenario: Dismissed uncertain card
- **WHEN** the user presses `x` on a `?` card whose submission is still kept
- **THEN** what was entered is printed in the console scrollback before the card is hidden

### Requirement: Pinned projects and aliases
`[projects]` config SHALL hold `pins` (project keys) and `aliases` (name to key). A project argument SHALL resolve as key first, then alias, then exact name. An alias SHALL NOT be an existing project key. The picker SHALL list pinned, then recent, then other relevant projects.

#### Scenario: Alias routes a create
- **WHEN** the alias `front` names WEB and the user runs `add -p front "X"`
- **THEN** the issue is created in WEB

#### Scenario: Alias shadows a project key
- **WHEN** the user runs `alias OPS WEB` and OPS is a project key
- **THEN** jbench exits 2 and changes nothing

### Requirement: Optional fields at capture
`add`/`sub` SHALL accept repeatable `--field NAME=VALUE` for optional fields of kinds jbench supports, and the board SHALL offer the same fields with `tab` on a capture card. Both SHALL send equal payloads. Invalid input SHALL exit 2 and unsupported kinds exit 3, with nothing logged or sent.

#### Scenario: Field by name
- **WHEN** the user runs `add -p DEMO --field Priority=High "X"`
- **THEN** the create payload carries the High priority id

#### Scenario: Board tab
- **WHEN** the user presses `tab` on a capture card and fills Description
- **THEN** the description reaches Jira with the summary

### Requirement: Field values stay local and private
The action log SHALL record the ids of fields sent, never their values. Commands typed in the console, with their `--field` values, are kept in the console history under its privacy controls; board actions are echoed but not saved there. After an unknown outcome, "create again" SHALL name the fields it will not resend.

#### Scenario: Create again drops fields
- **WHEN** an unknown create was sent with Description and the user chooses create again
- **THEN** the prompt names Description and the new create omits it
