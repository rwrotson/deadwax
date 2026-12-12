import asyncio

import httpx
from pydantic import AnyHttpUrl, BaseModel, ValidationError

from deadwax.core import adapter_time_left
from deadwax.sources._http.messages import Request, Response, TransportError
from deadwax.sources.config import HttpSettings

_RPC_OVERHEAD = 65_536
_MIN_BUDGET = 0.1
_REFUSALS = {
    "Cloudflare has blocked this request.": "Cloudflare block page",
    "Captcha detected but no automatic solver is configured.": "CAPTCHA",
}


class _Page(BaseModel):
    url: AnyHttpUrl
    response: str


class _Result(BaseModel):
    status: str
    message: str = ""
    solution: _Page | None = None


class FlareSolverrFetcher:
    """Fetch HTML through a separately operated FlareSolverr service."""

    name = "flaresolverr"

    def __init__(self, settings: HttpSettings, transport: httpx.AsyncBaseTransport | None) -> None:
        self._url = str(settings.flaresolverr_url)
        self._timeout = settings.timeout
        self._max_bytes = settings.max_response_bytes
        # The wall-clock deadline in fetch also covers waiting for the browser to start.
        self._client = httpx.AsyncClient(
            timeout=self._timeout, trust_env=False, transport=transport
        )

    async def fetch(self, request: Request) -> Response:
        """Return the rendered HTML within the request and adapter time limits."""
        left = adapter_time_left()
        timeout = self._timeout if left is None else min(self._timeout, left - _MIN_BUDGET)
        if timeout < _MIN_BUDGET:
            raise TransportError("insufficient time for FlareSolverr")
        # Leave time for the service to close Chromium and return the envelope.
        max_timeout_ms = int((timeout - min(2.0, timeout / 5)) * 1000)
        payload: dict[str, str | int] = {
            "cmd": "request.get",
            "url": request.full_url,
            "maxTimeout": max_timeout_ms,
        }
        try:
            async with asyncio.timeout(timeout):
                return await self._fetch_page(request, payload)
        except (httpx.RequestError, httpx.InvalidURL, TimeoutError) as error:
            raise TransportError(f"FlareSolverr request failed ({type(error).__name__})") from None
        except ValidationError, UnicodeError:
            raise TransportError("invalid FlareSolverr response") from None

    async def _fetch_page(self, request: Request, payload: dict[str, str | int]) -> Response:
        async with self._client.stream("POST", self._url, json=payload) as reply:
            result = await self._read_envelope(reply)
            if result.status == "error":
                reason = result.message.removeprefix("Error: ").removeprefix(
                    "Error solving the challenge. "
                )
                for prefix, challenge in _REFUSALS.items():
                    if reason.startswith(prefix):
                        return Response(request.full_url, None, b"", challenge=challenge)
                raise TransportError("FlareSolverr could not retrieve the page")
            page = result.solution
            if not reply.is_success or result.status != "ok" or page is None:
                raise TransportError("invalid FlareSolverr response")
            if page.url.username is not None or page.url.password is not None:
                raise TransportError("invalid FlareSolverr page URL")
            content = page.response.encode()
            if len(content) > self._max_bytes:
                raise TransportError("FlareSolverr page is too large")
            return Response(str(page.url), None, content)

    async def _read_envelope(self, reply: httpx.Response) -> _Result:
        envelope = bytearray()
        async for chunk in reply.aiter_bytes(chunk_size=65_536):
            # JSON escapes can encode one HTML byte as six bytes.
            if len(envelope) + len(chunk) > 6 * self._max_bytes + _RPC_OVERHEAD:
                raise TransportError("FlareSolverr response envelope is too large")
            envelope.extend(chunk)
        return _Result.model_validate_json(envelope)

    async def aclose(self) -> None:
        """Close the connection to the service."""
        await self._client.aclose()
