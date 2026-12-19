"""Failures that a business scenario can report to its caller."""


class BusinessError(Exception):
    """A failure with an optional stable application error code."""

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


class AccessDenied(BusinessError):
    """The actor lacks permission for the operation."""


class ResourceNotFound(BusinessError):
    """The requested resource does not exist."""


class Conflict(BusinessError):
    """Existing data prevents the operation from succeeding."""


class InvalidInput(BusinessError):
    """The operation's input violates a business rule."""


class InconsistentState(BusinessError):
    """An expected relationship between stored records is broken."""


class GradingUnavailable(Exception):
    """The grading adapter could not return a usable score."""


class GradingTransient(GradingUnavailable):
    """A later grading attempt may succeed."""


class GradingDeferred(Exception):
    """The grading service is cooling down. Keep the outbox event for later."""
