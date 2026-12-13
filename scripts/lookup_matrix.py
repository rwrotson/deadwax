import argparse
import asyncio
import json
import logging
import sys
import time
from collections.abc import Awaitable, Callable, Collection, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import cast
from urllib.parse import urlsplit, urlunsplit

import httpx
from scripts.matrix_corpus import (
    DEFAULT_CORPUS,
    Case,
    Corpus,
    ExpectedFact,
    RequestCheck,
    load_corpus,
    matches_prefix,
    report_url,
    validate_coverage,
)

from deadwax import (
    TRACE_ATTRIBUTE,
    AdapterError,
    Deadwax,
    DeadwaxError,
    Dossier,
    Escalation,
    LookupConfig,
    SourceInfo,
    SourceState,
    TraceEvent,
    describe_sources,
    parse_query,
)
from deadwax.sources import RequestSkippedError, guard_requests
from deadwax.sources.config import REMOTE_HTML_STEPS

RequestSkipped = RequestSkippedError


class MatrixMode(StrEnum):
    """HTTP routing comparison used by the lookup matrix."""

    NATIVE_HTTP = "native-http"
    SERVER = "server"
    REMOTE_HTML = "remote-html"
    TRAWL = "trawl"


class Outcome(StrEnum):
    """Observed or expected outcome, independent of the adapter's error wording."""

    PASS = "pass"  # noqa: S105 -- verification result
    NOT_OBSERVED = "not_observed"
    BLOCKED = "blocked"
    INCOMPLETE_PAGE = "incomplete_page"
    TIMEOUT = "timeout"
    SERVICE_FAILURE = "service_failure"
    INCOMPATIBLE_REQUEST = "incompatible_request"
    RECORD_MISMATCH = "record_mismatch"
    NOT_FOUND = "not_found"
    MISSING_KEY = "missing_key"
    QUOTA = "quota"
    RATE_LIMITED = "rate_limited"
    ACCESS_REFUSED = "access_refused"
    ACCESS_SKIPPED = "access_skipped"
    SEED_UNAVAILABLE = "seed_unavailable"
    PARSE_FAILED = "parse_failed"
    FACT_MISSING = "fact_missing"
    PROVENANCE_MISMATCH = "provenance_mismatch"
    TRANSPORT_UNCONFIRMED = "transport_unconfirmed"
    REQUEST_FAILED = "request_failed"


@dataclass(frozen=True, slots=True)
class Attempt:
    """Sanitized trace summary of an HTTP exchange, including retries."""

    number: int
    source: str
    method: str | None
    url: str | None
    final_url: str | None
    origin_status: int | None
    fetchers: tuple[str, ...]
    responding_transport: str | None
    attempts: int
    duration_ms: int | None
    result: Outcome
    reason: str | None = None
    tier: int | None = None
    session: str | None = None
    session_reused: bool | None = None
    challenge: str | None = None
    blocked_evidence: bool = False
    redirect_chain: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RequestResult:
    """Match one declared route to observed exchanges."""

    method: str
    role: str
    url_prefix: str
    final_url_prefix: str | None
    occurrence: int | None
    attempts: tuple[int, ...]
    fetch: Outcome
    result: Outcome


@dataclass(frozen=True, slots=True)
class LookupRow:
    """One scenario's fetch, parsing, and fact verification evidence."""

    case_id: str
    source: str
    kind: str
    form: str
    mode: MatrixMode
    result: Outcome
    reason: str | None = None
    duration_ms: int = 0
    attempts: tuple[Attempt, ...] = ()
    request_checks: tuple[RequestResult, ...] = ()
    fetch: Outcome = Outcome.NOT_OBSERVED
    parse: Outcome = Outcome.NOT_OBSERVED
    extracted_fact: Outcome = Outcome.NOT_OBSERVED
    fact: Outcome = Outcome.NOT_OBSERVED
    identity: Outcome = Outcome.NOT_OBSERVED
    transport: Outcome = Outcome.NOT_OBSERVED
    fact_attempts: tuple[int, ...] = ()
    flaresolverr_calls: int = 0
    trawl_calls: int = 0


