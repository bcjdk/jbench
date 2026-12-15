# Spec Delta

## Purpose
Initialize jbench against a Jira Cloud site safely, store credentials securely, bind all local data to a verified Jira identity, diagnose problems, and optionally install the `jb` shorthand without disturbing existing commands.

## ADDED Requirements

### Requirement: Initialization without a default project
`jbench init` SHALL configure a Jira Cloud site, authenticate, verify identity and discover capabilities without requiring the user to choose a default project at any step. Optional steps (pins, aliases, inbox project, `jb` shorthand, jira-cli import) SHALL be skippable.

#### Scenario: Minimal interactive init
- **WHEN** a user runs `jbench init`, enters a valid `*.atlassian.net` site, email and API token, and skips all optional steps
- **THEN** init completes, shows the verified display name, and no project is configured as a default

#### Scenario: Non-interactive init
- **WHEN** `jbench init --site https://example.atlassian.net --email user@example.com --token-env JBENCH_API_TOKEN --yes` runs with the variable set
- **THEN** init completes without prompting and exits 0

### Requirement: Destination trust before credentials
jbench SHALL NOT send credentials to a host other than an `https` `*.atlassian.net` site origin or `https://api.atlassian.com/ex/jira/{cloudId}`. Before sending credentials, jbench SHALL perform an unauthenticated preflight confirming the site's cloud ID and base URL. Cloud and account identifiers SHALL be validated before use in file paths or URLs. Authenticated requests SHALL NOT follow redirects.

#### Scenario: Non-Atlassian host refused
- **WHEN** the user enters `https://jira.example.org`
- **THEN** init refuses before any network request and explains that only `*.atlassian.net` Jira Cloud sites are supported

#### Scenario: Redirect during authenticated request
- **WHEN** an authenticated request receives a redirect response
- **THEN** jbench treats it as an error and does not forward credentials to the redirect target

### Requirement: Credential storage
API tokens SHALL be read from the OS keychain or the `JBENCH_API_TOKEN` environment variable only. Tokens SHALL never be written to configuration files, logs, the action log, history, cache, error messages or diagnostics, and token input SHALL be hidden.

#### Scenario: Doctor output
- **WHEN** the user runs `jbench doctor`
- **THEN** the output reports credential source and status but never the token value

### Requirement: Sign-out and local data removal
`jbench logout` SHALL remove the stored keychain token for the configured identity, record an identity event, and keep other local data. `jbench logout --purge` SHALL also remove the configuration, cache, history and action log for all identities, after confirmation (`--yes` in non-interactive use; otherwise exit 3 without deleting), and SHALL refuse with exit code 2 while the action log has unresolved operations unless `--force` is given. Both SHALL warn when the token environment variable is still set, and SHALL work only outside the workspace.

#### Scenario: Purge with an unresolved operation
- **WHEN** `jbench logout --purge --yes` runs while the action log holds an operation in state `sent`
- **THEN** it exits 2 and nothing is deleted

### Requirement: Identity-scoped local data
Credentials, snapshot cache, console history and action log SHALL be scoped to the verified identity (cloud ID and account ID). Re-running init SHALL take effect only after the new identity is verified. If the active token resolves to a different account than configured, jbench SHALL stop displaying cached data and refuse writes with exit code 4.

#### Scenario: Two accounts on one site
- **WHEN** account A and account B are configured in turn on the same site
- **THEN** account B never sees account A's cached issues, history or action log

#### Scenario: Token for a different account
- **WHEN** the environment token belongs to an account other than the configured one
- **THEN** jbench clears displayed data, blocks writes, and reports "token belongs to a different account" with exit code 4

#### Scenario: Aborted reconfiguration
- **WHEN** a re-run of init fails identity verification
- **THEN** the previous configuration and credential remain in effect unchanged

### Requirement: Optional jira-cli import
Init SHALL offer to import only the server URL, login and auth type from an existing jira-cli configuration. It SHALL NOT import or reference tokens or executable settings, and imported hosts SHALL pass the destination trust checks.

#### Scenario: Import with token present in jira-cli
- **WHEN** the user imports a jira-cli config whose token is in the environment or keychain
- **THEN** jbench imports the server and login only and asks the user for the token or environment variable

### Requirement: Safe optional jb shorthand
The `jb` shorthand SHALL be opt-in, SHALL detect existing `jb` executables, aliases, functions and builtins defined via startup files in the target shell, SHALL show the exact change before installing, and SHALL be removable. Existing commands SHALL never be shadowed or overwritten. Session-only aliases are outside detection and this limitation SHALL be documented.

#### Scenario: Existing jb alias
- **WHEN** the user's zsh startup files define `alias jb=...` and the user requests installation
- **THEN** jbench leaves it untouched and offers an alternative name or skipping

#### Scenario: Idempotent install and protected uninstall
- **WHEN** install runs twice, and the user later edits the jbench block and runs uninstall
- **THEN** only one block exists, and uninstall refuses to remove the modified block without `--force`
