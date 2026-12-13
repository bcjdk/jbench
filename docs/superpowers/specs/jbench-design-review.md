# jbench — Independent adversarial design review

**Verdict: Changes required before design approval.**

The proposed architecture is broadly sound. The most significant weaknesses concern write correctness, reconciliation, credential isolation and asynchronous state management. Several of the strongest product guarantees are currently unsupported by the mechanisms intended to deliver them.

| Severity | Findings |
|---|---:|
| BLOCKER | 4 |
| MAJOR | 12 |
| MINOR | 6 |
| OBSERVATION | 3 |
| **Total** | **25** |

**Review scope:** I reviewed Sections A and B of the supplied package without inspecting the repository or making live Jira calls. This is a design-level review. Jira-specific behavior that the package does not establish is treated as an assumption, and findings distinguish potential failure modes from demonstrated API behavior.

---

# BLOCKER

## R1 — Uncertain-create reconciliation can confirm the wrong issue

**Location:** B §1, §3.8, §6.4, §10 AC9

**Finding:** The proposed reconciliation algorithm cannot uniquely identify the issue created by a particular request.

**Evidence:**

> match the exact summary (and parent for subtasks/epic children) client-side

> Found → confirm.

Consider this sequence:

1. The user creates `Investigate timeout` in DEMO.
2. Jira successfully creates DEMO-101.
3. Thirty seconds later, the user intentionally creates another issue with the same summary.
4. The second request fails before Jira creates anything, but the client cannot determine its outcome.
5. Reconciliation finds DEMO-101 within the two-minute search window.
6. jbench confirms the second operation against DEMO-101.

This requires neither concurrency nor unusual Jira behavior. The same reporter, project, summary, parent and creation window are entirely plausible.

Even a single matching result is insufficient evidence of identity.

**Consequence:** jbench silently loses a requested task while reporting success. Subsequent actions may operate on the wrong issue. This directly violates the prohibition against presenting unconfirmed mutations as confirmed.

**Suggested resolution:**

- Investigate whether a client-generated operation identifier can be atomically included in the create request and subsequently retrieved through a supported Jira mechanism.
- Treat that capability as unverified until demonstrated.
- Without reliable correlation, display candidate matches and require explicit user confirmation.
- Exclude previously known issue IDs where possible, while recognizing that this does not establish uniqueness.
- Extend AC9 with pre-existing identical issues, concurrent identical creates, multiple candidates and false-positive reconciliation.

**An exact summary match is a discovery heuristic. It is insufficient as a confirmation mechanism.**

---

## R2 — Uncertain writes have no complete recovery lifecycle

**Location:** A §Jira semantics and integration; B §2.1, §3.8, §4.5, §6.2–6.4

**Finding:** The design requires reconciliation before retry, but pending operations exist only in process memory. Standalone commands explicitly exit after printing their result.

**Evidence:**

> pending ops, events

> Standalone CLI uses the same store and services but has no subscribers; it prints the result and exits.

> Never auto-retry creates.

Consider a standalone create that times out after submission. Jira's search index does not expose the new issue within the reconciliation window. The user closes the terminal and runs the same command later.

The new process has no record of the uncertain operation. It cannot recognize a retry or warn about the previous submission.

The same applies to a TUI crash, forced termination or shutdown during an in-flight write.

**Consequence:** A routine recovery action can create duplicates despite the explicit anti-goal. A process restart removes the very evidence required for safe recovery.

**Suggested resolution:**

Introduce a minimal, durable operation journal containing only the information necessary for reconciliation:

- Operation ID and kind.
- Site and account identity.
- Destination and submission time.
- Request fingerprint or correlation identifier.
- Known Jira issue ID, when available.
- Current operation state.

Record the operation before submission and make state transitions crash-safe. Define retention, privacy, clearing and recovery behavior.

This can remain separate from offline drafts. A journal of submitted operations does not require becoming a second task management system.

If durable recovery is explicitly rejected, narrow the guarantee and document the residual duplicate risk.

---