_HTTP_OK = range(200, 300)
_HTTP_STATUSES = range(100, 600)
_REMOTE_TIMEOUT_MESSAGES = {
    f"{name} request failed ({kind})"
    for name in ("FlareSolverr", "TRAWL")
    for kind in (
        "ConnectTimeout",
        "PoolTimeout",
        "ReadTimeout",
        "TimeoutError",
        "WriteTimeout",
    )
}
_REFUSAL_STATUSES = frozenset({401, 403, 451})
_STATUS_SERVICE_UNAVAILABLE = 503
_STATUS_LIMITED = 429
_STATUS_NOT_FOUND = 404
_QUOTA_MARKERS = ("quotaexceeded", "dailylimitexceeded", "quota has been exceeded")
_ALLOWED_METHODS = frozenset({"GET", "POST", "HEAD", "PUT", "PATCH", "DELETE", "OPTIONS"})
_TRANSPORT_NAMES = frozenset(Escalation)
_REQUEST_EVENT_NAMES = frozenset(
    {
        TraceEvent.HTTP_REQUEST,
        TraceEvent.HTTP_RETRY,
        TraceEvent.HTTP_CHALLENGE,
        TraceEvent.HTTP_PAGE_INCOMPLETE,
        TraceEvent.ADAPTER_END,
        TraceEvent.PARSE_UNRECOGNIZED,
    },
)
_INCOMPATIBLE_REASONS = (
    "only public HTTP GET requests are supported",
    "the source has an explicit proxy route",
    "the request contains credentials",
    "the request needs custom headers",
    "the request method is not in the source's TRAWL policy",
    "the host is not in the source's TRAWL policy",
    "the request has a body without a content-type header",
    "the request body encoding is not in the source's TRAWL policy",
)
_WIKIMEDIA_ERROR_CODES = {
    "ratelimited": Outcome.RATE_LIMITED,
    "maxlag": Outcome.RATE_LIMITED,
    "blocked": Outcome.ACCESS_REFUSED,
    "permissiondenied": Outcome.ACCESS_REFUSED,
    "readonly": Outcome.ACCESS_REFUSED,
}
_FAILURE_ORDER = (
    Outcome.RATE_LIMITED,
    Outcome.QUOTA,
    Outcome.ACCESS_REFUSED,
    Outcome.MISSING_KEY,
    Outcome.BLOCKED,
    Outcome.INCOMPATIBLE_REQUEST,
    Outcome.TIMEOUT,
    Outcome.SERVICE_FAILURE,
    Outcome.INCOMPLETE_PAGE,
    Outcome.ACCESS_SKIPPED,
    Outcome.SEED_UNAVAILABLE,
    Outcome.RECORD_MISMATCH,
    Outcome.NOT_FOUND,
    Outcome.PARSE_FAILED,
    Outcome.REQUEST_FAILED,
    Outcome.TRANSPORT_UNCONFIRMED,
    Outcome.PROVENANCE_MISMATCH,
    Outcome.FACT_MISSING,
)
_RESULT_REASONS = {
    Outcome.ACCESS_REFUSED: "the source refused access",
    Outcome.BLOCKED: "the source returned a challenge or block page",
    Outcome.FACT_MISSING: "the dossier did not contain the expected fact value",
    Outcome.MISSING_KEY: "the operation requires a source credential",
    Outcome.NOT_FOUND: "the source could not find the requested record",
    Outcome.NOT_OBSERVED: "a required request or result was not observed",
    Outcome.PARSE_FAILED: "the adapter could not parse the returned data",
    Outcome.PROVENANCE_MISMATCH: "the fact did not come from the expected source and origin",
    Outcome.QUOTA: "the source reported a quota or credential refusal",
    Outcome.RATE_LIMITED: "the source returned HTTP 429 or requested a retry delay",
    Outcome.RECORD_MISMATCH: "the result did not match the expected identity",
    Outcome.REQUEST_FAILED: "the request or source lookup failed",
    Outcome.TIMEOUT: "the request or source lookup exceeded its time budget",
    Outcome.TRANSPORT_UNCONFIRMED: "no successful matching exchange confirmed the required route",
}


@dataclass(frozen=True, slots=True)
class _Event:
    name: str
    fields: dict[str, object]


@dataclass(slots=True)
class _Capture:
    events: list[_Event]
    halted: dict[str, Outcome]

    def check(self, source: str) -> None:
        if source in self.halted:
            raise RequestSkipped(after_stop=True)


_capture: ContextVar[_Capture | None] = ContextVar("lookup_matrix_events", default=None)

# Minimum seconds between scenario lookups of one source in a paced run.
SOURCE_INTERVAL_SECONDS = 2.0
# Pause after a refusal, challenge or rate-limit stop before the run continues.
STOP_COOLDOWN_SECONDS = 30.0

type Sleep = Callable[[float], Awaitable[None]]

_COOLDOWN_OUTCOMES = frozenset({Outcome.ACCESS_REFUSED, Outcome.BLOCKED, Outcome.RATE_LIMITED})


class _Pacer:
    """Keep one source's lookups apart and pause after a stop."""

    def __init__(self, sleep: Sleep, clock: Callable[[], float]) -> None:
        self._sleep = sleep
        self._clock = clock
        self._last: dict[str, float] = {}

    async def wait(self, source: str) -> None:
        now = self._clock()
        last = self._last.get(source)
        if last is not None and (delay := SOURCE_INTERVAL_SECONDS - (now - last)) > 0:
            await self._sleep(delay)
            now = self._clock()
        self._last[source] = now

    def mark(self, sources: Collection[str]) -> None:
        now = self._clock()
        for source in sources:
            self._last[source] = now

    async def cool(self) -> None:
        await self._sleep(STOP_COOLDOWN_SECONDS)


class _Collector(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        capture = _capture.get()
        if capture is None or record.msg not in _REQUEST_EVENT_NAMES:
            return
        raw = getattr(record, TRACE_ATTRIBUTE, None)
        if isinstance(raw, dict):
            event = _Event(record.msg, cast(dict[str, object], raw))
            capture.events.append(event)
            source = event.fields.get("source")
            if isinstance(source, str) and (outcome := _stop_reason(event)) is not None:
                capture.halted.setdefault(source, outcome)


@contextmanager
def _collect_trace(halted: dict[str, Outcome]) -> Iterator[list[_Event]]:
    logger = logging.getLogger("deadwax")
    events: list[_Event] = []
    capture = _Capture(events, halted)
    token = _capture.set(capture)
    handler = _Collector(logging.DEBUG)
    level, propagate = logger.level, logger.propagate
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    try:
        with guard_requests(capture.check):
            yield events
    finally:
        logger.setLevel(level)
        logger.propagate = propagate
        logger.removeHandler(handler)
        _capture.reset(token)


def safe_url(value: object) -> str | None:
    """Return the HTTP(S) origin for display, dropping sensitive URL components."""
    if not isinstance(value, str) or not (url := report_url(value)):
        return None
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, "", "", ""))


