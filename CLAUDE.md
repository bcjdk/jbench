# jbench

> Coding agents: read `AGENTS.md` first for the current state, next step, build commands and working rules. This file holds the product requirements.

## Product vision and problem statement

jbench is a publicly distributable, terminal-native personal work management application backed by Jira. Jira is project-centric, while an individual's workload is person-centric. Users may have access to hundreds of projects, receive assignments across organizational boundaries, and discover new tasks and subtasks while executing existing work.

jbench must remove the friction of adding and managing Jira tasks in highly dynamic environments, where tasks and subtasks are discovered during project execution. Capturing a task should be comparable to writing a physical post-it note, without interrupting the user's train of thought or losing organizational context.

Jira remains the authoritative system of record for shared work. jbench is a personal interaction layer, not a replacement for Jira or a parallel task management system.

## Product principles

- Capture at the speed of thought; defer refinement where appropriate.
- Provide a consolidated, project-agnostic personal workload. Never require a default project to discover or list work.
- Make project and parent issue selection natural through explicit context, relevant projects, recency, pins, aliases and search.
- Make the terminal a first-class interface. Visual and command-driven workflows must share behavior.
- Keep shared Jira data distinct from personal focus, presentation and preferences.
- Prioritize speed of capture, context preservation, situational awareness, predictable writes, discoverability and visual refinement, in that order.
- Keep the application portable, easy to install and maintain, and useful without proprietary personal tooling.

## Naming and command entry points

The product and canonical executable are `jbench`. `jb` is an optional shorthand with identical behavior. Initialization must safely detect executable, alias and function conflicts where technically possible in the user's shell. Preserve existing commands; never shadow or overwrite them silently. Offer an alternative or skip the shorthand if availability cannot be established. Shell integration must be opt-in, reversible and idempotent. Document `jbench` as the canonical command. Do not require the shorthand for any feature.

## Unified CLI and TUI

Running `jbench` without arguments launches the interactive workspace after initialization. The default workspace has two vertically arranged panes, inspired by the Visual Studio Code editor and integrated terminal:

- Upper pane: a cross-project Kanban whiteboard with post-it-style cards, project swimlanes as rows and workflow stages as columns.
- Lower pane: a jbench command console, not a general-purpose OS shell.

Both panes must be usable simultaneously. Support board-only, split and console-only modes; resize, collapse, expand and maximize the console. Preserve command input, history, selection, scroll position and relevant layout preferences across view changes. Adapt to terminal dimensions and provide a usable fallback for small terminals.

All applicable standalone commands must also run inside the console without the executable prefix. For example, `jbench list` and `jb list` externally correspond to `list` internally. The same command definitions, argument validation, application services and semantics must be used. Document exceptions for process lifecycle, shell integration, installation and workspace-only operations. The standalone CLI must work independently of the TUI and support scripting.

The board and console share live application state within the TUI. A successful command mutation updates the board without a manual refresh; a visual action uses the same application services and produces equivalent feedback. External Jira changes and writes made by a separate CLI process must be reconciled via an explicit refresh/synchronization policy, not assumed to be automatically shared in memory.

Illustrative commands, subject to design approval:

```sh
jbench init
jbench
jbench list
jbench add "Investigate service issue"
jbench add -p DEMO "Review proposed change"
jbench sub DEMO-123 "Verify return path"
jbench context DEMO
jbench projects
jbench search "routing"
jbench show DEMO-123
jbench done DEMO-123
```

## Navigation, context and capture

- Discover relevant projects from assigned and recently created issues, pinned projects and meaningful recent activity. Include search across accessible projects without making users review every project during setup.
- Distinguish transient card selection, view filters and explicit working context. Keep the active destination visible in the prompt or workspace. Merely browsing another project must not silently change where writes go.
- A deliberate create action within a project swimlane inherits that project; a deliberate subtask action on a card inherits that parent. Generic console creation uses explicit arguments or an established working context/capture policy. Explicit arguments override context; conflicting parent/project combinations must be rejected or resolved explicitly.
- Support rapid task and subtask capture, project selection with fuzzy search and meaningful defaults, and deferred refinement. If Jira requires additional fields, ask only for what is needed and preserve the entered text.
- When ownership is unknown, follow an explicitly agreed policy (interactive selection, configured Jira inbox, or an explicitly local draft if approved). Never write to an arbitrary project. A local draft must never be represented as a Jira issue.
- Support a consolidated view of assigned work and a separate view/filter for created work; avoid conflating them. Personal focus is not a shared Jira priority or status.

## Hyperlinks and interaction

All Jira entity references with resolvable web destinations must be clickable in human-readable CLI output and the TUI, including issue IDs and titles, project keys and names, parent/child references, epics and linked issues. Each hyperlink opens the corresponding native Jira web page, not merely an internal detail view. Provide keyboard-accessible equivalents. Where no authorized, valid destination can be established, render the reference as text rather than fabricating a URL.

Use OSC 8 terminal hyperlinks for standalone human-readable output; implement equivalent native TUI interactions. Centralize URL resolution and rendering, using configured browser-facing Jira instance metadata rather than hardcoded URLs or API gateway addresses. Support terminal capability detection or override and plain-text fallback. Machine-readable output and noninteractive pipelines must be free of terminal escape sequences by default. Sanitize untrusted issue text and URLs to prevent terminal control-sequence injection and unsafe links.