## R3 — Successful writes can be misclassified as failed writes

**Location:** B §3.8, §4.5, §4.6, §6.4

**Finding:** The specification does not distinguish successful mutation from successful retrieval of the resulting issue.

**Evidence:**

> On success, the service re-reads the affected issue (or uses the response) and replaces confirmed state

> On failure → op marked failed with input preserved.

> After any jbench mutation, the affected issue is re-read immediately.

A valid sequence is:

1. Jira accepts a create and returns an issue key.
2. The subsequent issue retrieval times out, is rate-limited or encounters a permission error.
3. jbench cannot populate the complete card.

The create has succeeded. Retrying it would be incorrect.

The problem also applies to transitions that succeed but whose resulting state cannot immediately be retrieved.

**Consequence:** Users may be offered a destructive retry for an already successful operation. Alternatively, the implementation may fabricate complete confirmed state from incomplete information.

**Suggested resolution:** Define separate mutation and hydration states.

| State | Permitted recovery |
|---|---|
| Definitely rejected | Correct input and resubmit |
| Submission outcome unknown | Reconcile before resubmission |
| Mutation acknowledged, details unavailable | Retry retrieval only |
| Mutation acknowledged, details retrieved | Update confirmed board state |
| Mutation acknowledged, issue inaccessible | Retain acknowledgement and explain access limitation |

A returned issue identifier must survive subsequent retrieval failures.

Add acceptance tests for successful write followed by failed retrieval, malformed success responses and cancellation between these steps.

---

## R4 — Credentials and local data are insufficiently isolated between accounts

**Location:** A §Security, privacy and development safeguards; B §6.3, §8.1, §9

**Finding:** Site hostname alone is an insufficient security boundary for credentials, cached Jira data and command history.

**Evidence:**

> Keychain entries, cache files and history files are keyed by site host from day one

> Reconfigure: re-running `init` edits in place

> TUI start: render from local snapshot cache (marked `stale` until refreshed)

Consider a user who switches from account A to account B on the same Jira Cloud site. Account A may have access to projects that account B cannot see.

Under the proposed storage model, account B can receive account A's cached issues before authentication or refresh completes. The same ambiguity applies to credentials, history and account-specific preferences.

A stale indicator provides no confidentiality protection.

**Consequence:** Cross-account disclosure of restricted Jira content, unintended credential replacement and potentially executing commands under the wrong identity.

**Suggested resolution:**

- Scope sensitive storage to deployment identity and authenticated account identity.
- Prefer stable site and account identifiers obtained during verification.
- Stage reconfiguration and commit it only after successful identity verification.
- Never load a snapshot belonging to a different or unresolved identity.
- Define behavior when authentication expires or the configured identity changes.
- Test two accounts on the same host with disjoint permissions.

This is necessary even with a single configured site and no multi-profile feature.

---

# MAJOR

## R5 — Background refresh can overwrite newer confirmed mutations

**Location:** B §3.8, §4.5–4.6, §6.2

**Finding:** The store is described as authoritative within the process, but there is no ordering rule for asynchronous responses.

**Evidence:**

> Store is the single in-process source of truth for display

> Per-issue write serialization

Write serialization does not serialize reads against writes.

Example:

1. Background refresh starts and obtains an old view of DEMO-123.
2. A transition completes and an immediate retrieval confirms Done.
3. The older refresh finishes and commits In Progress to the store.

A search result can also be older than a direct issue retrieval even when the search request began later, given the indexing lag already acknowledged in §6.4.

**Consequence:** Confirmed changes disappear or regress. A user may repeat a successful operation or lose confidence in the board.

**Suggested resolution:** Specify response ordering, per-issue mutation generations, refresh generations, and rules for merging search results with acknowledged writes. Explicitly protect recent creations from disappearing during index lag.

Test deliberately reordered responses using a controllable fake adapter.

---

## R6 — Partial refresh behavior is undefined

**Location:** A §Jira semantics and integration; B §4.6, §7, §9, §11

**Finding:** Pagination is acknowledged, but the design does not define when a collection is complete enough to replace the current board.

