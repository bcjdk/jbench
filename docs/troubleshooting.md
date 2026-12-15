# Troubleshooting

Start with `jbench doctor`: it reports config, token source, connectivity,
identity and file locations, never secrets.

## OS keychain unavailable

Error: `OS keychain unavailable; set JBENCH_API_TOKEN instead` (exit 4).
Common on headless Linux or minimal containers. Provide the token through the
environment instead:

```sh
export JBENCH_API_TOKEN=...   # your token
jbench init --site https://example.atlassian.net --email user@example.com \
  --token-env JBENCH_API_TOKEN --yes --no-input
```

Keep the variable set whenever you run jbench. Stray whitespace or newlines in
the value are stripped.

## Which token is used

If the token environment variable (`JBENCH_API_TOKEN`, or the name given with
`--token-env`) is set, it takes precedence over the keychain. A stale value in
your shell can therefore cause 401 or identity-mismatch errors even though the
keychain holds a good token: unset the variable, or update it. `jbench doctor`
shows which source is in use (`env:<NAME>` or `keychain`).

## Untrusted host refused

jbench only accepts `https://<name>.atlassian.net`. Custom domains, `http://`,
ports, user info and other hosts are refused before any credential is sent.
A host that is not `*.atlassian.net` exits 4 (`untrusted_host`); an `http://`
URL exits 2 (`insecure_url`). Custom-domain Jira Cloud sites and Data Center are not supported.

## 401 / authentication failed

The email or token is wrong, expired or revoked. Create a new API token in your
Atlassian account, then run `jbench init`. For scoped tokens ensure scopes
cover reading issues, projects and users. A failed authentication is recorded
in the action log (`jbench log`).

## Identity mismatch

The token belongs to a different Atlassian account than the one jbench was set
up for. Either use the matching token, or run `jbench init` to reconfigure for
the new account (jbench keeps data separate per identity and offers to remove
the old token).

## Links are not clickable

Not every terminal supports OSC 8 hyperlinks. Force them with
`--links always` or `JBENCH_LINKS=always`, or disable with `never`. In pipes
and with `--json`/`--csv` links are off by default. See the
[support matrix](support-matrix.md) for what has been verified.

## `open` prints a URL instead of opening the browser

`jbench open` (and clicking a reference in the workspace) prints
`Open in your browser: <url>` instead of launching a browser in an SSH session
(`SSH_CONNECTION`/`SSH_TTY`), on Linux without `DISPLAY`/`WAYLAND_DISPLAY`, or
when the browser would be a terminal browser (`lynx`, `w3m`, `links`, `elinks`,
`www-browser`, or any command set in `BROWSER`), so the terminal is never taken
over. Copy the URL into a browser.

## Right-click shows the terminal's menu, not jbench's

Some terminals keep the right mouse button (or a two-finger trackpad click) for
their own menu. Select the card and press `m` for the same card menu.

## Copying text out of the workspace

jbench uses the mouse, so a plain drag doesn't reach your terminal's own
selection. Drag over console output and press `ctrl+c`: jbench sends the text
to the clipboard with OSC 52. If nothing pastes, the terminal blocks that
(iTerm2: Settings > General > Selection > "Applications in terminal may access
clipboard"). Alternatively hold Option (iTerm2) or Shift (most other terminals)
while dragging to use the terminal's own selection, and copy as usual.

## Signing out and removing local data

`jbench logout` removes the stored API token for the configured account and
keeps settings, history, the saved board and the action log. `jbench logout
--purge` removes the token and every jbench folder (config, data, cache).
Quit any open workspace first, or it writes its board and history again. It
asks first (`--yes` skips the question) and refuses while the action log has
unresolved operations unless `--force`. Without a keychain (headless Linux,
containers, CI) both still work and say no keychain token was removed. A token you provide in
`JBENCH_API_TOKEN` is yours to unset; logout warns if it is still set.

## Output looks truncated

Exit code 9 means a partial result (for example a failed page mid-search).
Re-run; exit codes are listed in the README.
