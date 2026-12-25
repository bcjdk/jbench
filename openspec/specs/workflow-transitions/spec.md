# workflow-transitions Specification

## Purpose

Let users change an issue's status from the board or command line using only the transitions Jira currently allows, with clear handling of ambiguity, required fields and conflicts.

## Requirements

### Requirement: Only Jira-available transitions
Status changes SHALL use the transitions Jira reports as available for the issue at that moment. jbench SHALL NOT invent statuses or transitions. Transitions whose destination is the issue's current status SHALL NOT be offered, matched or sent.

#### Scenario: Picker contents
- **WHEN** the user presses `s` on DEMO-123 whose available transitions are Resolve, Close and Back to To Do
- **THEN** exactly those three are offered with their destination statuses

#### Scenario: Current status is not offered
- **WHEN** the user presses `s` on DEMO-123 in In Progress and Jira offers In Progress (to itself), Resolve and Close
- **THEN** only Resolve and Close are offered

#### Scenario: Target is the current status
- **WHEN** the user runs `jbench status DEMO-123 "In Progress"` on an issue in In Progress
- **THEN** jbench exits 6 saying the issue is already in that status, and sends nothing

#### Scenario: Status identity cannot be verified
- **WHEN** the status ids are missing and `jbench status DEMO-123 Done --no-input` would otherwise run
- **THEN** it exits 3 saying the status identity could not be verified, and sends nothing

#### Scenario: Picker line labels
- **WHEN** a transition's name equals its destination (`In Progress`) and another is named `Start progress` leading to In Progress
- **THEN** the lines read `In Progress` and `Start progress → In Progress`

#### Scenario: No transitions available
- **WHEN** Jira reports no transitions for DEMO-123 (the workflow ends there, or the user lacks permission)
- **THEN** jbench exits 6 saying none are available to the user (permission may be the cause) and changes nothing

### Requirement: Same-status comparison
"The same status" SHALL be decided by status id when both the issue and the transition (or the two issue reads) carry a well-formed one (letters, digits, `_`, `-`, at most 64; anything else counts as absent); otherwise by status name, and such a name-only comparison SHALL never permit an unattended send.

#### Scenario: Ids absent at the first reads
- **WHEN** the issue or transitions carry no well-formed status id
- **THEN** interactive jbench shows the picker; non-interactive exits 3 (`ambiguous_transition`, "could not verify the status identity") and sends nothing

#### Scenario: Id lost at the pre-send re-read
- **WHEN** the issue and transitions carried ids but the re-read before an unattended send carries none
- **THEN** jbench exits 7 (changed in Jira), sends nothing and logs no operation

#### Scenario: Renamed status
- **WHEN** the issue is In Progress (id 3) and a transition leads to "Doing" (id 3)
- **THEN** that transition is treated as leading to the current status and is not offered

### Requirement: Target resolution
Given a target, exactly one matching transition SHALL execute directly; several SHALL open a picker (interactive) or exit 3 listing them (non-interactive); none SHALL exit 6 with an error listing the available transitions. A TARGET that names the issue's current status SHALL exit 6 ("already in …") before the transition-name fallback is tried, so a transition merely named like the current status is never executed by accident.

#### Scenario: Invalid target
- **WHEN** the user runs `status DEMO-123 Archived` and no transition leads to Archived
- **THEN** jbench exits 6, reports the available transitions and changes nothing

#### Scenario: Transition named like the current status
- **WHEN** DEMO-123 is in To Do and a transition named "To Do" leads to In Progress, and the user runs `status DEMO-123 "To Do"`
- **THEN** jbench exits 6 and sends nothing

#### Scenario: Ambiguous target in a script
- **WHEN** `jbench status DEMO-123 Done --no-input` matches two transitions
- **THEN** it exits 3 listing both

### Requirement: Done shortcut
`done KEY` SHALL consider only transitions whose destination is in the Done status category: exactly one SHALL execute, several SHALL open the picker (interactive) or exit 3 (non-interactive), none SHALL exit 6. If any available transition has an unrecognised status category, `done` SHALL always require a choice and never run unattended. `done` on an issue already in a Done-category status SHALL exit 6 and send nothing.

#### Scenario: One Done transition
- **WHEN** `jbench done DEMO-123` finds exactly one available transition to Done and all categories are known
- **THEN** it executes that transition

#### Scenario: Already Done
- **WHEN** `jbench done DEMO-123` runs on an issue in a Done-category status that has a Done to Done or Done to Closed transition
- **THEN** it exits 6 saying the issue is already Done, and sends nothing

#### Scenario: Unknown status category
- **WHEN** any available transition has an unrecognised status category
- **THEN** `done` offers the transitions and never runs without a choice, even when only one is available

#### Scenario: Unknown category on a self-transition
- **WHEN** the only unrecognised-category transition leads to the issue's current status and one other transition leads to Done
- **THEN** `done` still never runs unattended (the check uses Jira's full list)

### Requirement: Required transition fields
Fields required by a transition SHALL be requested using the same bounded field support as capture.

#### Scenario: Resolution required
- **WHEN** the chosen transition requires Resolution
- **THEN** jbench asks only for Resolution, offering Jira's allowed values

### Requirement: Conflicts with changed issues
If Jira rejects a transition because the issue changed, jbench SHALL report "changed in Jira", re-read the issue and offer transitions again from fresh data. jbench SHALL re-read the issue before every send, prompted or not; if its status differs from the one the transitions were read for (by the same comparison rule), nothing SHALL be sent in that round. A restarted interactive round that finds the target already reached SHALL exit 6; a non-interactive one exits 7.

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