def configure_mode(config: LookupConfig, mode: MatrixMode) -> LookupConfig:
    """Disable caching and set HTML routing while preserving API clients and budgets."""
    backend = (
        "trawl"
        if mode is MatrixMode.TRAWL or config.http.browser_backend == "trawl"
        else "flaresolverr"
    )
    http_changes: dict[str, object] = {
        "browser_backend": backend,
        "retries": 0,
        "browser_auto_solve": False,
        "headed_fallback": False,
    }
    sources = config.sources
    html_sources = {
        source.source for source in describe_sources(config) if source.access.html_transports
    }
    if mode is not MatrixMode.SERVER:
        if mode is MatrixMode.NATIVE_HTTP:
            step = Escalation.HTTPX
            http_changes |= {"browser_backend": "local", "escalation": ()}
        else:
            step = Escalation.TRAWL if mode is MatrixMode.TRAWL else Escalation(backend)
            http_changes["escalation"] = (step,)
        sources = sources.model_copy(
            update={
                name: sources.of(name).model_copy(update={"html_transports": (step,)})
                for name in type(sources).model_fields
                if name in html_sources
            },
        )
    return config.model_copy(
        update={
            "http": config.http.model_copy(update=http_changes),
            "cache": config.cache.model_copy(update={"enabled": False, "path": None}),
            "concurrency": 1,
            "sources": sources,
        },
    )


def _int(value: object) -> int | None:
    return value if type(value) is int else None


def _fields(value: object) -> dict[str, object]:
    return cast(dict[str, object], value) if isinstance(value, dict) else {}


def _items(value: object) -> list[object]:
    return cast(list[object], value) if isinstance(value, list) else []


def _fetchers(value: object) -> tuple[str, ...]:
    return tuple(
        transport
        for token in _items(value)
        if isinstance(token, str) and (transport := token.partition("[")[0]) in _TRANSPORT_NAMES
    )


def _origin_status(fields: dict[str, object]) -> int | None:
    status = _int(fields.get("status"))
    return status if status in _HTTP_STATUSES else None


def _precedence(outcomes: Collection[Outcome], default: Outcome) -> Outcome:
    return next((outcome for outcome in _FAILURE_ORDER if outcome in outcomes), default)


def _status_outcome(fields: dict[str, object], status: int | None) -> Outcome:
    if status is None or status in _HTTP_OK:
        return Outcome.PASS
    if _is_throttled(fields, status):
        return Outcome.RATE_LIMITED
    if _quota_evidence(fields):
        return Outcome.QUOTA
    return {
        _STATUS_NOT_FOUND: Outcome.NOT_FOUND,
        **dict.fromkeys(_REFUSAL_STATUSES, Outcome.ACCESS_REFUSED),
    }.get(status, Outcome.REQUEST_FAILED)


def _is_throttled(fields: dict[str, object], status: int | None) -> bool:
    return status == _STATUS_LIMITED or (
        status == _STATUS_SERVICE_UNAVAILABLE and fields.get("source") == "musicbrainz"
    )


def _quota_evidence(fields: dict[str, object]) -> bool:
    snippet = fields.get("snippet")
    if not isinstance(snippet, str):
        return False
    return any(marker in snippet.casefold() for marker in _QUOTA_MARKERS)


def _error_result(
    fields: dict[str, object], fetchers: tuple[str, ...]
) -> tuple[Outcome, str | None]:
    error = _fields(fields.get("error"))
    error_type, message = error.get("type"), error.get("message")
    if error_type in {"BlockedError", "OpenBlockError", "RateLimitedError", "NotFoundError"}:
        outcomes = {
            "BlockedError": Outcome.BLOCKED,
            "OpenBlockError": Outcome.BLOCKED,
            "RateLimitedError": Outcome.RATE_LIMITED,
            "NotFoundError": Outcome.NOT_FOUND,
        }
        return outcomes[str(error_type)], None
    if isinstance(message, str):
        for reason in _INCOMPATIBLE_REASONS:
            if message in {f"FlareSolverr skipped: {reason}", f"TRAWL skipped: {reason}"}:
                return Outcome.INCOMPATIBLE_REQUEST, reason
        if message.startswith("required page state missing"):
            return Outcome.INCOMPLETE_PAGE, "required page state missing"
        error_name = message.partition(":")[0]
        if error_name.endswith("Timeout") or message in _REMOTE_TIMEOUT_MESSAGES | {
            "insufficient time for FlareSolverr",
            "insufficient time for TRAWL",
            "TRAWL scrape timed out",
        }:
            return Outcome.TIMEOUT, None
    if fetchers and fetchers[-1] in REMOTE_HTML_STEPS:
        service = "TRAWL" if fetchers[-1] == Escalation.TRAWL else "FlareSolverr"
        return Outcome.SERVICE_FAILURE, f"{service} did not return usable HTML"
    return Outcome.REQUEST_FAILED, None


@dataclass(frozen=True, slots=True)
class _Exchange:
    evidence: Attempt
    url: str
    final_url: str


