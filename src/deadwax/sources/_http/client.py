import asyncio
import hashlib
import importlib.util
import logging
import random
import re
import time
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Self
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

from deadwax.core import (
    BlockedError,
    ConfigurationError,
    NotFoundError,
    RateLimitedError,
    SourceError,
    TraceEvent,
    adapter_time_left,
    pause_adapter_timeout,
    trace,
)
from deadwax.sources._http.browser import BrowserFetcher
from deadwax.sources._http.cache import ResponseCache, cache_key
from deadwax.sources._http.challenge import SOLVABLE_CHALLENGES, detect_challenge
from deadwax.sources._http.impersonate import ImpersonateFetcher
from deadwax.sources._http.launch import bypassed
from deadwax.sources._http.messages import (
    BrowserMode,
    Fetcher,
    Request,
    Response,
    TransportError,
)
from deadwax.sources._http.nodriver import NodriverFetcher
from deadwax.sources._http.plain import HttpxFetcher
from deadwax.sources._http.profiles import CHROME, Profile, api_headers, browser_headers
from deadwax.sources._http.ratelimit import HostLimiters, Sleep
from deadwax.sources._http.retry import RETRY_STATUSES, RetryPolicy
from deadwax.sources._http.sessions import BROWSER_STEPS, BrowserSessions, FetcherFactory
from deadwax.sources._http.solve import challenge_budget, renew_budget
from deadwax.sources.config import DIRECT, ClientSettings, Escalation, HttpSettings

logger = logging.getLogger(__name__)

_NOT_FOUND = 404

# Header of the cache entry that remembers a page refused by bot protection.
_BLOCKED_HEADER = "x-deadwax-blocked"

# Header of that entry naming the route the page was refused on; a block on another
# route, such as before switching a source to 'direct', does not apply.
_ROUTE_HEADER = "x-deadwax-route"
_ENVIRONMENT_ROUTE = "environment"
_TOO_MANY_REQUESTS = 429

# Length of the body excerpt traced for a refusal that names no known protection.
_SNIPPET_CHARS = 160

# Extras that provide each escalation step.
_EXTRA_PACKAGES = {
    Escalation.IMPERSONATE: "curl_cffi",
    Escalation.BROWSER: "patchright",
    Escalation.NODRIVER: "nodriver",
}


def _impersonate(settings: HttpSettings, proxy: str | None) -> Fetcher:
    return ImpersonateFetcher(
        timeout=settings.timeout,
        max_bytes=settings.max_response_bytes,
        proxy=proxy,
        bypass=settings.proxy_bypass,
    )


def _nodriver(settings: HttpSettings, proxy: str | None) -> Fetcher:
    return NodriverFetcher(
        timeout=settings.timeout,
        max_bytes=settings.max_response_bytes,
        proxy=proxy,
        mode=BrowserMode.of(settings),
        browser_path=settings.nodriver_browser_path,
        sandbox=settings.nodriver_sandbox,
        challenge_wait=challenge_seconds(settings),
        auto_solve=settings.browser_auto_solve,
        manual_challenge_wait=settings.headed_challenge_wait,
        profile_dir=settings.nodriver_profile_dir,
        mask_headless=settings.browser_mask_headless,
        window_size=settings.browser_window_size,
        args=settings.browser_args,
        bypass=settings.proxy_bypass,
    )


def _browser(settings: HttpSettings, proxy: str | None) -> Fetcher:
    return BrowserFetcher(
        timeout=settings.timeout,
        max_bytes=settings.max_response_bytes,
        proxy=proxy,
        mode=BrowserMode.of(settings),
        channel=settings.patchright_channel,
        challenge_wait=challenge_seconds(settings),
        auto_solve=settings.browser_auto_solve,
        manual_challenge_wait=settings.headed_challenge_wait,
        profile_dir=settings.patchright_profile_dir,
        mask_headless=settings.browser_mask_headless,
        sandbox=settings.patchright_sandbox,
        window_size=settings.browser_window_size,
        args=settings.browser_args,
        bypass=settings.proxy_bypass,
    )


