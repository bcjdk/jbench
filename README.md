# jbench

A terminal-native personal work view backed by Jira Cloud. Jira stays the
system of record; jbench shows the work assigned to (or created by) *you*
across every project, without requiring a default project.

> Status: early. This release is the read-only CLI foundation. See
> [Roadmap](#roadmap) for what is not built yet. Nothing here has been verified
> against a live Jira site; see [docs/verification-register.md](docs/verification-register.md)
> and [docs/support-matrix.md](docs/support-matrix.md).

## Install

Requires Python 3.12 or newer. jbench is not yet published on PyPI; install it
from a checkout of this repository:

```sh
uv tool install .      # puts `jbench` on your PATH
# or, for development
uv sync --group dev && uv run jbench --help
```

## Set up

```sh
jbench init
```

`init` asks for your site (`https://example.atlassian.net`), your Atlassian
account email and an API token. Only `*.atlassian.net` Jira Cloud sites are
accepted; any other host is refused before a credential is sent. jbench
verifies the token (`/myself`) before saving anything.

- **Classic token**: used against your site URL. Simplest.
- **Scoped token** (`--scoped`): used via `api.atlassian.com`; recommended for
  least privilege. Grant read access to issues, projects and users.
- **Token storage**: the OS keychain by default, or the `JBENCH_API_TOKEN`
  environment variable (leading/trailing whitespace is stripped). The token is
  never written to the config file or the action log.
- **Precedence**: when the token variable (`JBENCH_API_TOKEN`, or the name given
  with `--token-env`) is set, it is used instead of the keychain. `init` warns
  if it is set while you store a token in the keychain.

Non-interactive:

```sh
export JBENCH_API_TOKEN=...   # your token
jbench init --site https://example.atlassian.net --email user@example.com \
  --token-env JBENCH_API_TOKEN --scoped --yes --no-input
```

`jbench init --import-jira-cli` takes only the site and login from an existing
jira-cli config; never its token.

## Commands

| Command | Purpose |
|---|---|
| `jbench init` | Guided setup (verifies before saving) |
| `jbench doctor` | Check config, token, connectivity, identity; shows file locations (never secrets) |
| `jbench list [--created] [-p KEY]` | Your assigned work across projects; `--created` for issues you created |
| `jbench search TEXT` | Search issue text across projects |
| `jbench show KEY` | One issue, e.g. `jbench show DEMO-123` |
| `jbench projects [--all]` | Relevant projects, or all accessible ones |
| `jbench open KEY` | Open an issue or project in the browser |
| `jbench log [--limit N]` | Recent action-log lines |
| `jbench log clear [--force]` | Clear the action log |
| `jbench --version` | Version |

`list`, `search`, `show`, `projects`, `log` and `doctor` accept `--json`;
`list`, `search`, `show` and `projects` also accept `--csv`. Every command
accepts `--links` and `--no-input`.

```sh
jbench list -p DEMO
jbench list --created --json
jbench show OPS-42
```

### Links

Issue keys, titles and project keys are rendered as clickable OSC 8 terminal
hyperlinks to the native Jira page when the terminal supports them.
`--links auto|always|never` picks the mode; precedence is the flag, then the
`JBENCH_LINKS` environment variable, then the config file, then `auto` (links
only on a capable terminal; never in pipes). JSON and CSV output never contain
escape sequences. Jira text is sanitized before display.

### Exit codes

Stable and safe to script against.

| Code | Meaning |
|---|---|
| 0 | success |
| 1 | unexpected internal error |
| 2 | usage error |
| 3 | input required / ambiguous (nothing sent) |
| 4 | authentication, identity mismatch or untrusted destination |
| 5 | permission denied |
| 6 | not found |
| 7 | conflict (changed in Jira) |
| 8 | rejected by Jira validation |
| 9 | partial result |
| 10 | outcome unknown: do not blindly retry |
| 11 | network unavailable before send: safe to retry |
| 12 | acknowledged but details unavailable: do not resubmit |
| 130 | interrupted |
| 141 | output pipe closed by the reader (e.g. `\| head`); nothing more is written |

Non-interactive mode (no TTY, or `--no-input`) never prompts; anything that
would prompt exits 3. Results go to stdout, diagnostics to stderr.

## Data locations and clearing

jbench stores nothing in the repository or working directory. Paths come from
[platformdirs](https://pypi.org/project/platformdirs/) and are shown by
`jbench doctor`.

| What | Where | Clear it |
|---|---|---|
| Config (site, email, account; no secrets) | user config dir, `config.toml` | delete the file, or re-run `jbench init` |
| Action log (`actions.log`, mode 0600, per Jira identity) | user data dir | `jbench log clear` (`--force` if operations are unresolved) |
| API token | OS keychain entry `jbench`, or your own `JBENCH_API_TOKEN` | remove the keychain entry with your OS tool |

The action log records Jira writes and identity events, including task
summaries; treat it as sensitive local data. No telemetry is collected and
nothing is sent anywhere except your Jira site.

## Roadmap

Not implemented yet; do not rely on any of these. Design:
[docs/superpowers/specs/2026-12-13-jbench-design.md](docs/superpowers/specs/2026-12-13-jbench-design.md).

- The two-pane TUI workspace (Kanban board plus command console)
- Task and subtask capture, destination resolution, context
- Workflow transitions
- Reconciliation of uncertain writes (`jbench reconcile`)
- The optional `jb` shorthand and shell integration
- Homebrew formula, Data Center support

## More

[Troubleshooting](docs/troubleshooting.md) ·
[Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) ·
[License: MIT](LICENSE)
