from jbench.errors import Cancelled, ExitCode, JbenchError, NeedsInput


def test_exit_codes_match_contract():
    expected = {"OK": 0, "INTERNAL": 1, "USAGE": 2, "NEEDS_INPUT": 3, "AUTH": 4, "PERMISSION": 5,
                "NOT_FOUND": 6, "CONFLICT": 7, "REJECTED": 8, "PARTIAL": 9, "UNKNOWN_OUTCOME": 10,
                "NETWORK": 11, "ACKED_DETAILS_UNAVAILABLE": 12, "INTERRUPTED": 130,
                "BROKEN_PIPE": 141}
    assert {c.name: int(c) for c in ExitCode} == expected


def test_needs_input_and_cancelled_codes():
    e = NeedsInput("x")
    assert (e.code, e.category, e.message) == (ExitCode.NEEDS_INPUT, "needs_input", "x")
    c = Cancelled()
    assert (c.code, c.category, c.message) == (ExitCode.INTERRUPTED, "cancelled", "cancelled")
    assert isinstance(c, JbenchError)
    assert JbenchError(ExitCode.AUTH, "auth", "m", hint="h").extra == {"hint": "h"}


def test_unknown_outcome_names_reconcile():
    from jbench.errors import unknown_outcome
    e = unknown_outcome("01JF7Q8M00ABC")
    assert (e.code, e.category) == (ExitCode.UNKNOWN_OUTCOME, "unknown_outcome")
    assert e.message == ("the outcome of operation 01JF7Q8M00ABC is unknown — run "
                         "`jbench reconcile 01JF7Q8M00ABC` before retrying")
