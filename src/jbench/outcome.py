"""Per-execution outcome reports: what a capture or a reconcile actually did, recorded as it
happens, so a caller can settle its own state from facts rather than from an exception's text.

A report lives in a ContextVar. Nothing sets one in normal CLI use, and the services then behave
exactly as before. Reports never reach `JbenchError.extra`, JSON output or the action log."""
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Literal

Attempt = Literal["sent", "rejected", "unknown", "created"]
CreateKind = Literal["not_created", "created", "uncertain"]
ReconcileKind = Literal["found", "unresolved", "again_not_sent", "again_created",
                        "again_uncertain", "again_rejected", "already_created", "already_failed"]


@dataclass
class CreateReport:
    attempts: dict[str, Attempt] = field(default_factory=dict)  # op -> state, in send order
    key: str | None = None
    failure: Literal["rejected", "cancelled", "other"] | None = None

    def sent(self, op: str) -> None:
        self.attempts[op] = "sent"

    def rejected(self, op: str) -> None:
        self.attempts[op] = "rejected"

    def unknown(self, op: str) -> None:
        self.attempts[op] = "unknown"

    def created(self, op: str, key: str) -> None:
        self.attempts[op] = "created"
        self.key = key

    @property
    def kind(self) -> CreateKind:
        states = self.attempts.values()
        if "created" in states:
            return "created"
        if "unknown" in states or "sent" in states:
            return "uncertain"
        return "not_created"

    @property
    def op(self) -> str | None:
        """The created op, else the last uncertain one."""
        for want in (("created",), ("unknown", "sent")):
            for op, state in reversed(self.attempts.items()):
                if state in want:
                    return op
        return None


@dataclass
class ReconcileReport:
    op: str
    kind: ReconcileKind | None = None  # None: no positive result (any error)
    new_op: str | None = None
    new_key: str | None = None


@dataclass
class ExecReport:
    create: CreateReport | None = None
    reconcile: ReconcileReport | None = None


REPORT: ContextVar[ExecReport | None] = ContextVar("jbench_exec_report", default=None)


def current() -> ExecReport | None:
    return REPORT.get()
