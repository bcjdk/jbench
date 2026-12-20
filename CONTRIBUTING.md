# Contributing

## Setup

```sh
uv sync --group dev
uv run pytest
uv run ruff check
```

CI runs both on Linux, macOS and Windows with Python 3.12 and 3.13, plus
`openspec validate --all`. Locally: `openspec validate jbench-mvp`. Run the
tests for documentation-only changes too: `tests/test_hygiene.py` scans every
committed file, docs included.

AI coding agents: start with [AGENTS.md](AGENTS.md) (current state, working
rules) and [CLAUDE.md](CLAUDE.md) (product requirements).

## Rules

- **No live Jira.** Tests use `respx` fixtures and the fake adapter. Do not run
  write operations against a real site during development without explicit
  approval for that target and operation.
- **Synthetic data only**, in code, fixtures, docs and issues: hosts
  `example.atlassian.net` / `example-b.atlassian.net`, projects `DEMO`, `OPS`,
  `WEB`, emails `user@example.com`. `tests/test_hygiene.py` enforces this.
- **Never commit credentials**, tokens or personal paths.
- Mocked tests prove how jbench handles a representation, not that Jira
  produces it. Record external facts in
  [docs/verification-register.md](docs/verification-register.md) and only claim
  what is `verified-live`.
- Behaviour changes go through the OpenSpec change in `openspec/` and the design
  in `docs/superpowers/specs/`. Keep the specification and code consistent.
- Keep changes focused; small coherent commits.

## Reporting bugs

Include `jbench --version`, OS and terminal, and `jbench doctor` output
(it never prints secrets). Redact site names and task text you consider
private. For security issues see [SECURITY.md](SECURITY.md).