def _exchange(number: int, fields: dict[str, object]) -> _Exchange:
    url, final_url = fields.get("url"), fields.get("final_url")
    url = url if isinstance(url, str) else ""
    final_url = final_url if isinstance(final_url, str) else ""
    fetchers, status = _fetchers(fields.get("fetchers")), _origin_status(fields)
    error = _fields(fields.get("error"))
    skipped = error.get("type") == RequestSkipped.__name__
    reason: str | None
    if skipped:
        result, reason = (
            Outcome.ACCESS_SKIPPED,
            (
                RequestSkipped.AFTER_STOP
                if error.get("message") == RequestSkipped.AFTER_STOP
                else RequestSkipped.OUTSIDE_SCOPE
            ),
        )
    else:
        result, reason = (
            (_status_outcome(fields, status), None)
            if final_url
            else _error_result(fields, fetchers)
        )
    if _is_throttled(fields, status) and status == _STATUS_SERVICE_UNAVAILABLE:
        reason = "MusicBrainz returned HTTP 503"
    method = fields.get("method")
    source = fields.get("source")
    remote = _fields(fields.get("remote"))
    if status is None:
        status = _origin_status(remote)
    session, challenge = remote.get("session"), remote.get("challenge")
    session_reused = remote.get("session_reused")
    redirects = tuple(
        redirect for item in _items(remote.get("redirect_chain")) if (redirect := safe_url(item))
    )
    evidence = Attempt(
        number=number,
        source=source if isinstance(source, str) else "",
        method=method if isinstance(method, str) and method in _ALLOWED_METHODS else None,
        url=safe_url(url),
        final_url=safe_url(final_url),
        origin_status=status,
        fetchers=fetchers,
        responding_transport=fetchers[-1] if final_url and fetchers else None,
        attempts=_int(fields.get("attempts")) or 0,
        duration_ms=_int(fields.get("duration_ms")),
        result=result,
        reason=reason,
        tier=_int(remote.get("tier")),
        session=session if isinstance(session, str) else None,
        session_reused=session_reused if isinstance(session_reused, bool) else None,
        challenge=challenge if isinstance(challenge, str) else None,
        blocked_evidence=remote.get("blocked_evidence") is True,
        redirect_chain=redirects,
    )
    return _Exchange(evidence, url, final_url)


def _most_specific(
    check: RequestCheck, checks: Sequence[RequestCheck], exchange: _Exchange
) -> bool:
    """Name an exchange only for the longest declared check that matches it.

    An adapter may fetch a subresource under the same path prefix as the
    entity page (Discogs reads ``/releases`` next to the artist and label
    profiles). The longer declaration owns that exchange, so the entity
    check can still name the single fact-producing request.
    """
    return not any(
        other is not check
        and len(other.url_prefix) > len(check.url_prefix)
        and other.method == check.method
        and matches_prefix(exchange.url, other.url_prefix)
        for other in checks
    )


def _matching_exchanges(
    check: RequestCheck, exchanges: Sequence[_Exchange], checks: Sequence[RequestCheck]
) -> list[_Exchange]:
    matched = [
        exchange
        for exchange in exchanges
        if exchange.evidence.method == check.method
        and matches_prefix(exchange.url, check.url_prefix)
        and _most_specific(check, checks, exchange)
    ]
    if check.occurrence is not None:
        matched = matched[check.occurrence - 1 : check.occurrence]
    if check.final_url_prefix is None:
        return matched
    return [
        exchange
        for exchange in matched
        if exchange.evidence.result is not Outcome.PASS
        or matches_prefix(exchange.final_url, check.final_url_prefix)
    ]


def _acceptable(check: RequestCheck, mode: MatrixMode, attempt: Attempt) -> bool:
    if attempt.result is not Outcome.PASS or attempt.responding_transport is None:
        return False
    if check.role == "api" or mode is MatrixMode.NATIVE_HTTP:
        return attempt.responding_transport == Escalation.HTTPX
    if mode is MatrixMode.TRAWL:
        return attempt.responding_transport == Escalation.TRAWL
    if mode is MatrixMode.REMOTE_HTML:
        return attempt.responding_transport in REMOTE_HTML_STEPS
    return True


def _check_request(
    check: RequestCheck,
    mode: MatrixMode,
    exchanges: Sequence[_Exchange],
    checks: Sequence[RequestCheck],
) -> RequestResult:
    matched = [exchange.evidence for exchange in _matching_exchanges(check, exchanges, checks)]
    outcomes = {attempt.result for attempt in matched}
    fetched = (
        Outcome.PASS if Outcome.PASS in outcomes else _precedence(outcomes, Outcome.NOT_OBSERVED)
    )
    if any(_acceptable(check, mode, attempt) for attempt in matched):
        result = Outcome.PASS
    elif Outcome.PASS in outcomes:
        result = Outcome.TRANSPORT_UNCONFIRMED
    else:
        result = _precedence(outcomes, Outcome.NOT_OBSERVED)
    return RequestResult(
        check.method,
        check.role,
        report_url(check.url_prefix),
        report_url(check.final_url_prefix) if check.final_url_prefix else None,
        check.occurrence,
        tuple(attempt.number for attempt in matched),
        fetched,
        result,
    )


def _walk_fact(
    node: object,
    path: Sequence[str],
    provenance: list[object] | None = None,
) -> Iterator[tuple[object, list[object]]]:
    if path and path[0] == "*":
        for item in _items(node):
            yield from _walk_fact(item, path[1:], provenance)
        return
    fields = _fields(node)
    if "sources" in fields:
        provenance = _items(fields["sources"])
    if path:
        yield from _walk_fact(fields.get(path[0]), path[1:], provenance)
    elif provenance:
        yield fields.get("value", node), provenance


def _value_matches(value: object, expected: ExpectedFact) -> bool:
    if expected.match == "contains":
        return (
            isinstance(value, str) and isinstance(expected.value, str) and expected.value in value
        )
    return type(value) is type(expected.value) and value == expected.value


