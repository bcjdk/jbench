# jbench

**Your Jira work across every project, in one terminal.**

jbench is a personal work bench backed by Jira Cloud: a cross-project Kanban
board of the issues assigned to you, with a command console underneath that
runs the same commands as the `jbench` CLI. Jira stays the system of record;
jbench is just a faster way to see and handle your part of it.

![jbench workspace: a board of assigned issues in project lanes above a command console](docs/screenshots/readme-split.png)

## Why another Jira tool?

Jira is organised by project. Your workload isn't: it is spread across
however many projects people assign you work in, and new tasks turn up while
you are in the middle of something else.

There are good Jira command-line tools already, and jbench doesn't try to
replace them:

- **[jira-cli](https://github.com/ankitpokhrel/jira-cli)** is a feature-rich
  interactive CLI. It works from a configured default project and board,
  which suits working inside one project at a time.
- **[Atlassian CLI (`acli`)](https://developer.atlassian.com/cloud/acli/guides/how-to-get-started/)**
  is Atlassian's official CLI: one command per operation, JQL search, JSON
  output. It suits scripts, automation and admin work.

jbench starts from the person instead of the project:

- **No default project.** It shows everything assigned to you, grouped by
  project, and never asks you to pick a "home" project.
- **Board and console together.** See the whole picture above, type commands
  below. Board actions and typed commands go through the same code and give
  the same result; the CLI works on its own for scripts.
- **Links everywhere.** Issue keys, titles and project names open the real
  Jira page, in the terminal (OSC 8 links) and in the workspace.
- **Capture like a post-it:** jot down a task or subtask from wherever you
  are, in the project or under the issue you are looking at, without losing
  your train of thought.
- **Writes you can trust:** every Jira change is logged in a
  readable local action log, and an uncertain write is checked before it is
  retried, so you never get duplicate issues.

It is a single Python package with no server and no telemetry; it talks only
to your Jira site.

## Status

Version **0.2.0**. Early, and honest about it:

- **Works today:** the read side (workspace with board, console, issue
  preview, filters, layouts, background refresh, cached fast start; CLI
  `list`, `search`, `show`, `projects`, `open`, `doctor`, `log`, `logout`),
  task and subtask capture (`add`, `sub`, `context`, `reconcile`, and `n`/`N`
  on the board), project pins and aliases (`pin`, `unpin`, `alias`), optional
  fields at capture (`--field`, `fields`, and `tab` on the board's capture
  card) and status changes (`status`, `done`, `s` on the board,
  `r`/`x` on marked cards). Capture (including required fields and recovery
  after an interrupted create), status changes, pins and aliases have been
  used by hand against a live Jira Cloud site. Optional fields (`--field`,
  `tab`) and board draft handling (a submitted draft leaves the card; see
  [Capture](#capture)) are so far tested only against a mock Jira.
- **Tested:** over 1,500 automated tests against a mock Jira, on macOS, Linux
  and Windows in CI; used by hand against a live Jira Cloud site. Details in
  the [verification register](docs/verification-register.md) and
  [support matrix](docs/support-matrix.md).
- **Jira Cloud only** (`*.atlassian.net`). Data Center is not supported.
- **Known limitation:** transitions that lead to the issue's current status
  (Jira's team-managed projects allow them, as do some company-managed
  "log work" loops) are never offered or sent, by `status`, `done` or the
  board; `done` on an issue that is already Done and `status KEY <its status>`
  exit 6 and change nothing. To make such a transition, use Jira
  (`jbench open KEY`).

| Issue preview | Same commands in the console |
|---|---|
| ![Issue preview with numbered, clickable references](docs/screenshots/readme-preview.png) | ![Console-only mode with list and show output](docs/screenshots/readme-console.png) |

Screenshots use made-up data (`scripts/demo_workspace.py --readme`).

## Install

Requires Python 3.12 or newer and [uv](https://docs.astral.sh/uv/) (or pipx).
jbench is not on PyPI yet; install it from GitHub:

```sh
uv tool install git+https://github.com/bcjdk/jbench    # puts `jbench` on your PATH
# or: pipx install git+https://github.com/bcjdk/jbench
```

Try the workspace without a Jira account, on made-up data:

```sh
git clone https://github.com/bcjdk/jbench && cd jbench
uv run python scripts/demo_workspace.py --interactive --readme
```

For development: `uv sync --group dev && uv run pytest`.

To type `jb` instead of `jbench`, add an alias to your own shell setup:

```sh
alias jb=jbench          # zsh, bash
alias jb jbench          # fish
Set-Alias jb jbench      # PowerShell
```

You manage any conflict with an existing `jb` yourself; nothing in jbench
reads or writes shell startup files.

## Set up

```sh
jbench init
```

Then run `jbench` to open the workspace, or `jbench list` for a plain list.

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
| `jbench list [--created] [-p PROJECT]` | Your assigned work across projects; `--created` for issues you created |
| `jbench search TEXT` | Search issue text across projects |
| `jbench show KEY` | One issue, e.g. `jbench show DEMO-123` |
| `jbench projects [--all]` | Relevant projects, or all accessible ones |
| `jbench open KEY\|PROJECT` | Open an issue or project in the browser |
| `jbench add [-p PROJECT] [--type T] [--assignee me\|default\|none] [--field NAME=VALUE]... SUMMARY` | Create a task in a project (`-p`, else the working context, else your inbox project, else you pick) |
| `jbench sub [--type T] [--assignee me\|default\|none] [--field NAME=VALUE]... PARENT SUMMARY` | Create a sub-task of PARENT (a child task when PARENT is an epic) |
| `jbench fields [-p PROJECT \| --parent KEY] [--type T]` | List every field `--field` accepts for a destination (required ones marked), with ids and options (read-only) |
| `jbench pin [PROJECT]` / `jbench unpin PROJECT` | Pin a project so the picker lists it first; no argument lists the pins |
| `jbench alias [NAME PROJECT \| --remove NAME]` | Give a project a short name; no argument lists the aliases |
| `jbench status KEY [TARGET]` | Change an issue's status using only Jira's available transitions (picker, or TARGET as a status/transition name) |
| `jbench done KEY` | Move an issue to Done using its available Done transition |
| `jbench context [PROJECT \| --clear]` | Show or set where new issues go |
| `jbench log [--limit N]` | Recent action-log lines |
| `jbench log pending` | Operations whose outcome is unknown |
| `jbench reconcile OP` | Find out what happened to an operation with an unknown outcome |
| `jbench log clear [--force]` | Clear the action log |
| `jbench cache clear` / `jbench history clear` | Delete the saved board snapshot / console history for this account |
| `jbench logout [--purge]` | Remove the stored API token (`--purge`: all local jbench data) |
| `jbench help [COMMAND]` | Help for a command (also `jbench COMMAND --help`) |
| `jbench --version` | Version |

PROJECT is a project key (`DEMO`, any case) or the project's whole name
(`"Billing System Dev"`, quoted when it has spaces). A name must match
exactly, ignoring case and surrounding spaces (an alias, below, is tried before
the name); a partial name is refused with
up to five similar projects listed, and nothing is created. A key always wins:
if another project happens to be named like that key, jbench uses the key's
project and prints a note naming the other one. If two projects share a name
(also when they differ only in case, `ß`/`ss` or accent encoding), jbench
refuses and lists them so you can pass the key. Output, the action log and the
working context always use the key.

`list`, `search`, `show`, `projects`, `log`, `log pending`, `add`, `sub`,
`context`, `reconcile`, `status`, `done`, `fields`, `pin`, `unpin`, `alias` and
`doctor` accept `--json`;
`list`, `search`, `show` and `projects` also accept `--csv`. Every command
accepts `--links` and `--no-input`.

```sh
jbench list -p DEMO
jbench list --created --json
jbench show OPS-42
```

### Capture

`add` and `sub` create the issue, print its key and link, and log the write.
Where a new issue goes is always explicit: `-p PROJECT`, then the working context,
then your inbox project if you set one (`[capture] inbox`, below), then (in a
terminal) a picker; with none of these and no terminal it exits 3 and sends
nothing. If the chosen destination can't be used (unknown project, no create
permission), jbench stops with an error naming it and never falls through to the
next one.
Browsing another project never changes the destination. By default the issue is
assigned to you (`--assignee me`); `default` leaves the project's default
assignee, `none` leaves it unassigned. If the project requires fields jbench
can ask for, it asks once and keeps your summary; for fields it cannot fill it
says so and points at `jbench open KEY`.

On the board, pressing `enter` in the capture card takes the draft off the card:
the card is empty afterwards and `n` opens an empty editor. If the create is
definitely not created (a rejection, validation error, cancel before anything
was sent, failed identity check or declined duplicate guard), what you entered
comes back to the card only if it is empty — no text, fields, issue type, open
editor or field form, and no fields request in flight; otherwise the card keeps
its newer draft and the failed submission is printed in the console scrollback
as a note. If the outcome is unknown, the card shows `?` and what you entered
is kept for this session: `enter` on the `?` card previews it ("What you entered
(this session)"); after a restart or before the outcome arrives the preview
shows only the action log's summary and field ids, never values. `x` on a `?`
card prints what you entered to the console scrollback before hiding the card.
`r` (or `reconcile OP`) keeps it when the operation is unresolved or an error
happened; a positive result drops it, with a note when what you entered was
not carried over (a replacement was created, is unknown or was rejected) or
the operation had already failed. Console notes appear only in scrollback,
also with command echo off; control and bidi characters are shown escaped;
nothing is written to history, the action log, the cache or any file.

### Pins, aliases and the picker

`jbench pin OPS` keeps a project at the top of the picker; `jbench unpin OPS`
removes it. Both confirm the change (`Pinned OPS`, `Unpinned OPS`) and list
your pins (`pinned: OPS`) and aliases (`front → WEB`). `jbench alias front WEB` lets `-p front` (and `list -p front`,
`context front`, `open front`) mean WEB. A project argument is looked up as a key first, then as
an alias, then as an exact name. An alias can't be the key of an existing
project, even one you can't see (exit 2). The picker lists pinned projects,
then recently used ones, then other relevant ones. `pin` and `alias`
check the project with Jira (an unknown or inaccessible one exits 6; for `alias`
that is the target project). `unpin` of a project that isn't pinned, including an
unknown or inaccessible one, succeeds and says it is not pinned. All three refuse
with exit 4 when the token belongs to another account, except removing a stored
pin or alias and listing them, which work offline. Both are kept in `config.toml`
(`[projects]`, below).

### Optional fields

`jbench fields -p DEMO` lists every field a new task can take, including
supported required ones (marked `· required`), under a first line naming the
destination (`--parent KEY` for a sub-task, `--type T` for another type);
`--json` gives
`{project, type, parent, fields: [{id, name, kind, required, options}]}`. The
board's `tab` picker offers only the optional ones. Set
them with `--field NAME=VALUE`, repeatable, on `add` and `sub`:

```sh
jbench add -p DEMO --field Priority=High --field Labels=ops,urgent "Patch hosts"
jbench add -p DEMO --field "Region=id:2" --field Description=$'First\n\nSecond' "Review plan"
```

NAME is a field name (any case) or its id. A select field takes an option
name, or `id:<id>`, which is always an id; use `id:` when option names repeat
or contain a comma (a multi-select value is comma-separated). Labels are
comma-separated words, a text area keeps blank-line-separated paragraphs, dates
are `YYYY-MM-DD`. Fields jbench sets itself (summary, project, type, parent,
assignee) are refused, as are unknown, duplicate and ambiguous fields and bad
values: exit 2, nothing sent or logged. A field of a kind jbench can't fill
(a user picker) exits 3. On the board, `tab` in the capture card lists the same
fields, opens a small form, and shows what you added on the card; the card
sends exactly what the equivalent `add --field` would. A line typed in the
console, `--field` values included, is kept in the console history (see below);
a board capture is only echoed in the console and is not saved to history. The
action log records only the field ids.

The working context is per shell. `jbench context DEMO` prints a line to
evaluate (POSIX shells), `--clear` unsets it:

```sh
eval "$(jbench context DEMO)"     # new issues go to DEMO
eval "$(jbench context "Billing System Dev")"   # by name: prints export JBENCH_CONTEXT=<its key>
jbench add "Review proposed change"
jbench sub DEMO-123 "Verify return path"
eval "$(jbench context --clear)"
```

If Jira does not answer a create, jbench does not guess: the operation is
logged as unknown (exit 10), the board shows a `?` card, and
`jbench log pending` lists it. `jbench reconcile OP` looks for the issue it
created (by a marker jbench attaches, never by summary alone) and asks you
when it cannot tell. See [troubleshooting](docs/troubleshooting.md#a-create-says-outcome-unknown).

### Status changes

`status KEY [TARGET]` changes an issue's status using only the transitions
Jira says are available for it right now; `done KEY` restricts that to
transitions leading to a Done status. On the board, press `s` on a card (or
`m` → `Change status…`). `TARGET` is the destination status name (exact,
ignoring case and outer spaces), else a transition name; unquoted words join
with one space (`status DEMO-1 In Progress`). One match runs directly, several
come back as a picker (or exit 3 with `--no-input`), and no match exits 6
listing what is available. `done` runs without asking only when exactly one
known-category transition leads to Done; an unrecognised status category
always means a choice.

A transition's required fields (for example Resolution) are asked once, with
Jira's allowed values. If the transition screen requires a field jbench can't
fill (a user picker, or `assignee`/`reporter`), it names the field, sends
nothing (exit 3) and points at `jbench open KEY`.

If another user moved the issue in the meantime, jbench reports `changed in
Jira`, updates the card, and re-offers the transitions available now (in a
terminal; non-interactive exits 7 listing them). A status change whose outcome
is unknown (exit 10) shows as `? → Done` on the card and is never resent
automatically: `jbench reconcile OP` (or `r` on the card) reads the issue and
marks it observed (`≈ Done`), or leaves it unknown if it has not moved. An
acknowledged change whose follow-up read failed (exit 12) shows as `→ Done
unconfirmed`; `reconcile` only retries the read. An in-flight change shows as
`◌ → Done`. `x` dismisses a mark without forgetting the operation. With
`--json`, `status`/`done` return `{op, state, key, url, project, from, to,
status}`. See [troubleshooting](docs/troubleshooting.md#a-status-change-says-outcome-unknown).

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

## Workspace

Run `jbench` with no arguments in a terminal to open the workspace: a
cross-project Kanban board (project swimlanes as rows, workflow stage columns)
above a jbench command console. Every command in the table above also runs in
the console without the `jbench` prefix and gives the same result. Columns follow
Jira's status categories (To Do, In Progress, Done), so every project lines up;
a card whose real status is something else (say `Review/QA` in IN PROGRESS)
shows that status in its top right corner. Workspace-only
commands: `refresh`, `mode board|split|console`, `quit`. `init` runs only
outside the workspace. The console is not a shell. The workspace opens with
the board focused (in the console-only layout, the console).

| Key | Action |
|---|---|
| `F2` / `F3` / `F4` | console only / board only / split |
| `ctrl+t` | switch focus between board and console (`escape` also leaves the console) |
| `F7` / `F8` | shrink / grow the console |
| `F1` | help for the focused pane, from any pane |
| board: arrows or `h j k l` | move the selection |
| board: `enter` / `o` | preview the issue (on a `?` card: what you entered) / open it in Jira |
| board: `m` | card menu (same as right-click) |
| board: `z` / `v` / `R` | collapse lane / toggle compact cards / refresh now |
| board: `n` / `N` | new task in the selected lane's project (also click `[+]` in the lane header) / new sub-task of the selected card (a child task under an epic) |
| capture card: `enter` / `tab` / `esc` / `ctrl+u` | create / add optional fields / keep the draft and close / clear it |
| board: `s` | change the selected card's status (also `m` → `Change status…`) |
| board: `r` / `x` | on a `?` or acknowledged card, or one with a status mark: reconcile it / dismiss it from the board (the operation stays in the log) |
| board: `:` / `/` / `?` | focus console / filter / help |
| console: `Tab`, up/down, `ctrl+r` | complete (on an empty console, list commands), history, history search |

Status marks are an overlay on the card, never a replacement for Jira's status:
`◌ → Done` (change being sent), `? → Done` (unknown; `r` reconciles, `x`
dismisses the mark), `→ Done unconfirmed` (acknowledged, details unavailable)
and `≈ Done` (observed; clears on the next complete refresh or `x`). A
confirmed change simply updates the card. When a console command ends with an
uncertain outcome (exit 10 or 12), the console does not put the line back in
the input, so it isn't re-run by accident.

Board shortcuts are single keys that work only while the board has focus:
typing in the console never triggers them. Bindings avoid tmux's `ctrl+b` and
the macOS Mission Control `ctrl+arrow` shortcuts. Right-click a card (or press `m`)
for a menu. Drag over console output and press `ctrl+c` to copy; `?` in the
console is the same as `help`.

Links: issue keys, titles and project keys on the board and in the preview are
clickable and open the native Jira page; the preview also numbers every
reference so the keyboard can open it (`1`-`9`, or `tab` then `enter`).
`--links never` controls only OSC 8 links in standalone CLI output; in-app
click targets are unaffected. When no
usable GUI browser exists (SSH session, headless Linux, text browsers) jbench
prints the URL instead of launching anything.

The header shows how fresh the board is, in words as well as colour:
`loading`, `synced Ns ago`, `stale · synced ...` (cached or overdue), `partial · ...`
(some pages failed; cards are kept), `refresh failed: ... · retrying in Ns` and
`auth failed`. Refresh runs in the background (default every 60 s, `refresh_seconds`,
15-3600) and on `refresh` / `R`. Changes made by another process or in Jira
appear at the next refresh.

Settings live in `config.toml` (non-secret):

| Setting | Meaning |
|---|---|
| `[ui] mode`, `console_height`, `compact` | layout restored at the next start (updated when you quit) |
| `[cache] enabled` | keep a per-account board snapshot for a fast, stale-marked start; `jbench cache clear` deletes it |
| `[history] enabled`, `max_entries` | history of commands typed in the console, per account (task text may be sensitive); board actions are not saved; `jbench history clear` deletes it |
| `echo_commands` | show the console command equivalent of board actions |
| `[capture] inbox` | project key that new tasks go to when neither `-p` nor the working context names one, for example `inbox = "OPS"`; checked on every use |
| `[projects] pins` | project keys the picker lists first, for example `pins = ["OPS"]`; managed with `pin`/`unpin` |
| `[projects.aliases]` | short names for projects, for example `front = "WEB"`; managed with `alias` |
| `[theme]` | colour overrides by role: `selected`, `context`, `link`, `pending`, `failed`, `uncertain`, `stale`, `muted`, `lane-header`, `status`, for example `failed = "#ff5555"`; invalid entries are ignored with a warning in the console |

Defaults use your terminal's own palette. `NO_COLOR` is honoured; markers
(`»` selection, `⚠`, `stale`, `partial`) carry the meaning without colour.

## Data locations and clearing

jbench stores nothing in the repository or working directory. Paths come from
[platformdirs](https://pypi.org/project/platformdirs/) and are shown by
`jbench doctor`.

| What | Where | Clear it |
|---|---|---|
| Config (site, email, account; no secrets) | user config dir, `config.toml` | delete the file, or re-run `jbench init` |
| Action log (`actions.log`, mode 0600, per Jira identity) | user data dir | `jbench log clear` (`--force` if operations are unresolved) |
| Board snapshot (`board.json`, per Jira identity) and console history (`history`, 0600) | user cache dir / user data dir | `jbench cache clear`, `jbench history clear` |
| API token | OS keychain entry `jbench`, or your own `JBENCH_API_TOKEN` | `jbench logout` (your own variable: unset it) |
| Everything above | | `jbench logout --purge` (asks first; `--yes` in scripts; refuses while operations are unresolved unless `--force`) |

The action log records Jira writes and identity events, including task
summaries (and, for fields set with `--field` or `tab`, only their ids, never
the values); treat it as sensitive local data. Commands you type in the
workspace console, including any `--field` values, are kept in the console
history (0600, per account; `[history] enabled`; `jbench history clear`). Board
actions, such as a capture card's summary and the fields added with `tab`, are
shown in the console as an echo but are not saved to history. No telemetry is
collected and nothing is sent anywhere except your Jira site.

## Roadmap

Not implemented yet; do not rely on any of these. Design:
[docs/superpowers/specs/2026-12-13-jbench-design.md](docs/superpowers/specs/2026-12-13-jbench-design.md).

Next:

- Packaging: PyPI (`uv tool install jbench`) and a Homebrew formula.
- Live checks still open: optional fields (`--field`, `tab`) and board draft
  handling (see the [verification register](docs/verification-register.md)).
- Small improvements from the 0.2.0 acceptance test: `enter` to submit the
  workspace field dialog; a clearer message when an issue changed in Jira
  while the status picker was open; `unpin` with no argument to clear all pins
  (with a confirmation).

Later, possibly:

- Same-lane drag and drop that opens the status picker; an explicit, validated
  way to move an issue to another project (never a silent drag).
- Several Jira sites or accounts (profiles).
- Jira Data Center.

## More

[Troubleshooting](docs/troubleshooting.md) ·
[Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) ·
[License: MIT](LICENSE)