**Evidence:**

> token pagination (`nextPageToken`), no total count

> Background refresh every 60 s

Suppose a workload contains five pages. Pages one through three succeed, page four fails with a rate limit, and pages four and five are consequently unavailable.

The specification does not say whether previous cards are retained, removed, marked stale or mixed with the new results.

It also lacks a rule for duplicate issues across pages or interrupted pagination.

**Consequence:** Entire projects or groups of assigned tasks may disappear while the board appears successfully synchronized.

**Suggested resolution:**

- Treat each refresh as a distinct collection operation.
- Mark a collection complete only after successful pagination termination.
- Deduplicate by stable issue identity.
- Preserve previously known results on partial failure, subject to explicit access-revocation handling.
- Distinguish partial, stale and complete collection states.
- Publish a successful synchronization timestamp only for the corresponding completed operation.

---

## R7 — Uncertain transition outcomes are routed to a create-specific algorithm

**Location:** B §3.7–3.8, §4.5, §6.4

**Finding:** The generic uncertain-write handling delegates to a reconciliation mechanism that only describes issue creation.

**Evidence:**

> Uncertain (timeout, connection reset after send): `?`; reconcile before allowing retry (§6.4).

Section 6.4 searches for newly created issues. It provides no recovery procedure for a transition on an existing issue.

A transition can succeed while its response is lost. The issue may subsequently move again through automation or another user's action. A transition may also have effects beyond a visible status change.

**Consequence:** Retrying may repeat workflow effects. Equating the current status with proof of a particular transition can incorrectly report success.

**Suggested resolution:** Define a separate reconciliation policy for transitions. Record the original issue state, transition identity, expected destination and acknowledgement state. Re-fetch the issue and available transitions before offering further actions.

Where execution cannot be established, distinguish an observed target state from a proven successful operation.

---

## R8 — Assignment fallback does not establish the promised result

**Location:** B §3.6, §4.2, §7, §10 AC7

**Finding:** The specification conflates omitting assignment, explicitly requesting no assignee and obtaining an unassigned issue.

**Evidence:**

> offers "create unassigned"

> `--unassigned` skips assignment.

These are equivalent only if Jira's project configuration and create semantics guarantee that omitting the assignee produces an unassigned issue. That behavior is not established in §7.

The same design assumes that assignment failure can be distinguished reliably from other validation failures.

**Consequence:** The issue may receive a project-defined default assignee or be rejected. jbench could misrepresent ownership and place the card in the wrong view.

**Suggested resolution:**

- Define separate semantics for assigning to self, accepting the project default and explicitly requesting no assignee.
- Verify how Jira represents and permits each operation.
- Report actual assignment from the confirmed issue.
- Handle projects that prohibit unassigned issues.
- Extend AC7 to cover rejection, default assignment, explicit unassignment and changed assignment after creation.

---

## R9 — Created-by-me, reported-by-me and assigned-to-me are insufficiently distinguished

**Location:** A §Navigation, context and capture; B §1, §3.6, §4.2, §6.4, §8.1

**Finding:** The product promises a created-by-me view, while different sections use creator and reporter concepts without establishing their equivalence.

**Evidence:**

> a separate created-by-me view

> discover relevant projects (assigned/reported recently)

> reporter = currentUser()

The package does not establish that the reporter always equals the creating account. It also does not specify the actual query contract for `list --created`.

**Consequence:** A created issue may be missing from the promised recovery view, particularly when assignment fails. Reconciliation and project recommendations may also operate on different populations than users expect.

**Suggested resolution:** Define precisely which Jira identity field determines each view. Establish the corresponding query and permission assumptions. Keep creation identity, reporting identity and assignment independent.

Include fixtures where all three identities differ.

---

## R10 — Required-field handling is substantially underspecified

**Location:** A §Navigation, context and capture; B §3.6–3.7, §7, §10 AC8, §12

**Finding:** The design assumes that discovering a missing field is enough to construct a valid interaction for completing it.

