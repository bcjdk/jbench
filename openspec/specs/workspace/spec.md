# workspace Specification

## Purpose

Provide the default interactive workspace: a cross-project Kanban board above a jbench command console, both usable at once, keyboard-first and mouse-capable, adapting to terminal size.

## Requirements

### Requirement: Split workspace and modes
Running `jbench` without arguments after initialization SHALL open a workspace with the board (project lanes × status columns, post-it cards) above the console. The user SHALL be able to switch between split, board-only and console-only modes and resize, collapse and maximize the console. Switching modes SHALL preserve console input, history, selection, scroll positions and collapsed lanes.

#### Scenario: Mode round trip
- **WHEN** the user types a partial command, switches split → board-only → console-only → split
- **THEN** the partial command, selection, scroll positions and collapsed lanes are unchanged

### Requirement: Small terminal fallback
The board SHALL switch to compact one-line cards when post-it cards do not fit, SHALL show one pane at a time below 80×24, and SHALL keep the console usable at any size.

#### Scenario: 80×24
- **WHEN** the terminal is 79×23
- **THEN** one pane is shown with a status line and the user can switch panes

### Requirement: Focus model
Focus SHALL be on the board, the console or a modal overlay. The workspace SHALL open with the board focused, unless it opens in the console-only layout. Single-key shortcuts SHALL act only when the board has focus; while the console has focus, printable keys SHALL go to the input. Escape SHALL close an overlay and return focus to its origin; Escape in the console SHALL return focus to the board without clearing input. Context-sensitive shortcut hints SHALL be visible and full help available.

#### Scenario: Starting focus
- **WHEN** the workspace opens in the split or board-only layout, or in the console-only layout
- **THEN** the board has focus, except in the console-only layout where the console input has focus

#### Scenario: Typing never triggers shortcuts
- **WHEN** the console has focus and the user types `ns`
- **THEN** the characters appear in the input and no board action occurs

### Requirement: Visible working context and state
The console prompt and workspace header SHALL show the explicit working context. Selection and filters SHALL never change it. Card and operation states SHALL be conveyed by text symbols, not colour alone; `NO_COLOR` SHALL be honoured; colours SHALL use semantic roles that users can override.

#### Scenario: Browsing does not change context
- **WHEN** context is DEMO and the user selects cards in the OPS lane
- **THEN** the prompt still shows `[DEMO]`

### Requirement: Mouse interaction
Clicking a card's empty area SHALL select it; right-clicking SHALL open a context menu with status change, new child, preview and open in Jira. Drag and drop SHALL NOT be supported in the MVP, and no mouse action SHALL change an issue's project.

#### Scenario: Status by mouse
- **WHEN** the user right-clicks a card and chooses "Change status…"
- **THEN** the transition picker for that issue opens

### Requirement: Shared state and command echo
Board actions and console commands SHALL use the same application behaviour. A confirmed mutation SHALL update both panes without manual refresh. Each visual action SHALL print its equivalent command in the console, which the user can disable.

#### Scenario: Board action echo
- **WHEN** the user creates a task from the OPS lane editor
- **THEN** the console shows `add -p OPS "<summary>"` marked as from the board
