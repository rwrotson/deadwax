import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextvars import ContextVar

# The adapter's deadline and those nested in it, outermost first.
_adapter_deadlines: ContextVar[tuple[asyncio.Timeout, ...]] = ContextVar(
    "deadwax_adapter_deadlines",
    default=(),
)


def _running() -> list[tuple[asyncio.Timeout, float]]:
    """Return the deadlines that are not paused and their loop times."""
    return [
        (timeout, when)
        for timeout in _adapter_deadlines.get()
        if (when := timeout.when()) is not None
    ]


@contextlib.asynccontextmanager
async def adapter_deadline(seconds: float | None) -> AsyncIterator[None]:
    """Limit the enclosed adapter call to a time budget that the adapter can read and pause."""
    async with asyncio.timeout(seconds) as timeout:
        token = _adapter_deadlines.set((*_adapter_deadlines.get(), timeout))
        try:
            yield
        finally:
            _adapter_deadlines.reset(token)


@contextlib.asynccontextmanager
async def adapter_reserve(seconds: float) -> AsyncIterator[None]:
    """End the enclosed part of an adapter call `seconds` before the adapter times out.

    Raises TimeoutError. The limit pauses together with the adapter's timeout. There is none
    when the adapter has no limit, or when another task has paused it at the start.
    """
    left = adapter_time_left()
    async with adapter_deadline(None if left is None else max(left - seconds, 0.0)):
        yield


def adapter_time_left() -> float | None:
    """Return the seconds left before the current adapter call is cut off, or None without a limit.

    Inside `adapter_reserve` these are the seconds left for the enclosed part.
    """
    running = _running()
    if not running:
        return None
    return max(min(when for _, when in running) - asyncio.get_running_loop().time(), 0.0)


@contextlib.asynccontextmanager
async def pause_adapter_timeout() -> AsyncIterator[None]:
    """Exclude a shared-resource queue wait from the current adapter timeout."""
    paused = _running()
    started = asyncio.get_running_loop().time()
    for timeout, _ in paused:
        timeout.reschedule(None)
    try:
        yield
    finally:
        waited = asyncio.get_running_loop().time() - started
        for timeout, when in paused:
            timeout.reschedule(when + waited)