def challenge_seconds(settings: HttpSettings) -> float:
    """Return how long the browser transports of one request may wait for a challenge."""
    if settings.browser_auto_solve:
        return settings.browser_solve_wait
    return settings.browser_challenge_wait


def _installed(package: str) -> bool:
    return importlib.util.find_spec(package) is not None


def _utcnow() -> datetime:
    return datetime.now(UTC)


def escalation_steps(
    selected: tuple[Escalation, ...],
    installed: Callable[[str], bool] = _installed,
) -> list[Escalation]:
    """Return the source's transports in order, omitting missing optional packages."""
    return [
        step for step in selected if step is Escalation.HTTPX or installed(_EXTRA_PACKAGES[step])
    ]


def route(proxy: str | None) -> str:
    """Name the way requests leave for a proxy setting, without credentials."""
    if proxy is None:
        return _ENVIRONMENT_ROUTE
    if proxy == DIRECT:
        return DIRECT
    parts = urlsplit(proxy)
    return f"{parts.scheme}://{parts.netloc.rpartition('@')[2]}"


def route_profile(directory: Path | None, route_name: str) -> Path | None:
    """Return the persistent profile of a route; Chrome cannot open one profile twice."""
    if directory is None or route_name == _ENVIRONMENT_ROUTE:
        return directory
    suffix = re.sub(r"[^A-Za-z0-9.]+", "-", urlsplit(route_name).netloc or route_name)
    return directory.with_name(f"{directory.name}-{suffix.strip('-')}")


def redact(url: str, secret_params: Collection[str]) -> str:
    """Remove secret query parameters from a URL."""
    if not secret_params:
        return url
    parts = urlsplit(url)
    query = parse_qsl(parts.query, keep_blank_values=True)
    kept = [(k, v) for k, v in query if k not in secret_params]
    if len(kept) == len(query):
        return url
    return urlunsplit(parts._replace(query=urlencode(kept)))


def _refusal_snippet(response: Response) -> str | None:
    """Return the start of a refusal's body, with its whitespace collapsed.

    A challenge never gets here: it ends the request as `BlockedError`, without a response.
    """
    if response.ok or response.status == _NOT_FOUND:
        return None
    return " ".join(response.text.split())[:_SNIPPET_CHARS]


@dataclass(slots=True)
class HttpResources:
    """Objects shared across the lookups of one client; tests replace transports and time."""

    limiters: HostLimiters = field(default_factory=HostLimiters)
    cache: ResponseCache | None = None
    transport: httpx.AsyncBaseTransport | None = None
    escalations: Mapping[Escalation, FetcherFactory] = field(
        default_factory=lambda: {
            Escalation.IMPERSONATE: _impersonate,
            Escalation.BROWSER: _browser,
            Escalation.NODRIVER: _nodriver,
        },
    )
    installed: Callable[[str], bool] = _installed
    sleep: Sleep = asyncio.sleep
    now: Callable[[], datetime] = _utcnow
    rng: random.Random = field(default_factory=random.Random)
    sessions: BrowserSessions = field(default_factory=BrowserSessions)


@dataclass(slots=True)
class _Exchange:
    """What happened to one request, for its `http.request` event."""

    cache: str
    fetchers: list[str] = field(default_factory=list)
    attempts: int = 0
    route: str | None = None


@dataclass(frozen=True, slots=True)
class ClientSpec:
    """How one adapter talks to its source.

    `refusal_markers` pairs the body texts of this source's flat refusal pages with the
    challenge names they report; like the global refusal markers they count only on a
    refusal status.
    """

    source: str
    profile: Profile = Profile.API
    headers: Mapping[str, str] = field(default_factory=dict)
    secret_params: frozenset[str] = frozenset()
    required_marker: bytes | None = None
    refusal_markers: tuple[tuple[str, str], ...] = ()


class _OpenBlockError(BlockedError):
    """A block that not every transport of the ladder met, so it is never cached."""


def _failure_type(challenged: bool, incomplete: bool) -> type[SourceError]:
    """Pick the error that ends a ladder: only a block every transport met is cached."""
    if not challenged:
        return SourceError
    return _OpenBlockError if incomplete else BlockedError


