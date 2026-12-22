# Spec Delta

## Purpose
Let users change an issue's status from the board or command line using only the transitions Jira currently allows, with clear handling of ambiguity, required fields and conflicts.

## ADDED Requirements

### Requirement: Only Jira-available transitions
Status changes SHALL use the transitions Jira reports as available for the issue at that moment. jbench SHALL NOT invent statuses or transitions.

#### Scenario: Picker contents
- **WHEN** the user presses `s` on DEMO-123 whose available transitions are Resolve, Close and Back to To Do
- **THEN** exactly those three are offered with their destination statuses

#### Scenario: No transitions available
- **WHEN** Jira reports no transitions for DEMO-123 (the workflow ends there, or the user lacks permission)
- **THEN** jbench exits 6 saying none are available to the user (permission may be the cause) and changes nothing

### Requirement: Target resolution
Given a target, exactly one matching transition SHALL execute directly; several SHALL open a picker (interactive) or exit 3 listing them (non-interactive); none SHALL exit 6 with an error listing the available transitions.

#### Scenario: Invalid target
- **WHEN** the user runs `status DEMO-123 Archived` and no transition leads to Archived
- **THEN** jbench exits 6, reports the available transitions and changes nothing

#### Scenario: Ambiguous target in a script
- **WHEN** `jbench status DEMO-123 Done --no-input` matches two transitions
- **THEN** it exits 3 listing both

### Requirement: Done shortcut
`done KEY` SHALL consider only transitions whose destination is in the Done status category: exactly one SHALL execute, several SHALL open the picker (interactive) or exit 3 (non-interactive), none SHALL exit 6. If any available transition has an unrecognised status category, `done` SHALL always require a choice and never run unattended.

#### Scenario: One Done transition
- **WHEN** `jbench done DEMO-123` finds exactly one available transition to Done and all categories are known
- **THEN** it executes that transition

#### Scenario: Unknown status category
- **WHEN** any available transition has an unrecognised status category
- **THEN** `done` offers the transitions and never runs without a choice, even when only one is available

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

#### Scenario: Card stale before the picker
- **WHEN** the card says In Progress but Jira reports In Review when the user opens the transition picker
- **THEN** jbench notes `DEMO-123 changed in Jira: now In Review`, updates the card, and builds the picker from In Review

### Requirement: No implicit project moves
Status changes SHALL never change an issue's project; no MVP interaction SHALL move an issue between projects.

#### Scenario: Status change keeps project
- **WHEN** any transition is applied to OPS-79
- **THEN** OPS-79 remains in project OPS
