# write-safety Specification

## Purpose

Ensure every Jira write is recorded, its outcome is represented truthfully, and recovery after failures, timeouts or crashes never creates duplicates or reports unproven success.

## Requirements

### Requirement: Operation states
Every write SHALL be an operation with an ID and one of the states sent, rejected, unknown, acked, confirmed, acked-inaccessible, observed or abandoned. Only rejected operations SHALL be resubmittable directly; acked operations SHALL only retry retrieval; unknown operations SHALL require reconciliation first. No operation SHALL be displayed as confirmed without Jira's acknowledgement. A create rejected with a 400 (Jira persisted nothing) MAY be resent as a NEW operation with a new operation ID.

#### Scenario: Create acknowledged but retrieval fails
- **WHEN** Jira returns key DEMO-146 for a create and the follow-up read times out
- **THEN** the operation is acked with key DEMO-146, no resubmission is offered, and retry retrieves the issue

### Requirement: Action log
jbench SHALL append one human-readable `key=value` line per write state change and per authentication/identity event to a per-identity action log with file mode 0600, never containing secrets. The `sent` line SHALL be durably written before the request is sent. Reads SHALL NOT be logged. Entries SHALL be retained 90 days by default; unresolved operations SHALL never be pruned. `jbench log` SHALL show the log and `jbench log clear` SHALL refuse while unresolved operations exist unless forced.

#### Scenario: Log line for a create
- **WHEN** the user creates "Draft rollback steps" in DEMO
- **THEN** the log contains lines with the same `op=` for `state=sent` (with project and summary), `state=acked key=DEMO-146` and `state=confirmed`

### Requirement: Crash recovery
On every start and before writes, jbench SHALL surface operations whose last logged state is sent or unknown, list them with `jbench log pending`, and reconcile them with `jbench reconcile <op>`.

#### Scenario: Killed mid-create
- **WHEN** jbench is killed after logging `sent` for a create and is started again
- **THEN** the operation is reported as unknown and offered for reconciliation

### Requirement: Create reconciliation without false confirmation
jbench SHALL attach a correlation marker to created issues where Jira supports it and SHALL confirm an unknown create only by that marker or by explicit user confirmation. A matching summary alone SHALL never confirm an operation. Candidates SHALL be shown to the user; non-interactive reconciliation without a marker match SHALL exit 10 with candidates.

#### Scenario: Earlier issue with same summary
- **WHEN** an unknown create "Investigate timeout" is reconciled and an issue with that summary created 30 seconds earlier exists without this operation's marker
- **THEN** it is not confirmed as this operation

#### Scenario: Marker match
- **WHEN** the candidate carries this operation's marker
- **THEN** the operation becomes acked with that key and no new issue is created

### Requirement: No automatic write retries and duplicate guard
jbench SHALL never automatically retry a write. Before a new create matching the project, summary and parent of an unresolved unknown create, jbench SHALL warn and require explicit confirmation (non-interactive: exit 10 unless the user names the operation to supersede).

#### Scenario: User repeats a timed-out capture
- **WHEN** the user runs the same `add` again while the first is unknown
- **THEN** jbench warns about the unresolved operation and creates nothing without confirmation

### Requirement: Transition reconciliation
For an unknown transition jbench SHALL re-read the issue and SHALL show the observed status as current state without claiming the operation succeeded; if the issue remains in its original status the user MAY explicitly resubmit.

#### Scenario: Observed target state
- **WHEN** an unknown transition to Done is reconciled and the issue is now Done
- **THEN** the card shows Done marked as observed, not as proven success
