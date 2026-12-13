# 0001: Command engine (Click for parsing, shared executor, Textual console)

Status: accepted (slice 0 proof of concept)
Date: 2026-12-13

## Context

Design section 4.1 requires one command model for the standalone CLI and the TUI console: Click parses argv or a `shlex`-split console line into a typed request, with no I/O and no prompting in Click callbacks. One async `Executor.run(request, ui)` executes it. A `Ui` port handles prompts (`TtyUi`, `TuiUi`). Rendering is separate. In the TUI, execution runs as an async Textual worker on the app loop. The design made this approach conditional on a proof of concept (PoC) using mocked data. The fallback was argparse with the same request/executor split.

Versions used: Click 8.5.1, Textual 8.2.8 (from `uv.lock`).

Test run for this record: `uv run pytest -q` gave **53 passed** (23.46 s).

## PoC cases and results

### Task 3: Click confined to parsing (`tests/cli/`, commit 23f6a2a)

| Case | Result |
|---|---|
| test_parse_show, test_parse_options_after_subcommand: argv/line to `Parsed` | PASS |
| test_parse_help_no_output: help via custom eager `--help`, bare invocation and `help [CMD]`; capsys stdout/stderr empty | PASS |
| test_parse_version: `--version` becomes a `VersionRequest`, no output | PASS |
| test_parse_usage_error: Click errors become `JbenchError(USAGE)`, no output | PASS |
| test_split_line_unbalanced_quote: usage error | PASS |
| test_wants_json | PASS |
| test_main.py (9 tests): human and JSON output, exit codes 0/1/2/130, help to stdout, usage error as JSON | PASS |
| test_help_does_not_import_textual: standalone CLI does not load Textual | PASS |

Mechanism: `cli.main(standalone_mode=False)`, so Click raises instead of echoing. Built-in help is disabled (`help_option_names=[]`). Custom eager help and version options raise an internal early-exit carrying the result.

### Task 4: Textual console (`tests/tui/test_poc.py`, commits fe51377, 96d817e, be70f75)

All run with `app.run_test(size=(100, 24))`, event-driven waits, 10 s cap.

| Test | Result |
|---|---|
| test_console_help | PASS |
| test_console_usage_error_keeps_running | PASS |
| test_console_unbalanced_quote_is_usage_error | PASS |
| test_console_async_command | PASS |
| test_overlay_prompt (required-field prompt via modal) | PASS |
| test_overlay_escape_cancels | PASS |
| test_cancel_while_prompt_open | PASS |
| test_cancel_before_worker_starts_then_next_command_runs | PASS |
| test_typed_text_survives_cancel | PASS |
| test_cancel_running_command | PASS |
| test_usage_error_keeps_input | PASS |
| test_command_error_restores_input | PASS |
| test_success_clears_input | PASS |
| test_second_command_rejected_while_busy | PASS |
| test_navigation_during_command | PASS |
| test_navigation_during_blocking_adapter (handler uses `asyncio.to_thread`) | PASS |
| test_console_renders_markup_literally | PASS |

The five design PoC items (help, invalid arguments, async command, prompt overlay, cancellation, navigation during a running command) are each covered by passing tests.

## Verdict

**Click confined to parsing: confirmed.** Evidence: no stdout/stderr writes from parsing (capsys tests), identical `parse_line` used by `main` and by the Textual console, and 53/53 tests pass. The argparse fallback is not needed. Scope of the claim: Click is confined with `standalone_mode=False` and the custom help/version options. It was not exercised with shell completion, which is outside this PoC.

## Decisions taken during the PoC (controller rulings)

1. A second submission while a command runs is rejected with `busy: a command is running (ctrl+c to cancel)`, and the input text is kept.
2. On any error or cancellation the console restores the submitted text into the input, only if the input is empty (text typed meanwhile wins). The input is cleared only on success.
3. `push_screen_wait` shields its future, so cancelling the worker does not close the modal. `TuiUi.choose` catches `CancelledError`, dismisses its own modal if it is the top screen, and re-raises.
4. `busy` means a worker exists, is not finished and is not cancelled (a worker cancelled before its first step never reaches finished in Textual 8.2.8).
5. The worker is started with `functools.partial(self._run, line)`, not a coroutine object, to avoid an un-awaited coroutine on early cancel.

## Interface changes versus the plan

Additions only: `Console(executor)` (explicit constructor argument), `JbenchApp.executor`, `JbenchApp.action_cancel_command`, `Console.cancel()`, `Console.busy`, `Console.log_line()`.

**Plan-named interfaces changed: no.** Verified against the code: `JbenchApp(ctx)`, `Console(Widget)` with `ConsoleInput` (`console-input`) and `RichLog` (`console-output`), `TuiUi(Ui)` with `interactive=True`, `parse_line`/`split_line`/`Parsed`, and `Executor.run(request, ui)` exist as planned. Existing modules were not modified by Task 4.

## Carried forward to slice 2

1. Handlers and the board load must route synchronous work through `asyncio.to_thread`. The REST adapter is async httpx, but the product `show` handler and the placeholder board load block the loop with a blocking adapter (keyring, file I/O, any sync code).
2. The prompt overlay needs its own `ctrl+c` binding (modal binding chain stops at the modal). Done in the PoC; keep it in the real keymap.
3. Add an app/screen-level cancel binding for when the board has focus. The console `ctrl+c` binding also removes copy from the input; restore copy-when-idle.
4. If the prompt is not the top screen on cancel, `TuiUi` leaves it open.
5. `Console.cancel()` logs `cancelled` before the worker unwinds.
6. Tick-wide race: the old `_run`'s failure path reads the new `self._line`. Capture the line locally.
7. Focus return after modal close is untested.
8. The first `AppContext.adapter()` call has no lock.
9. The `running()` test helper uses only `is_finished`, so it cannot see an early-cancelled worker.
10. Slice 3: cancelling a write already sent must move it to `unknown` and reconcile (PoC cancelled reads and prompts only).