**Evidence:**

> prompt for named fields

> Required transition fields → prompt only for those.

Knowing a field's name does not establish its input representation, permitted values, validation constraints or available lookup mechanism.

The design also acknowledges that create metadata may be incomplete.

Potential cases include account selection, multi-value fields, cascading choices, rich text, restricted options and fields supplied by extensions.

**Consequence:** The MVP may work on simple projects while repeatedly failing on ordinary configured enterprise workflows. It could also enter an endless validation-and-retry cycle.

**Suggested resolution:** Specify a bounded MVP field-support matrix covering field discovery, input, serialization and error handling. Provide an explicit unsupported-field outcome that preserves the user's entered values and offers an appropriate Jira browser path.

AC8 should cover at least one non-text field, incomplete metadata, multiple missing fields, inaccessible values and unsupported field types.

---

## R11 — The Click/Textual integration lacks a safe asynchronous execution contract

**Location:** B §2.4, §4.1, §6.1–6.2, §11

**Finding:** Reusing command definitions is sensible. Directly invoking the same Click group inside an asynchronous TUI leaves several important execution responsibilities unresolved.

**Evidence:**

> dispatched to the same Click command group in-process (`standalone_mode=False`)

> Standalone CLI wraps commands in `asyncio.run`. TUI runs services in Textual workers

The design does not explain:

- How a synchronous command callback hands an asynchronous operation to the existing event loop.
- How interactive prompts are suspended and resumed through TUI overlays.
- How command help, validation errors and output avoid writing directly to the terminal.
- How cancellation and command exceptions are isolated from the application.
- Whether workers operate on the event loop or in threads.

The package provides no supporting framework experiment.

**Consequence:** Commands that work independently may block the TUI, bypass its renderer, interfere with terminal ownership or behave differently between interfaces.

**Suggested resolution:** Separate command parsing from execution through a typed command request. Let both interfaces invoke the same asynchronous application service, with interface-specific mechanisms for prompts and rendering.

Require an early proof of concept covering help, invalid arguments, an asynchronous command, a required-field prompt, cancellation and concurrent navigation.

Complete that experiment before treating the integration approach as settled.

---

## R12 — Untrusted content can cross the markup and action boundary

**Location:** A §Security, privacy and development safeguards; B §3.5, §5.2–5.3, §11

**Finding:** The sanitization policy addresses terminal control characters but does not explicitly address interpretation of untrusted text as rendering markup or interactive actions.

**Evidence:**

> All Jira-sourced text ... is stripped of C0/C1 control characters ... and bidi override characters

> link regions rendered as styled spans with click actions

A summary or project name can contain ordinary printable characters that resemble renderer markup. Removing control characters does not make such text safe to pass through an interpreting markup layer.

The risk depends on how the chosen Textual/Rich rendering APIs are used. The specification does not constrain that choice.

**Consequence:** Untrusted content could change presentation, obscure warnings, impersonate interface elements or create unintended interactive regions if interpreted as markup.

**Suggested resolution:**

- Render Jira content through literal-text APIs.
- Construct formatting and link actions separately from untrusted values.
- Allow only application-owned action identifiers and validated entity arguments.
- Include printable markup, malformed markup, misleading directionality and nested link-like text in the sanitizer and interaction corpus.

This should be an architectural invariant across all renderers.

---

## R13 — Credential destination validation occurs too late

**Location:** A §Public distribution and initialization; B §5.1, §7, §8.1, §9

**Finding:** Cloud-only onboarding accepts an HTTPS host and verifies the server after selecting credentials. The trust boundary for sending credentials is unspecified.

**Evidence:**

> Site URL (normalised to `https://<host>`; reject non-https).

> Verify: `GET /myself` ... `GET /serverInfo` (baseUrl matches site)

For classic authentication, a mistyped, imported or otherwise incorrect HTTPS destination may receive credentials before the application has established that it is an appropriate Jira Cloud destination.

A server reporting a matching base URL does not independently establish its trustworthiness.

Redirect behavior and the relationship between imported configuration and existing credential references are also unspecified.

