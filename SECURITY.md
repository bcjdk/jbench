# Security

## Reporting a vulnerability

Please do not open a public issue. Use the repository's private vulnerability
reporting ("Security" tab, "Report a vulnerability") and include steps to
reproduce. Do not include real tokens or private Jira data in the report.

## Token handling

- Stored in the OS keychain, or read from `JBENCH_API_TOKEN` (or the variable
  named by `--token-env`). Never written to config, the action log, history or
  error messages.
- Credentials are sent only to your `*.atlassian.net` site (classic tokens) or
  `api.atlassian.com/ex/jira/<cloudId>` (scoped tokens). Redirects are refused
  on authenticated requests, so credentials are never forwarded.
- A token that belongs to a different account than the configured one is
  rejected (exit code 4). `jbench doctor`, every write (`add`, `sub`,
  `reconcile`) and the workspace at start check this; a write refuses to send
  if the account changed since it was checked. Read commands (`list`, `show`,
  `search`, `projects`, `open`) do not re-verify the token's account on each
  run (design section 6.3).
- If the token environment variable (`JBENCH_API_TOKEN` or the configured
  name) is set, it takes precedence over the keychain.
- Prefer scoped tokens with the minimum scopes.

## Local data

The action log (`actions.log`, mode 0600, one per Jira identity) contains
operation records including task summaries. Treat it as sensitive; clear it
with `jbench log clear`. The saved board snapshot and the console history
(both mode 0600) also hold task text; clear them with `jbench cache clear` and
`jbench history clear`, or everything with `jbench logout --purge`. Field
values typed with `--field` or `tab` on the board's capture card are kept in the
console history like summaries; the action log records only the field ids,
never the values. See the
README for locations.

## Untrusted content

Jira text is treated as untrusted. Terminal control characters, bidirectional
overrides and invisible characters are stripped before display, and links are
built only from validated hosts and keys.