def _identity(case: Case, dossier: Dossier) -> Outcome:
    if not dossier.found:
        return Outcome.NOT_OBSERVED
    identity = _fields(dossier.identity.model_dump(mode="json"))
    expected = case.identity
    identifiers = {
        (identifier.kind.value, identifier.value) for identifier in dossier.identity.external_ids
    }
    names = {"name": expected.name, "artist": expected.artist, "title": expected.title}
    if dossier.identity.kind != case.kind or any(
        value is not None and _fields(identity.get(field)).get("value") != value
        for field, value in names.items()
    ):
        return Outcome.RECORD_MISMATCH
    if not expected.ids.items() <= identifiers:
        return Outcome.RECORD_MISMATCH
    return Outcome.PASS


def _provenance_urls(case: Case, dossier: Dossier) -> tuple[Outcome, set[str]]:
    body = dossier.model_dump(mode="json", exclude={"query", "errors", "generated_at"})
    matches = [
        source
        for value, provenance in _walk_fact(body, case.fact.path.split("."))
        if _value_matches(value, case.fact)
        for source in provenance
    ]
    urls = {
        url
        for source in matches
        if (fields := _fields(source)).get("source") == case.source
        and isinstance(url := fields.get("url"), str)
        and matches_prefix(url, case.fact.url_prefix)
    }
    if urls:
        return Outcome.PASS, urls
    return (Outcome.PROVENANCE_MISMATCH if matches else Outcome.FACT_MISSING), urls


def _fact_attempts(
    case: Case,
    mode: MatrixMode,
    urls: Collection[str],
    exchanges: Sequence[_Exchange],
) -> tuple[int, ...]:
    if not urls:
        return ()
    exact = {report_url(url) for url in urls}
    checks = [check for check in case.request if check.used_by_fact] or case.request
    matches = [
        exchange
        for check in checks
        for exchange in _matching_exchanges(check, exchanges, case.request)
        if _acceptable(check, mode, exchange.evidence)
        and (report_url(exchange.final_url) in exact or report_url(exchange.url) in exact)
    ]
    if matches and len({exchange.evidence.responding_transport for exchange in matches}) == 1:
        return tuple(sorted({exchange.evidence.number for exchange in matches}))
    if matches:
        return ()

    # An API or form submission can publish a canonical page URL as provenance.
    # A declared producer may bridge that difference. Several exchanges of one
    # producer still name a single route when they share one transport (the
    # NTS episode reads all publish broadcast relations); candidates spanning
    # several producers stay unconfirmed.
    producers = {
        number: [
            exchange
            for exchange in _matching_exchanges(check, exchanges, case.request)
            if _acceptable(check, mode, exchange.evidence)
        ]
        for number, check in enumerate(case.request)
        if check.used_by_fact and (check.role == "api" or check.method == "POST")
    }
    matched = [found for found in producers.values() if found]
    if len(matched) == 1:
        transports = {exchange.evidence.responding_transport for exchange in matched[0]}
        if len(transports) == 1:
            return tuple(sorted({exchange.evidence.number for exchange in matched[0]}))
    return ()


def _adapter_result(error: AdapterError) -> Outcome:
    reason = error.reason.lower()
    if any(marker in reason for marker in _QUOTA_MARKERS):
        return Outcome.QUOTA
    category = reason.partition(":")[0]
    if category in {"validationerror", "jsondecodeerror"}:
        return Outcome.PARSE_FAILED
    if error.source == "wikipedia" and category in _WIKIMEDIA_ERROR_CODES:
        return _WIKIMEDIA_ERROR_CODES[category]
    if error.kind == "skipped" and reason.startswith("search needs sources.discogs.token"):
        return Outcome.MISSING_KEY
    return {
        "blocked": Outcome.BLOCKED,
        "no_match": Outcome.RECORD_MISMATCH,
        "not_found": Outcome.NOT_FOUND,
        "rate_limited": Outcome.RATE_LIMITED,
        "timeout": Outcome.TIMEOUT,
        "skipped": Outcome.ACCESS_SKIPPED,
        "unsupported": Outcome.ACCESS_SKIPPED,
    }.get(error.kind, Outcome.REQUEST_FAILED)


def _parse_result(
    events: Sequence[_Event],
    fact: Outcome,
    outcomes: Collection[Outcome],
) -> Outcome:
    if fact is Outcome.PASS:
        return Outcome.PASS
    if Outcome.PARSE_FAILED in outcomes or any(
        event.name == TraceEvent.PARSE_UNRECOGNIZED for event in events
    ):
        return Outcome.PARSE_FAILED
    parsed = any(
        event.fields.get("candidate") is not None
        or any(_int(count) for count in _fields(event.fields.get("facts")).values())
        for event in events
        if event.name == TraceEvent.ADAPTER_END
    )
    if parsed:
        return Outcome.PASS
    return Outcome.NOT_OBSERVED


def _route_result(outcomes: set[Outcome]) -> Outcome:
    return (
        Outcome.PASS if outcomes == {Outcome.PASS} else _precedence(outcomes, Outcome.NOT_OBSERVED)
    )


