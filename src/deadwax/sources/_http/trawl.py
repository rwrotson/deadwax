import asyncio
import logging
from http import HTTPStatus
from typing import Annotated, Literal

import httpx
from pydantic import AnyHttpUrl, BaseModel, Field, StrictBool, StrictInt, ValidationError

from deadwax.core import TraceEvent, trace
from deadwax.sources._http.messages import Request, Response, TransportError
from deadwax.sources._http.remote import read_envelope, remote_budget
from deadwax.sources.config import HttpSettings

logger = logging.getLogger(__name__)

type _Tier = Literal[1, 2, 3, 4]
type _Milliseconds = Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]

_ORIGIN_STATUSES = range(200, 600)
_REFUSALS = {"http-401": 401, "http-403": 403, "http-429": 429, "http-451": 451}
_RATE_LIMITED = 429

# TRAWL 2.0.0 serializes the HTTP body again as a byte-indexed object.
_ENVELOPE_EXPANSION = 24


class _Timing(BaseModel):
    tier: _Tier
    status: Literal["success", "blocked", "needs-js", "timeout", "error", "skipped"]
    duration_ms: _Milliseconds = Field(alias="durationMs")
    reason: str | None = None


class _Diagnostics(BaseModel):
    timings: list[_Timing] = Field(default_factory=list)
    total_ms: _Milliseconds | None = Field(alias="totalMs", default=None)

    def emit(
        self, service_status: int, origin_status: int | None, page: _Page | None = None
    ) -> None:
        trace(
            logger,
            TraceEvent.HTTP_TRAWL,
            service_status=service_status,
            origin_status=origin_status,
            tier=page.tier if page else None,
            fetch_method=page.fetch_method if page else None,
            total_ms=self.total_ms,
            session_reused=page.session_cached if page else None,
            timings=[
                {"tier": step.tier, "status": step.status, "duration_ms": step.duration_ms}
                for step in self.timings
            ],
        )


class _Page(_Diagnostics):
    url: AnyHttpUrl
    html: str
    status_code: StrictInt | None = Field(alias="statusCode", default=None)
    tier: _Tier
    session_cached: StrictBool | None = Field(alias="sessionCached", default=None)

    @property
    def fetch_method(self) -> str:
        return "http" if self.tier == 1 else "browser"

    @property
    def origin_status(self) -> int | None:
        status = self.status_code
        if status not in _ORIGIN_STATUSES:
            return None
        # The pinned service can synthesize 200 for a browser page without a response.
        if status == HTTPStatus.OK and self.tier != 1:
            return None
        return status


class _Failure(_Diagnostics):
    error: str

    def response(self, service_status: int, request: Request) -> Response:
        refusals = [step for step in self.timings if step.status == "blocked"]
        origin_status = next(
            (
                _REFUSALS[step.reason]
                for step in reversed(refusals)
                if step.reason is not None and step.reason in _REFUSALS
            ),
            None,
        )
        self.emit(service_status, origin_status)
        if origin_status == _RATE_LIMITED:
            return Response(request.full_url, origin_status, b"")
        if refusals:
            return Response(request.full_url, origin_status, b"", challenge="TRAWL origin refusal")
        if self.error == "Scrape deadline exceeded" or any(
            step.status == "timeout" for step in self.timings
        ):
            raise TransportError("TRAWL scrape timed out")
        raise TransportError("TRAWL could not retrieve the page")


class TrawlFetcher:
    """Fetch HTML through the native API of a separately operated TRAWL service."""

    name = "trawl"

    def __init__(self, settings: HttpSettings, transport: httpx.AsyncBaseTransport | None) -> None:
        self._url = str(settings.trawl_url)
        self._timeout = settings.timeout
        self._max_bytes = settings.max_response_bytes
        self._client = httpx.AsyncClient(
            timeout=self._timeout, trust_env=False, transport=transport
        )

    async def fetch(self, request: Request) -> Response:
        """Return HTML within the request and adapter time limits."""
        timeout, max_timeout_ms = remote_budget(self._timeout, "TRAWL")
        payload = {
            "url": request.full_url,
            "maxTimeout": max_timeout_ms,
            "solveEmbeddedCaptchas": False,
        }
        try:
            async with (
                asyncio.timeout(timeout),
                self._client.stream("POST", self._url, json=payload) as reply,
            ):
                envelope = await read_envelope(
                    reply, self._max_bytes, "TRAWL", expansion=_ENVELOPE_EXPANSION
                )
                if not reply.is_success:
                    return _Failure.model_validate_json(envelope).response(
                        reply.status_code, request
                    )
                page = _Page.model_validate_json(envelope)
                return self._page(page, reply.status_code)
        except (httpx.RequestError, httpx.InvalidURL, TimeoutError) as error:
            raise TransportError(f"TRAWL request failed ({type(error).__name__})") from None
        except ValidationError, UnicodeError:
            raise TransportError("invalid TRAWL response") from None

    def _page(self, page: _Page, service_status: int) -> Response:
        if page.url.username is not None or page.url.password is not None:
            raise TransportError("invalid TRAWL page URL")
        content = page.html.encode()
        if len(content) > self._max_bytes:
            raise TransportError("TRAWL page is too large")
        status = page.origin_status
        page.emit(service_status, status, page)
        return Response(str(page.url), status, content)

    async def aclose(self) -> None:
        """Close the connection to the service."""
        await self._client.aclose()
