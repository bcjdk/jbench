# Spec Delta

## Purpose
Let users change an issue's status from the board or command line using only the transitions Jira currently allows, with clear handling of ambiguity, required fields and conflicts.

## ADDED Requirements

### Requirement: Only Jira-available transitions
Status changes SHALL use the transitions Jira reports as available for the issue at that moment. jbench SHALL NOT invent statuses or transitions.

#### Scenario: Picker contents
- **WHEN** the user presses `s` on DEMO-123 whose available transitions are Resolve, Close and Back to To Do
- **THEN** exactly those three are offered with their destination statuses

### Requirement: Target resolution
Given a target, exactly one matching transition SHALL execute directly; several SHALL open a picker (interactive) or exit 3 listing them (non-interactive); none SHALL produce an error listing available transitions.

#### Scenario: Invalid target
- **WHEN** the user runs `status DEMO-123 Archived` and no transition leads to Archived
- **THEN** jbench reports the available transitions and changes nothing

#### Scenario: Ambiguous target in a script
- **WHEN** `jbench status DEMO-123 Done --no-input` matches two transitions
- **THEN** it exits 3 listing both

### Requirement: Required transition fields
Fields required by a transition SHALL be requested using the same bounded field support as capture.

#### Scenario: Resolution required
- **WHEN** the chosen transition requires Resolution
- **THEN** jbench asks only for Resolution, offering Jira's allowed values

### Requirement: Conflicts with changed issues
If Jira rejects a transition because the issue changed, jbench SHALL report "changed in Jira", re-read the issue and offer transitions again from fresh data.

#### Scenario: Stale card
- **WHEN** another user moved DEMO-123 to Done before the user's transition is sent
- **THEN** jbench reports the conflict, updates the card, and re-offers the now-available transitions

### Requirement: No implicit project moves
Status changes SHALL never change an issue's project; no MVP interaction SHALL move an issue between projects.

#### Scenario: Status change keeps project
- **WHEN** any transition is applied to OPS-79
- **THEN** OPS-79 remains in project OPS