def _stop_reason(event: _Event) -> Outcome | None:
    status = _origin_status(event.fields)
    if _is_throttled(event.fields, status):
        return Outcome.RATE_LIMITED
    if _quota_evidence(event.fields):
        return Outcome.QUOTA
    error = _fields(event.fields.get("error")).get("type")
    if error == "RateLimitedError":
        return Outcome.RATE_LIMITED
    if event.name == TraceEvent.HTTP_CHALLENGE or error in {"BlockedError", "OpenBlockError"}:
        return Outcome.BLOCKED
    if status in _REFUSAL_STATUSES:
        return Outcome.ACCESS_REFUSED
    return None


@dataclass(frozen=True, slots=True)
class _Observation:
    events: Sequence[_Event]
    dossier: Dossier
    duration_ms: int


def _unavailable_seeds(
    case: Case, exchanges: Sequence[_Exchange], errors: set[tuple[Outcome, str]]
) -> str | None:
    if any(
        exchange.evidence.source == case.source
        and exchange.evidence.result is not Outcome.ACCESS_SKIPPED
        for exchange in exchanges
    ):
        return None
    unavailable = {
        exchange.evidence.source
        for exchange in exchanges
        if exchange.evidence.result is Outcome.ACCESS_SKIPPED
    }
    unavailable.update(
        name
        for outcome, name in errors
        if outcome not in {Outcome.NOT_FOUND, Outcome.RECORD_MISMATCH}
    )
    seeds = [name for name in case.include if name in unavailable]
    return f"seed unavailable from {', '.join(seeds)}" if seeds else None


def _evaluate(case: Case, mode: MatrixMode, run: _Observation, source: SourceInfo) -> LookupRow:
    sources = {case.source, *case.include}
    events = [event for event in run.events if event.fields.get("source") in sources]
    all_exchanges = [
        _exchange(number, event.fields)
        for number, event in enumerate(
            (event for event in events if event.name == TraceEvent.HTTP_REQUEST), 1
        )
    ]
    target_events = [event for event in events if event.fields.get("source") == case.source]
    target_exchanges = [
        exchange for exchange in all_exchanges if exchange.evidence.source == case.source
    ]
    checks = tuple(
        _check_request(check, mode, target_exchanges, case.request) for check in case.request
    )

    identity = _identity(case, run.dossier)
    extracted_fact, urls = _provenance_urls(case, run.dossier)
    fact = extracted_fact
    fact_attempts = _fact_attempts(case, mode, urls, target_exchanges)
    errors = {(_adapter_result(error), error.source) for error in run.dossier.errors}
    target_errors = {outcome for outcome, name in errors if name == case.source}
    fetch = _route_result({check.fetch for check in checks})
    transport = _route_result({check.result for check in checks})
    if (
        source.access.api
        and not source.access.html_transports
        and any(
            fetcher != Escalation.HTTPX
            for exchange in target_exchanges
            for fetcher in exchange.evidence.fetchers
        )
    ):
        transport = Outcome.TRANSPORT_UNCONFIRMED
    if fetch is Outcome.NOT_OBSERVED:
        fetch = _precedence(
            target_errors & {Outcome.TIMEOUT, Outcome.RATE_LIMITED, Outcome.BLOCKED},
            fetch,
        )
    parse = _parse_result(target_events, fact, target_errors)
    if fact is Outcome.PASS and (identity is not Outcome.PASS or not fact_attempts):
        fact = (
            Outcome.RECORD_MISMATCH
            if identity is not Outcome.PASS
            else Outcome.TRANSPORT_UNCONFIRMED
        )

    outcomes = {fetch, parse, fact, identity, transport}
    seed_reason = _unavailable_seeds(case, all_exchanges, errors)
    if outcomes != {Outcome.PASS}:
        outcomes.update(
            outcome
            for outcome, name in errors
            if name in sources and (name == case.source or seed_reason is None)
        )
        if seed_reason:
            outcomes.add(Outcome.SEED_UNAVAILABLE)
        if any(exchange.evidence.result is Outcome.ACCESS_SKIPPED for exchange in target_exchanges):
            outcomes.add(Outcome.ACCESS_SKIPPED)
    outcomes.update(
        outcome
        for event in (target_events if seed_reason else events)
        if (outcome := _stop_reason(event))
    )
    result = _precedence(
        outcomes, Outcome.PASS if outcomes == {Outcome.PASS} else Outcome.NOT_OBSERVED
    )
    attempts = tuple(exchange.evidence for exchange in all_exchanges)
    reason = next(
        (attempt.reason for attempt in attempts if attempt.result is result and attempt.reason),
        seed_reason if result is Outcome.SEED_UNAVAILABLE else _RESULT_REASONS.get(result),
    )
    return LookupRow(
        case_id=case.id,
        source=case.source,
        kind=case.kind,
        form=case.form,
        mode=mode,
        result=result,
        reason=reason,
        duration_ms=run.duration_ms,
        attempts=attempts,
        request_checks=checks,
        fetch=fetch,
        parse=parse,
        extracted_fact=extracted_fact,
        fact=fact,
        identity=identity,
        transport=transport,
        fact_attempts=fact_attempts,
        flaresolverr_calls=sum(
            attempt.fetchers.count(Escalation.FLARESOLVERR) for attempt in attempts
        ),
        trawl_calls=sum(attempt.fetchers.count(Escalation.TRAWL) for attempt in attempts),
    )


