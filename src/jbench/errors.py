from enum import IntEnum


class ExitCode(IntEnum):
    OK = 0
    INTERNAL = 1
    USAGE = 2
    NEEDS_INPUT = 3
    AUTH = 4
    PERMISSION = 5
    NOT_FOUND = 6
    CONFLICT = 7
    REJECTED = 8
    PARTIAL = 9
    UNKNOWN_OUTCOME = 10
    NETWORK = 11
    ACKED_DETAILS_UNAVAILABLE = 12
    INTERRUPTED = 130
    BROKEN_PIPE = 141  # 128 + SIGPIPE: the reader closed stdout (e.g. `| head`)


class JbenchError(Exception):
    def __init__(self, code: ExitCode, category: str, message: str, **extra):
        super().__init__(message)
        self.code = code
        self.category = category
        self.message = message
        self.extra = extra


class NeedsInput(JbenchError):
    def __init__(self, message: str):
        super().__init__(ExitCode.NEEDS_INPUT, "needs_input", message)


class Cancelled(JbenchError):
    def __init__(self, message: str = "cancelled"):
        super().__init__(ExitCode.INTERRUPTED, "cancelled", message)


def unknown_outcome(op: str) -> JbenchError:
    return JbenchError(ExitCode.UNKNOWN_OUTCOME, "unknown_outcome",
                       f"the outcome of operation {op} is unknown — run "
                       f"`jbench reconcile {op}` before retrying")