class HttpClient:
    """Rate-limited, retrying, caching HTTP client of one adapter.

    Browser-profile clients try their configured transports when a page shows a challenge.
    A headless browser that meets a challenge retries headed, and the source stays headed;
    a hidden browser does not, because it must not show a window.
    """

    def __init__(
        self,
        spec: ClientSpec,
        settings: ClientSettings,
        resources: HttpResources,
    ) -> None:
        self.spec = spec
        self.settings = settings
        self._settings = settings.http
        self._resources = resources
        self._proxy = settings.proxy_url
        self._route = route(self._proxy)
        self._browser_settings = self._settings.model_copy(
            update={
                "patchright_profile_dir": route_profile(
                    self._settings.patchright_profile_dir,
                    self._route,
                ),
                "nodriver_profile_dir": route_profile(
                    self._settings.nodriver_profile_dir,
                    self._route,
                ),
            },
        )

        self._policy = RetryPolicy(
            retries=self._settings.retries,
            base=self._settings.retry_base,
            max_wait=self._settings.max_retry_wait,
        )

        profile_headers = (
            api_headers(self._settings.contact)
            if spec.profile is Profile.API
            else browser_headers(CHROME)
        )
        self._plain = HttpxFetcher(
            headers={**profile_headers, **spec.headers},
            timeout=self._settings.timeout,
            max_bytes=self._settings.max_response_bytes,
            transport=resources.transport,
            proxy=self._proxy,
            bypass=self._settings.proxy_bypass,
        )

        self._steps = (
            escalation_steps(settings.html_transports, resources.installed)
            if spec.profile is Profile.BROWSER
            else [Escalation.HTTPX]
        )
        profile_policy = (
            f"{self._settings.patchright_channel}|{BrowserMode.of(self._settings)}|"
            f"{self._settings.patchright_profile_dir}|{self._settings.nodriver_profile_dir}|"
            f"{self._settings.headed_fallback}|{self._settings.headed_challenge_wait}|"
            f"{self._settings.browser_window_size}|{self._settings.browser_args}|"
            f"{self._settings.proxy_bypass}|{self._settings.browser_auto_solve}|"
            f"{self._settings.browser_mask_headless}"
        )
        self._policy_signature = (
            f"{','.join(self._steps)}:{hashlib.sha256(profile_policy.encode()).hexdigest()}"
        )
        self._escalated: dict[Escalation, Fetcher] = {}
        self._level = 0
        self._configured_mode = BrowserMode.of(self._settings)
        self._mode = self._configured_mode
        self._unavailable = (
            [
                f"{step} unavailable: install {_EXTRA_PACKAGES[step]}"
                for step in settings.html_transports
                if step not in self._steps and step is not Escalation.HTTPX
            ]
            if spec.profile is Profile.BROWSER
            else []
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close every transport the client opened."""
        await self._plain.aclose()
        for fetcher in self._escalated.values():
            await fetcher.aclose()
        self._escalated.clear()

    async def get(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        required_marker: bytes | None = None,
    ) -> Response:
        """Send a GET request; see `request`."""
        return await self.request(
            "GET",
            url,
            params=params,
            headers=headers,
            required_marker=required_marker,
        )

    async def request(  # noqa: PLR0913 -- the parts of one HTTP call
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        body: bytes | None = None,
        required_marker: bytes | None = None,
    ) -> Response:
        """Return a 2xx response from the cache or the source.

        A `required_marker` names bytes a usable 2xx response must contain; it overrides the
        client spec's for this request. Raises `NotFoundError` on 404, `RateLimitedError`
        when the source keeps refusing, `BlockedError` when every transport meets a
        challenge, and `SourceError` otherwise.
        """
        request = Request(
            method=method,
            url=url,
            params=tuple((params or {}).items()),
            headers=tuple((headers or {}).items()),
            body=body,
            required_marker=required_marker
            if required_marker is not None
            else self.spec.required_marker,
        )
        exchange = _Exchange(cache="off" if self._resources.cache is None else "miss")
        started = time.monotonic()
        try:
            response = await self._request(request, exchange)
        except SourceError as error:
            self._trace(request, exchange, started, None, error)
            raise
        self._trace(request, exchange, started, response, None)
        return self._check(response)

    def _trace(
        self,
        request: Request,
        exchange: _Exchange,
        started: float,
        response: Response | None,
        error: SourceError | None,
    ) -> None:
        fields: dict[str, object] = {
            "method": request.method,
            "url": redact(request.full_url, self.spec.secret_params),
            "cache": exchange.cache,
            "fetchers": exchange.fetchers,
            "attempts": exchange.attempts,
            "duration_ms": round((time.monotonic() - started) * 1000),
        }
        if exchange.route is not None:
            fields["route"] = exchange.route
        if response is not None:
            fields |= {
                "status": response.status,
                "final_url": response.url,
                "content_type": response.headers.get("content-type"),
                "server": response.headers.get("server"),
                "bytes": len(response.content),
                "sha256": hashlib.sha256(response.content).hexdigest(),
            }
            if (snippet := _refusal_snippet(response)) is not None:
                fields["snippet"] = snippet
        if error is not None:
            fields["error"] = {"type": type(error).__name__, "message": str(error)}
        trace(logger, TraceEvent.HTTP_REQUEST, **fields)

    async def _cache_hit(
        self,
        cache: ResponseCache,
        request: Request,
        exchange: _Exchange,
    ) -> Response | None:
        """Return a cached response this request can use, or None to fetch it instead."""
        cached = await cache.get(cache_key(self.spec.source, request, self.spec.secret_params))
        if cached is None:
            return None
        exchange.cache = "hit"
        blocked = cached.headers.get(_BLOCKED_HEADER)
        if blocked is None:
            if (
                request.required_marker is not None
                and cached.ok
                and request.required_marker not in cached.content
            ):
                # The cached page passed a weaker check than this request needs.
                exchange.cache = "miss"
            else:
                return cached
        elif (
            cached.headers.get(_ROUTE_HEADER, _ENVIRONMENT_ROUTE) == self._route
            and cached.headers.get("x-deadwax-transports") == self._policy_signature
        ):
            exchange.cache = "blocked"
            raise BlockedError(f"{blocked} (cached)", url=cached.url)
        else:
            exchange.cache = "miss"
        return None

    async def _request(self, request: Request, exchange: _Exchange) -> Response:
        """Return the response from the cache or the source, without checking its status."""
        cache = self._resources.cache
        if (
            cache is not None
            and (hit := await self._cache_hit(cache, request, exchange)) is not None
        ):
            return hit
        key = cache_key(self.spec.source, request, self.spec.secret_params)

        try:
            with challenge_budget(challenge_seconds(self._settings)):
                response = await self._fetch(request, exchange)
        except BlockedError as error:
            if (
                cache is not None
                and error.url is not None
                and not isinstance(error, _OpenBlockError)
            ):
                marker = Response(
                    url=error.url,
                    status=403,
                    content=b"",
                    headers={
                        _BLOCKED_HEADER: str(error),
                        _ROUTE_HEADER: self._route,
                        "x-deadwax-transports": self._policy_signature,
                    },
                )
                await cache.put(key, marker, self.settings.blocked_ttl)
            raise
        response = Response(
            url=redact(response.url, self.spec.secret_params),
            status=response.status,
            content=response.content,
            headers=response.headers,
        )
        if cache is not None and response.ok:
            await cache.put(key, response, self.settings.ttl)
        elif cache is not None and response.status == _NOT_FOUND:
            await cache.put(key, response, self.settings.not_found_ttl)
        return response

    def _check(self, response: Response) -> Response:
        if response.ok:
            return response
        if response.status == _NOT_FOUND:
            raise NotFoundError("not found", url=response.url)
        if response.status == _TOO_MANY_REQUESTS:
            raise RateLimitedError("too many requests", url=response.url)
        raise SourceError(f"HTTP {response.status}", url=response.url, status=response.status)

    def _route_of(self, request: Request) -> str:
        """Name the route of one request: a host on the bypass list skips the proxy."""
        if self._route not in {DIRECT, _ENVIRONMENT_ROUTE} and bypassed(
            urlsplit(request.url).hostname or "",
            self._settings.proxy_bypass,
        ):
            return DIRECT
        return self._route

    def _fetcher(self, step: Escalation) -> Fetcher:
        if step is Escalation.HTTPX:
            return self._plain
        if step not in self._escalated:
            self._escalated[step] = self._resources.escalations[step](self._settings, self._proxy)
        return self._escalated[step]

    def _label(self, step: Escalation) -> str:
        if step is Escalation.HTTPX:
            return self._plain.name
        if step in BROWSER_STEPS and self._mode is not self._configured_mode:
            return f"{step}[{self._mode}]"
        return str(step)

    def _next_step(self, level: int, first: int, notes: list[str]) -> Escalation | None:
        """Return the transport at `level`, or None when the ladder ends there.

        A browser after the request's first transport is not started when less adapter time
        is left than one page load: it would turn a blocked source into a timeout, so the
        request ends with what it has. Plain clients answer in seconds and always run.
        """
        if level >= len(self._steps):
            return None
        step = self._steps[level]
        if level == first or step not in BROWSER_STEPS:
            return step
        left = adapter_time_left()
        if left is None or left >= self._settings.timeout:
            return step
        notes.append(
            f"{self._label(step)} skipped: {left:.0f} s left of the adapter timeout",
        )
        trace(logger, TraceEvent.HTTP_STEP_SKIPPED, step=step, left_s=round(left, 1))
        return None

    def _falls_back(self, step: Escalation, challenge: str) -> bool:
        """Whether a challenge in this headless browser step is retried headed.

        A refusal of the address, such as an Akamai block, is the same with a window.
        """
        return (
            step in BROWSER_STEPS
            and challenge in SOLVABLE_CHALLENGES
            and self._mode is BrowserMode.HEADLESS
            and self._settings.headed_fallback
        )

    async def _fetch(self, request: Request, exchange: _Exchange) -> Response:
        safe_url = redact(request.full_url, self.spec.secret_params)
        reason = ""
        tried: list[str] = []
        challenge_reason: str | None = None
        notes: list[str] = []
        incomplete = False
        level = first = self._level
        while (step := self._next_step(level, first, notes)) is not None:
            try:
                response = await self._attempt(step, request, safe_url, exchange)
            except TransportError as error:
                error.url = error.url or safe_url
                if level == len(self._steps) - 1 and challenge_reason is None:
                    raise
                notes.append(f"{self._label(step)} failed: {error}")
                incomplete = True
                trace(logger, TraceEvent.HTTP_STEP_FAILED, step=step, reason=str(error))
                level += 1
                continue
            except SourceError as error:
                error.url = error.url or safe_url
                raise
            except ConfigurationError as error:
                await self._drop_step(level, error)
                continue
            label = self._label(step)
            tried.append(label)
            problem = self._problem(
                response, safe_url, label, self._route_of(request), request.required_marker
            )
            if problem is None:
                self._level = level
                return response
            reason, challenge = problem
            challenge_reason = reason if challenge else challenge_reason
            if challenge and self._falls_back(step, reason):
                self._mode = BrowserMode.HEADED
                renew_budget()
                trace(logger, TraceEvent.HTTP_HEADED_FALLBACK, url=safe_url, fetcher=label)
                continue
            level += 1
        incomplete |= level < len(self._steps)  # a step was skipped for time
        kind = _failure_type(challenge_reason is not None, incomplete)
        raise self._failure(kind, challenge_reason or reason, tried, notes, safe_url)

    def _failure(
        self,
        kind: type[SourceError],
        detail: str,
        tried: list[str],
        notes: list[str],
        url: str,
    ) -> SourceError:
        """Build the error that ends a ladder; a block some transport did not meet is not cached."""
        messages = [*self._unavailable, *notes]
        unavailable = f"; {'; '.join(messages)}" if messages else ""
        return kind(f"{detail} (tried {', '.join(tried)}{unavailable})", url=url)

    def _problem(
        self,
        response: Response,
        safe_url: str,
        label: str,
        route_name: str,
        marker: bytes | None,
    ) -> tuple[str, bool] | None:
        """Return why a page is unusable and whether it is a challenge, or None when usable."""
        challenge = detect_challenge(
            response.status,
            response.headers,
            response.content,
            refusal_markers=self.spec.refusal_markers,
        )
        if challenge:
            trace(
                logger,
                TraceEvent.HTTP_CHALLENGE,
                url=safe_url,
                challenge=challenge,
                fetcher=label,
                route=route_name,
            )
            return challenge, True
        # An error status is classified by its status; only a 2xx page must show the marker.
        if marker is not None and response.ok and marker not in response.content:
            trace(logger, TraceEvent.HTTP_PAGE_INCOMPLETE, url=safe_url, fetcher=label)
            return "required page state missing", False
        return None

    async def _drop_step(self, level: int, error: ConfigurationError) -> None:
        """Skip one unavailable transport and continue with the next."""
        step = self._steps[level]
        trace(logger, TraceEvent.HTTP_STEP_DROPPED, step=step, reason=str(error))
        self._unavailable.append(f"{step} unavailable: {error}")
        del self._steps[level]
        self._level = min(self._level, max(len(self._steps) - 1, 0))
        if (fetcher := self._escalated.pop(step, None)) is not None:
            await fetcher.aclose()

    def _should_retry(self, response: Response) -> bool:
        if response.status not in RETRY_STATUSES:
            return False
        return detect_challenge(response.status, response.headers, response.content) is None

    async def _fetch_once(self, step: Escalation, request: Request) -> Response:
        if step is Escalation.IMPERSONATE:
            # curl_cffi brings the browser headers of its TLS profile; only the adapter's
            # own, such as a source's User-Agent setting, are added to the caller's.
            headers = (*self.spec.headers.items(), *request.headers)
            return await self._fetcher(step).fetch(replace(request, headers=headers))
        if step not in BROWSER_STEPS:
            return await self._fetcher(step).fetch(request)
        sessions = self._resources.sessions
        factory = self._resources.escalations[step]
        async with sessions.use(
            step,
            factory,
            self._browser_settings,
            self._proxy,
            self._mode,
        ) as lease:
            if lease.mode is not BrowserMode.HEADED:
                return await lease.fetcher.fetch(request)

            # A visible browser may wait for a visitor; its requests are not adapter time.
            self._mode = BrowserMode.HEADED
            async with pause_adapter_timeout():
                return await lease.fetcher.fetch(request)

    async def _fetch_recorded(
        self,
        step: Escalation,
        request: Request,
        exchange: _Exchange,
    ) -> Response:
        try:
            return await self._fetch_once(step, request)
        finally:
            exchange.fetchers.append(self._label(step))
            exchange.route = self._route_of(request)

    async def _attempt(
        self,
        step: Escalation,
        request: Request,
        safe_url: str,
        exchange: _Exchange,
    ) -> Response:
        """Send one request through a transport, retrying on 429, 5xx, and network errors."""
        host = urlsplit(request.url).hostname or ""
        limiter = self._resources.limiters.get(host, self.settings.rate)
        rng = self._resources.rng
        attempt = 0

        while True:
            await limiter.acquire()
            exchange.attempts += 1
            try:
                response = await self._fetch_recorded(step, request, exchange)
            except TransportError as error:
                if attempt >= self._policy.retries:
                    raise
                delay = self._policy.backoff(attempt, rng)
                trace(logger, TraceEvent.HTTP_RETRY, url=safe_url, error=str(error), delay_s=delay)
            else:
                if attempt >= self._policy.retries or not self._should_retry(response):
                    return response
                retry_after = response.headers.get("retry-after")
                delay = self._policy.delay(attempt, retry_after, rng, self._resources.now())
                if delay > self._policy.max_wait:
                    raise RateLimitedError(f"asked to wait {delay:.0f} s", url=safe_url)
                trace(
                    logger,
                    TraceEvent.HTTP_RETRY,
                    url=safe_url,
                    status=response.status,
                    delay_s=delay,
                )
            await self._resources.sleep(delay)
            attempt += 1