**Consequence:** A configuration error could disclose an API token to an unintended endpoint.

**Suggested resolution:** Define a Cloud-specific destination trust policy before authenticated requests. Validate origins strictly, separate API and browser destinations, prohibit credential forwarding across untrusted origin changes and bind credentials to previously verified identities.

Specify how custom domains, redirects and imported hosts are handled. Test wrong-host and cross-origin cases with synthetic servers.

---

## R14 — Token-command support introduces an undefined executable trust boundary

**Location:** A §Security, privacy and development safeguards; B §6.3, §8.1, §9

**Finding:** The token-command mechanism is listed as a credential provider without defining its execution or trust model.

**Evidence:**

> OS keychain / env / token command

> jbench may reference it via token command

A token provider is executable configuration. Relevant design decisions include whether it accepts shell expressions, which working directory it inherits, how its output is captured, whether imported configuration can select it and how failures are reported.

The secret-handling policy alone does not resolve these questions.

**Consequence:** Configuration import or resolution may trigger unexpected program execution. Credential output or diagnostic messages may leak through normal error reporting.

**Suggested resolution:** Require explicit user configuration of trusted providers. Use structured executable arguments, avoid implicit shell evaluation, bound execution time and output, and prevent provider output from appearing in diagnostics.

Do not automatically convert imported executable configuration into an active credential provider.

Consider deferring token commands from the first slice if these guarantees cannot be established.

---

## R15 — The standalone CLI lacks a complete scripting contract

**Location:** A §Unified CLI and TUI; B §4.1–4.4, §5.2, §8.1, §10

**Finding:** The baseline explicitly requires scripting support. The design specifies some output formats and one non-interactive destination failure, but leaves most automation behavior undefined.

**Evidence:**

> In non-interactive standalone use, step 5 is an error with a hint

> `--json` / `--csv` and non-TTY stdout: never any escape sequences

Missing decisions include:

- How non-interactive execution is selected.
- What occurs when required fields are missing.
- How ambiguous transitions and issue types are handled.
- How errors and warnings are separated from structured results.
- Stable exit codes.
- How an uncertain write differs from a definite rejection in automation.
- Whether partial results can be consumed safely.
- Whether write commands provide structured results.

**Consequence:** Scripts may hang waiting for input, parse human diagnostics as data or automatically retry an operation that already succeeded.

**Suggested resolution:** Establish a small public CLI contract before release. Define prompt policy, stdout/stderr separation, machine-readable success and error schemas, and stable exit categories.

An uncertain mutation should have a distinct outcome that communicates that blind retry is unsafe.

---

## R16 — Project and parent destination safety has unresolved edge cases

**Location:** A §Navigation, context and capture; B §3.6, §4.3–4.4, §6.3

**Finding:** The destination precedence is clear for ordinary cases, but its identity and validation rules remain incomplete.

**Evidence:**

> Parent is an epic (hierarchy level 1) → create a standard child

> Hierarchy level is read from the parent's issue type, not from its name.

The design provides no explicit handling for:

- Missing or unexpected hierarchy levels.
- Projects with no eligible subtask type.
- Multiple localized or custom issue types.
- Parent issues moved between selection and submission.
- Alias collisions with actual project keys.
- Remembered type preferences invalidated by project configuration changes.
- Stale or inaccessible inbox projects.

It also extends the accepted subtask action into standard-child creation under an epic, which changes the kind of issue created.

**Consequence:** A deliberately targeted capture may produce the wrong issue type, fail repeatedly or silently fall through to a different destination.

**Suggested resolution:** Define destination resolution as a validated operation that yields stable project, issue-type and parent identifiers. Reject unresolved or changed destinations explicitly. Never fall through to another project after the user has selected an invalid destination.

Require explicit presentation of the standard-child behavior before submitting an epic child.

---

# MINOR

## R17 — Keyboard activation does not cover every required hyperlink

**Location:** A §Hyperlinks and interaction; B §3.4–3.5, §5.2

