from datetime import datetime


class DeadwaxError(Exception):
    """Base class for errors raised by the library."""


class InvalidQueryError(DeadwaxError, ValueError):
    """The query cannot be parsed or is inconsistent."""


class InvalidHintError(InvalidQueryError):
    """A hint has a wrong value, or does not fit the kind of the query.

    `hint` names it as the query's field does, and `reason` completes a sentence about it.
    """

    def __init__(self, hint: str, reason: str) -> None:
        super().__init__(f"{hint} {reason}")
        self.hint = hint
        self.reason = reason


class ConfigurationError(DeadwaxError):
    """A setting, credential or optional dependency required for an operation is missing."""


_CLIENT_ERRORS = range(400, 500)


class SourceError(DeadwaxError):
    """A source could not answer a request.

    `status` is the HTTP status of the refusal, when the source answered with one.
    """

    def __init__(self, message: str, *, url: str | None = None, status: int | None = None) -> None:
        super().__init__(message)
        self.url = url
        self.status = status

    @property
    def refused(self) -> bool:
        """Whether the source answered with an HTTP client error (4xx)."""
        return self.status is not None and _CLIENT_ERRORS.start <= self.status < _CLIENT_ERRORS.stop


class BlockedError(SourceError):
    """A source answered with an anti-bot challenge or refused access."""


class RateLimitedError(SourceError):
    """A source asked to wait longer than the client is allowed to."""

    def __init__(
        self,
        message: str,
        *,
        url: str | None = None,
        status: int | None = None,
        retry_at: datetime | None = None,
    ) -> None:
        super().__init__(message, url=url, status=status)
        self.retry_at = retry_at


class NotFoundError(SourceError):
    """A source has no page for the requested record."""
