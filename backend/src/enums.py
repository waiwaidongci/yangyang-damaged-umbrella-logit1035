from enum import StrEnum


class Role(StrEnum):
    ANALYST = "analyst"
    REVIEWER = "reviewer"
    READER = "reader"


class RunState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class Verdict(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"


class AuditState(StrEnum):
    OPEN = "open"
    CLOSED = "closed"


class Draw(StrEnum):
    FIRST = "first"
    SUPPLEMENTARY = "supplementary"


class UnitStatus(StrEnum):
    PENDING = "pending"
    MEASURED = "measured"
    UNRETRIEVABLE = "unretrievable"


class ReceiptOutcome(StrEnum):
    MEASURED = "measured"
    UNRETRIEVABLE = "unretrievable"
