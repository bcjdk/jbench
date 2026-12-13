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
  rejected (exit code 4).
- Prefer scoped tokens with the minimum scopes.

## Local data

The action log (`actions.log`, mode 0600, one per Jira identity) contains
operation records including task summaries. Treat it as sensitive; clear it
with `jbench log clear`. See the README for locations.

## Untrusted content

Jira text is treated as untrusted. Terminal control characters, bidirectional
overrides and invisible characters are stripped before display, and links are
built only from validated hosts and keys.
