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

## A create says "outcome unknown"

jbench sent the create but never learned whether Jira made the issue (timeout,
dropped connection, quit or ctrl+c mid-request). It exits 10 (`?` card on the
board). The issue may or may not exist, so do not run the same `add` again.

1. `jbench log pending` lists unresolved operations; they are also reported
   when the workspace starts and before the next write command.
2. `jbench reconcile OP` looks for the issue (by the marker jbench attached,
   then by recent issues you created in that project) and either confirms it,
   shows candidates for you to choose from, or finds nothing. Jira search can
   lag by a few seconds; run it again if nothing is found.
3. Only when nothing was created does `reconcile` offer "create it again", and
   only after you choose it. In the workspace press `r` on the `?` card.

An acknowledged create whose follow-up read failed (exit 12) already has a key;
`reconcile` just retries the read. Never retry a create blindly.

`jbench add --new-despite-unknown OP ...` (or `sub`) skips the duplicate check
for operation OP and sends a new create (OP itself stays unresolved). Use it only
after `jbench reconcile OP` found no matching issue.

## A status change says "outcome unknown"

jbench sent the status change but never learned whether Jira applied it
(timeout, dropped connection, quit or ctrl+c mid-request). It exits 10; the
card shows `? → Done` (with `r reconcile · x dismiss`) and `jbench log pending`
lists the operation. Do not run the same `status` command again blindly:
jbench never resends a transition automatically.

1. `jbench reconcile OP` (or `r` on the marked card) reads the issue and never
   sends anything. If the issue is now in the target status, the operation is
   `observed` (exit 0) and the card shows `≈ Done`. If the issue is still in
   its original status, the operation stays `unknown` (exit 10) with `still in
   "<status>"`.
2. To change the status again, run `jbench status KEY` (or press `r` and
   choose "Choose from the current transitions"). reconcile only opens a
   picker when you ask for it. If the issue moved somewhere else, reconcile
   marks the operation `observed` with the real status and offers a new
   choice.
3. `x` on a marked card only hides the mark; the operation stays in the log
   and in `log pending` until it is reconciled.

An acknowledged change whose follow-up read failed (exit 12, `→ Done
unconfirmed`) already reached Jira: `reconcile` only retries the read. Never
send it again.

An operation in flight in another jbench process (another terminal or window)
shows as `?` in a newly started workspace until reconciled. jbench does not
reconcile automatically on start: it would race the other process writing its
own outcome. When the other command has finished, run `jbench reconcile OP`
or press `r` on the marked card.

## A status change says "changed in Jira"

Another user moved the issue between jbench reading it and sending the
transition (exit 7; exit 8 when Jira rejected it as invalid). Nothing was
changed by the rejected attempt. jbench re-reads the issue, updates the card,
and re-offers the transitions available now. In a terminal it shows the picker
again from fresh data (at most three rounds); non-interactive (`--no-input` or
no terminal) exits 7 listing the now-available transitions. Run `jbench status
KEY` to choose again.

## jbench says a project needs fields it can't fill

Some projects require fields (teams, user pickers, custom types) that jbench
cannot enter. jbench names the fields, sends nothing, and keeps your text.
Create the issue in Jira with `jbench open KEY` (the project key, for example
`jbench open DEMO`), or ask a project admin whether the field must be required.

The same applies to a transition screen whose required field jbench can't fill
(a user picker, or `assignee`/`reporter`): jbench names the field, sends
nothing (exit 3), and points at `jbench open KEY`.

## A `--field` is refused

All of these exit 2 and nothing is created or logged; run `jbench fields -p
PROJECT` (or `--parent KEY`) to see the ids, kinds and options.

- **A field name matches several fields.** Two fields can share a name. jbench
  lists them with their ids; pass the id (`--field customfield_10010=...`).
- **An option name contains a comma.** A multi-select value is split at commas,
  so a name like `North, South` can't be typed. Use the option's id:
  `--field Region=id:1` (`id:` is always an id, never a name). On the board the
  form does this for you.
- **An option name is not found or matches twice.** The message lists the
  options with their ids; use `id:<id>`.
- **Exit 3, `unsupported_fields`.** The field is of a kind jbench can't fill (for
  example a user picker). Set it in Jira with `jbench open KEY`.

## The config is locked

`pin`, `alias`, remembered choices and the workspace's saved layout take a lock
(`config.toml.lock`, next to the config) while they change `config.toml`, so two
jbench processes can't overwrite each other's change. A second writer waits for
the first, which takes a moment. If a command seems stuck on this, another
jbench process is holding the lock: close it, or quit any workspace that is
hung. The lock is released when the process ends, and the file itself is safe
to leave in place. On Windows the waiting has not been tested under contention.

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
