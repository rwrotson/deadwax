import httpx

from deadwax.core import adapter_time_left
from deadwax.sources._http.messages import TransportError

_RPC_OVERHEAD = 65_536
_MIN_BUDGET = 0.1


def remote_budget(configured: float, service: str) -> tuple[float, int]:
    """Return the client deadline and the shorter service budget in milliseconds."""
    left = adapter_time_left()
    timeout = configured if left is None else min(configured, left - _MIN_BUDGET)
    if timeout < _MIN_BUDGET:
        raise TransportError(f"insufficient time for {service}")
    return timeout, int((timeout - min(2.0, timeout / 5)) * 1000)


async def read_envelope(
    reply: httpx.Response, max_bytes: int, service: str, *, expansion: int = 6
) -> bytearray:
    """Read a bounded JSON envelope before parsing it."""
    envelope = bytearray()
    async for chunk in reply.aiter_bytes(chunk_size=65_536):
        # JSON escapes can encode one HTML byte as six bytes.
        if len(envelope) + len(chunk) > expansion * max_bytes + _RPC_OVERHEAD:
            raise TransportError(f"{service} response envelope is too large")
        envelope.extend(chunk)
    return envelope