def _skip(
    case: Case,
    mode: MatrixMode,
    registry: dict[str, SourceInfo],
    halted: dict[str, Outcome],
    *,
    force_live: bool = False,
) -> LookupRow | None:
    result, reason = Outcome.ACCESS_SKIPPED, None
    if case.live_skip is not None and not force_live:
        reason = case.live_skip
    for name in (case.source, *case.include):
        if reason is not None:
            break
        source = registry[name]
        if name in halted:
            result = Outcome.ACCESS_SKIPPED if name == case.source else Outcome.SEED_UNAVAILABLE
            stopped = name if name == case.source else f"seed {name}"
            reason = f"{stopped} stopped after {halted[name]}"
        elif source.status.state is SourceState.MISSING_CREDENTIAL:
            result = Outcome.MISSING_KEY
            requirements = ", ".join(requirement.setting for requirement in source.requires)
            reason = (
                f"{name} requires {requirements}"
                if requirements
                else f"{name} requires credentials"
            )
        elif not source.status.ready:
            reason = f"{name} is {source.status.state}"
    if reason is None:
        return None
    return LookupRow(case.id, case.source, case.kind, case.form, mode, result, reason)


def _by_source(cases: Sequence[Case]) -> list[list[Case]]:
    """Group cases by target source in first-appearance order."""
    groups: dict[str, list[Case]] = {}
    for case in cases:
        groups.setdefault(case.source, []).append(case)
    return list(groups.values())


@dataclass(slots=True)
class _MatrixRun:
    """State of one mode while its cases run sequentially."""

    mode: MatrixMode
    client: Deadwax
    registry: dict[str, SourceInfo]
    halted: dict[str, Outcome]
    pacer: _Pacer | None
    force_live: bool

    async def lookup(self, case: Case) -> LookupRow:
        if skipped := _skip(
            case,
            self.mode,
            self.registry,
            self.halted,
            force_live=self.force_live,
        ):
            return skipped
        if self.pacer is not None:
            await self.pacer.wait(case.source)
        names = {case.source, *case.include}
        stopped = set(self.halted)
        started = time.monotonic()
        with _collect_trace(self.halted) as events:
            dossier = await self.client.lookup(parse_query(case.query, case.kind), include=names)
        run = _Observation(events, dossier, round((time.monotonic() - started) * 1000))
        row = _evaluate(case, self.mode, run, self.registry[case.source])
        self._halt(names, dossier.errors)
        if self.pacer is not None:
            self.pacer.mark(names)
            newly_halted = set(self.halted) - stopped
            if any(self.halted[name] in _COOLDOWN_OUTCOMES for name in newly_halted):
                await self.pacer.cool()
        return row

    def _halt(self, names: Collection[str], errors: Sequence[AdapterError]) -> None:
        for error in errors:
            if error.source in names and (result := _adapter_result(error)) in {
                Outcome.RATE_LIMITED,
                Outcome.QUOTA,
                Outcome.ACCESS_REFUSED,
            }:
                self.halted.setdefault(error.source, result)