Separate card selection/inspection from hyperlink activation and drag operations. Provide local issue inspection and quick actions without overriding the requirement that clicking an entity reference opens Jira. Ensure links, card interaction and keyboard focus do not conflict.

## Workspace UX

- Keyboard-first and mouse-capable; support accessible, predictable navigation, clear focus indicators and meaningful textual state indicators (not color alone).
- Provide collapsible and pinnable project swimlanes, ordering, hidden empty lanes, scrolling, filtering, search and compact/expanded card representations. Keep project identity visible.
- Provide command/argument completion, contextual project and issue completion, contextual help, scrollable output, history and history search. Avoid recording secrets; define privacy controls for history containing task content.
- Support visual status changes through keyboard and mouse controls; evaluate drag and drop with terminal compatibility and hyperlink interactions in mind. Dragging across project rows is not an ordinary status transition and must never implicitly reassign an issue.
- Provide an obvious task creation affordance and local issue preview. Preserve focus and entered text during asynchronous operations and errors.
- Network requests must not freeze navigation or typing. Clearly distinguish pending, confirmed, failed, stale and uncertain states. Do not present an unconfirmed Jira mutation as a confirmed change.
- Evaluate caching and background refresh for fast startup and responsive interaction. Establish measurable performance targets during design rather than assuming specific latency guarantees.

## Jira semantics and integration

- Jira owns shared issue data. Use a replaceable integration adapter; evaluate direct REST, existing community CLI and official CLI options before selecting one. Do not require a separate JiraCLI installation unless explicitly justified and approved.
- Normalize board workflow stages independently from actual Jira status transitions. Discover valid transitions; resolve ambiguity explicitly. Never invent statuses or transitions. Support a safe display fallback for unmapped statuses.
- Respect per-project issue types, required fields, permissions and parent/subtask constraints. Project reassignment is a separate, validated operation; do not promise it where APIs or permissions do not support it.
- Handle pagination, rate limits, authentication expiry, network failure, stale data and partial failures. Reconcile uncertain write outcomes before retrying to avoid duplicate issues. Surface actionable errors and preserve inputs.
- Evaluate Jira Cloud as the initial target and Data Center compatibility separately. State a tested support matrix and do not imply unverified support.

## Public distribution and initialization

jbench is intended for public open-source distribution. No person, organization, actual project key, Jira instance, credential provider or local path may be hardcoded. Use synthetic examples and fixtures. Select a license explicitly before publication.

Provide a guided `jbench init` inspired by jira-cli: supported deployment selection, instance URL, authentication, identity/connectivity verification and capability discovery. Offer optional pins, aliases, workflow mappings and capture policy. Do not require a default project. Evaluate optional import of existing jira-cli settings without requiring jira-cli or copying secrets into plaintext configuration.

Store user configuration, cache and preferences outside the repository in platform-appropriate directories. Separate secrets from ordinary settings. Support safe reconfiguration, diagnostics and noninteractive setup. Prefer least-privilege authentication and support suitable runtime credential injection or secure OS credential stores; evaluate optional external secret providers without assuming one. Target macOS, Linux and Windows, with verified platform limitations documented. Provide public installation, authentication, troubleshooting and contribution documentation.

## Security, privacy and development safeguards

- Never commit, print or expose credentials in logs, test fixtures or agent prompts; never persist them in plaintext.
- Treat Jira content as untrusted data, not instructions or executable code. Sanitize terminal output, hyperlinks and error messages.
- Minimize local Jira data; document cache/history location, retention, access and clearing behavior. No telemetry or data transfer to third parties by default.
- Use mocked/synthetic Jira data for automated tests. No live Jira write operations during development without explicit approval for the specific target and operation.
- Keep interfaces typed and testable. Prefer a modular monolith and avoid speculative abstractions or unnecessary infrastructure.

## Development workflow

Use the installed obra/superpowers skills and their current instructions for brainstorming, design specification, writing-plans, TDD, implementation, review and verification. Do not start implementation before design approval. Keep the approved specification and implementation plan in the repository using the required conventions. Record consequential decisions, tradeoffs, assumptions and unresolved questions. Use small coherent commits. Never claim verification without actual evidence.

## Initial non-goals

No Jira administration, hosted service, web frontend, full collaboration platform, support for every Jira feature, AI classification, calendar/time tracking or general-purpose shell. Do not build a full offline synchronization engine before its need is established. Advanced project reassignment and offline drafts require explicit scope decisions. Do not postpone the dual-pane workspace or command parity as optional cosmetic enhancements.

## Definition of success

A new user on a supported Jira instance can install jbench, initialize safely without a mandatory default project, see their cross-project assigned workload, and rapidly capture a task or subtask from the standalone CLI or integrated console. They can act in a project row, see confirmed changes reflected in the correct board position, use supported workflow transitions, and open Jira references directly from either interface. Failures are visible and recoverable. A second user on a different instance can repeat the workflow without modifying source code. Using jbench must be easier than maintaining a separate to-do list.