**Finding:** The defined keyboard shortcut opens the selected issue. It does not establish how to activate every other entity reference.

**Evidence:**

> `o` → open selected in Jira.

The baseline also requires keyboard-accessible project names, parent references, epics, child issues and linked issues.

**Consequence:** Keyboard-only users cannot necessarily reach all destinations that mouse users can activate.

**Suggested resolution:** Define link traversal within previews and console results, or provide a contextual list of related Jira destinations. Add keyboard-only acceptance tests for each entity class.

---

## R18 — Project link authorization and validity are not adequately established

**Location:** A §Hyperlinks and interaction; B §5.1, §10 AC2, §13

**Finding:** The design treats a syntactically valid key and configured site as enough information to generate a link, while the baseline requires an authorized, valid destination.

**Evidence:**

> Project ... `{site}/browse/{PROJECTKEY}` (Jira redirects to the project's board).

Section 13 explicitly identifies this redirect as unverified.

**Consequence:** Project links may be broken, redirect to an unintended destination or imply access that has not been established. AC2 cannot be fully satisfied using synthetic rendering tests alone.

**Suggested resolution:** Define the evidence required for a resolvable entity, including how restricted references and stale metadata are handled. Keep project URL support explicitly provisional until the route is verified. Separate automated link construction tests from actual destination verification.

---

## R19 — Compact subtask layout can contradict workflow placement

**Location:** B §3.1, §6.5

**Finding:** Grouping subtasks beneath parents conflicts with independent workflow columns.

**Evidence:**

> subtasks indented ... under the parent in compact mode

Consider a parent in To Do with a subtask in Done. Alternatively, the parent may belong to another user and be absent from the assigned board.

**Consequence:** A subtask may appear under the wrong workflow stage, disappear completely or require an artificial parent card.

**Suggested resolution:** Give each issue's workflow position precedence. Group visually only when parent and child occupy the same visible lane and column. Otherwise render a compact parent reference.

Test unassigned parents, filtered parents and divergent parent/child statuses.

---

## R20 — Workflow time-window semantics are undefined

**Location:** B §3.1, §4.6, §6.5

**Finding:** The meaning of the Done column's seven-day window is unspecified.

**Evidence:**

> Done (last 7 days)

This could refer to the resolution date, last update, creation date or time of entry into a Done-category status.

The design also does not specify how reopened issues, completed issues with missing dates or time-zone boundaries are handled.

**Consequence:** Completed work can disappear unexpectedly or remain visible indefinitely. Different implementations can satisfy the wording while producing different boards.

**Suggested resolution:** Define the relevant event, time zone, boundary conditions and fallback when that event cannot be determined. Confirm the chosen query is supported before making it the default.

---

## R21 — Shell conflict detection cannot guarantee the current shell's state

**Location:** A §Naming and command entry points; B §8.3, §10 AC11

**Finding:** Launching a new interactive shell is an approximation of the user's existing shell session.

**Evidence:**

> Detection in the user's actual shell ... via `$SHELL -ic`

Session-local aliases and functions may differ from startup configuration. The selected shell may also differ from the shell represented by the environment.

The baseline already qualifies detection by technical feasibility, while AC11 is expressed without that qualification.

**Consequence:** The shorthand may unexpectedly shadow a session-specific command, and the acceptance criterion may promise more than the detection mechanism can demonstrate.

**Suggested resolution:** Document the detection boundary, identify the target shell explicitly and show the proposed change before installation. Skip installation when confidence is insufficient.

Make uninstall preserve user-modified marked blocks unless explicitly confirmed.

---

## R22 — Performance claims lack reproducible measurement conditions

**Location:** B §3.1, §9, §11–12

**Finding:** Numeric targets are a good start, but the workload and measurement protocol remain undefined.

**Evidence:**

> Keystroke echo in console / selection move ≤ 50 ms p95

> TUI first frame from cache ≤ 1.5 s cold start

> reference machine with the fake adapter

There is no reference dataset, hardware description, terminal size for benchmarks, sample count, warm-up policy or definition of when a repaint becomes observable.

Section 12 also proposes revisiting packaging if `jbench list` exceeds its target, although §9 specifies a target for `--help` and none for `list`.

**Consequence:** Performance regressions can go undetected, particularly with hundreds of projects, large issue collections and complex layouts.

**Suggested resolution:** Establish reproducible small, typical and stress datasets. Define timing boundaries, environment, repetitions and percentile calculation. Measure `list` separately from `--help`, and distinguish application processing time from visible terminal rendering.

---

# OBSERVATIONS

## R23 — The chosen architecture is appropriate, but the adapter contract needs behavioral semantics

**Location:** B §2.3–2.4, §6.1, §11

**Finding:** A modular monolith with REST and fake adapters is a proportionate choice. The risk lies in treating matching Python interfaces and synthetic fixtures as sufficient proof of equivalent behavior.

**Evidence:**

> the fake adapter must pass the same contract suite

If both adapters embody the same mistaken assumption about Jira, that suite will pass.

**Consequence:** The team may acquire high test coverage without corresponding confidence in the external integration.

**Suggested resolution:** Make adapter contracts describe behavioral guarantees, including partial responses, delayed visibility, ambiguous outcomes and authorization failures. Track which guarantees are derived from documentation, which are simulated and which have been demonstrated against Jira.

Avoid adding Data Center compatibility abstractions until a specific incompatibility requires them.

---

## R24 — Several baseline UX requirements lack explicit acceptance coverage

**Location:** A §Workspace UX and §Public distribution and initialization; B §3, §8.1, §10

**Finding:** The specification appropriately states that it does not repeat every baseline requirement. However, several requirements have no obvious acceptance test or implementation commitment.

**Evidence:** The baseline requires visual status changes through keyboard and mouse controls, scrollable console output, workflow mapping offers during onboarding and preservation of relevant layout preferences.

The design explains the keyboard status picker and mouse link activation more clearly than the mouse path for initiating transitions. Workflow mapping is primarily described as configuration-file editable.

**Consequence:** These requirements may disappear during vertical-slice planning despite remaining part of the baseline.

**Suggested resolution:** Add a lightweight requirements-to-acceptance traceability table during planning. Explicitly identify accepted deferrals and cover the missing interaction paths.

---

## R25 — Verification status is responsibly acknowledged but inconsistently represented

**Location:** B §7, §8.1, §10–13

**Finding:** The final decision to defer live Jira verification is responsible. Some earlier sections nevertheless express unverified behavior as settled implementation facts.

**Evidence:**

> All "verify on a Cloud test site" items ... are recorded as **unverified assumptions**

Earlier sections depend on project URL redirects, scoped-token capabilities, transition metadata, hierarchy interpretation and assignment behavior.

Mocked contract tests can verify how the client responds to a chosen representation. They cannot establish that the actual deployment supplies that representation.

**Consequence:** A public support claim could be inferred from synthetic acceptance tests even while central integration assumptions remain unresolved.

**Suggested resolution:** Maintain a single verification register with entries categorized as:

- Documented.
- Assumed.
- Verified against synthetic fixtures.
- Verified against an approved live deployment.
- Unsupported or deferred.

Connect release and support-matrix claims to that register. Preserve the existing prohibition on unapproved live Jira operations.

---

# Overall assessment

The design is a credible foundation for a focused, terminal-native Jira client. Its strongest decisions are the modular monolith, shared application services, explicit destination precedence, separation of working context from selection, and commitment to confirmed Jira state. I would retain those decisions and the proposed technology stack. **I would withhold design approval until R1–R4 are resolved**, particularly because the current reconciliation algorithm can silently confirm the wrong issue and the credential model can disclose cached information across accounts. The next priority is a precise asynchronous state model covering acknowledgement, retrieval, partial refresh, response ordering and uncertain transitions. The remaining major findings should be resolved or explicitly accepted before implementation planning. These corrections can be made without introducing a general offline synchronization engine, a plugin architecture or a substantially larger product scope.