async def run_lookup_matrix(  # noqa: PLR0913 -- filters and injectable HTTP transport
    corpus: Corpus,
    config: LookupConfig,
    modes: Sequence[MatrixMode] = tuple(MatrixMode),
    *,
    case_ids: Collection[str] = (),
    sources: Collection[str] = (),
    transport: httpx.AsyncBaseTransport | None = None,
    force_live: bool = False,
    sleep: Sleep | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> list[LookupRow]:
    """Run selected cases sequentially, one source at a time, with optional pacing."""
    rows: list[LookupRow] = []
    halted: dict[str, Outcome] = {}
    pacer = _Pacer(sleep, clock) if sleep is not None else None
    cases = [
        case
        for case in corpus.case
        if (not case_ids or case.id in case_ids) and (not sources or case.source in sources)
    ]
    groups = _by_source(cases)
    for mode in modes:
        effective = configure_mode(config, mode)
        registry = {source.source: source for source in describe_sources(effective)}
        async with Deadwax(effective, transport=transport) as client:
            run = _MatrixRun(mode, client, registry, halted, pacer, force_live)
            for group in groups:
                rows.extend([await run.lookup(case) for case in group])
    return rows


def add_lookup_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the opt-in lookup matrix command."""
    parser = subparsers.add_parser(
        "lookup-matrix", help="verify lookup facts and transport evidence"
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument(
        "--check", action="store_true", help="validate corpus coverage offline (default)"
    )
    action.add_argument(
        "--live", action="store_true", help="permit a live run against corpus sources"
    )
    parser.add_argument(
        "--force-live",
        action="store_true",
        help="run scenarios marked live_skip; requires --live and still honors stop rules",
    )
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS, help="scenario corpus TOML")
    parser.add_argument("--config", type=Path, help="ordinary Deadwax configuration TOML")
    remote = parser.add_mutually_exclusive_group()
    remote.add_argument("--flaresolverr-url", help="select the FlareSolverr API endpoint")
    remote.add_argument("--trawl-url", help="select the native TRAWL API endpoint")
    parser.add_argument(
        "--case", action="append", default=[], help="scenario ID to run (repeatable)"
    )
    parser.add_argument("--source", action="append", default=[], help="adapter to run (repeatable)")
    parser.add_argument(
        "--mode",
        action="append",
        choices=tuple(MatrixMode),
        default=[],
        help="mode to run (repeatable)",
    )
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    parser.add_argument("--json", type=Path, metavar="PATH", help="also write JSON to PATH")
    parser.add_argument("--markdown", type=Path, metavar="PATH", help="also write Markdown to PATH")


def _registry_report(registry: Sequence[SourceInfo]) -> list[dict[str, object]]:
    return [
        {
            "source": source.source,
            "kinds": source.kinds,
            "state": source.status.state,
            "default": source.default,
            "requires": [requirement.setting for requirement in source.requires],
        }
        for source in registry
    ]


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def _attempt_lines(rows: Sequence[LookupRow]) -> list[str]:
    attempts = [(row, attempt) for row in rows for attempt in row.attempts]
    if not attempts:
        return []
    lines = [
        "## Attempts",
        "",
        "| Scenario | Mode | # | Source | Method | Tier | Final URL | Status "
        "| Session | Reused | Challenge | Transport | Result |",
        "| --- | --- | ---: | --- | --- | ---: | --- | ---: | --- | --- | --- | --- | --- |",
    ]
    for row, attempt in attempts:
        details = (
            row.case_id,
            row.mode,
            attempt.number,
            attempt.source,
            attempt.method or "",
            attempt.tier if attempt.tier is not None else "",
            attempt.final_url or "",
            attempt.origin_status if attempt.origin_status is not None else "",
            attempt.session or "",
            attempt.session_reused if attempt.session_reused is not None else "",
            attempt.challenge or "",
            attempt.responding_transport or "",
            attempt.result,
        )
        lines.append(f"| {' | '.join(_cell(value) for value in details)} |")
    lines.append("")
    return lines


def _markdown(corpus: Corpus, registry: Sequence[SourceInfo], rows: Sequence[LookupRow]) -> str:
    lines = [
        "# Lookup matrix",
        "",
        f"{len(registry)} adapters, {len(corpus.case)} scenarios, "
        f"{len(corpus.skip)} unavailable operations.",
        "",
    ]
    if rows:
        lines += [
            "| Scenario | Source | Mode | Result | Fetch | Parse | Fact "
            "| Transport | ms | Reason |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        for row in rows:
            transports = sorted(
                {
                    attempt.responding_transport
                    for attempt in row.attempts
                    if attempt.source == row.source and attempt.responding_transport is not None
                }
            )
            columns = (
                row.case_id,
                row.source,
                row.mode,
                row.result,
                row.fetch,
                row.parse,
                row.fact,
                ", ".join(transports),
                row.duration_ms,
                row.reason or "",
            )
            lines.append(f"| {' | '.join(_cell(value) for value in columns)} |")
        lines.append("")
        lines += _attempt_lines(rows)
    elif fixture_only := [case for case in corpus.case if case.live_skip is not None]:
        lines += [
            "## Fixture-only scenarios",
            "",
            "| Scenario | Source | Reason |",
            "| --- | --- | --- |",
        ]
        for case in fixture_only:
            fixture = (case.id, case.source, case.live_skip)
            lines.append(f"| {' | '.join(_cell(value) for value in fixture)} |")
        lines.append("")
    if corpus.skip:
        lines += [
            "## Unavailable operations",
            "",
            "| Source | Kind | Operation | Reason |",
            "| --- | --- | --- | --- |",
        ]
        for skip in corpus.skip:
            unavailable = (skip.source, skip.kind, skip.form, skip.reason)
            lines.append(f"| {' | '.join(_cell(value) for value in unavailable)} |")
    return "\n".join(lines) + "\n"


def _load_matrix_config(args: argparse.Namespace) -> LookupConfig:
    from deadwax.cli.settings import load_settings  # noqa: PLC0415 -- optional cli extra

    if args.trawl_url:
        return load_settings(
            args.config,
            http={"browser_backend": "trawl", "trawl_url": args.trawl_url},
        ).lookup_config()
    if args.flaresolverr_url:
        return load_settings(
            args.config,
            http={"browser_backend": "flaresolverr", "flaresolverr_url": args.flaresolverr_url},
        ).lookup_config()
    return load_settings(args.config).lookup_config()


async def lookup_command(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    """Validate the corpus or execute a live matrix with an explicit opt-in."""
    if args.force_live and not args.live:
        parser.error("--force-live requires --live")
    try:
        corpus = load_corpus(args.corpus)
        config = _load_matrix_config(args)
        registry = describe_sources(config)
    except OSError, ValueError, DeadwaxError:
        parser.error("could not load the corpus or Deadwax settings")
    try:
        validate_coverage(corpus, registry)
    except ValueError as error:
        parser.error(str(error))
    if set(args.case) - {case.id for case in corpus.case}:
        parser.error("unknown scenario ID")
    if set(args.source) - {source.source for source in registry}:
        parser.error("unknown source")
    modes = tuple(MatrixMode(mode) for mode in args.mode) or tuple(MatrixMode)
    rows = (
        await run_lookup_matrix(
            corpus,
            config,
            modes,
            case_ids=args.case,
            sources=args.source,
            force_live=args.force_live,
            sleep=asyncio.sleep,
        )
        if args.live
        else []
    )
    report = {
        "generated_at": datetime.now(UTC).isoformat(),
        "live": args.live,
        "force_live": args.force_live,
        "registry": _registry_report(registry),
        "scenario_count": len(corpus.case),
        "scenarios": [
            case.model_dump(mode="json", include={"id", "source", "kind", "form", "live_skip"})
            for case in corpus.case
        ],
        "unavailable": [skip.model_dump(mode="json") for skip in corpus.skip],
        "rows": [asdict(row) for row in rows],
    }
    markdown = _markdown(corpus, registry, rows)
    encoded = json.dumps(report, indent=2, allow_nan=False) + "\n"
    if args.json is not None:
        args.json.write_text(encoded, encoding="utf-8")
    if args.markdown is not None:
        args.markdown.write_text(markdown, encoding="utf-8")
    sys.stdout.write(encoded if args.format == "json" else markdown)
