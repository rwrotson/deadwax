import asyncio
import contextlib
import hashlib
import json
import logging
import time
from collections.abc import Awaitable, Callable, Collection, Sequence
from datetime import UTC, datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from deadwax.core.adapter import (
    Adapter,
    BoundLookup,
    Capability,
    LookupContext,
    Pass,
    SourceGroup,
    SourceState,
)
from deadwax.core.deadline import adapter_deadline
from deadwax.core.errors import (
    BlockedError,
    ConfigurationError,
    InvalidQueryError,
    NotFoundError,
    RateLimitedError,
    SourceError,
)
from deadwax.core.events import TraceEvent, trace, trace_scope
from deadwax.core.merge import merge
from deadwax.core.models import AdapterError, Dossier, ErrorKind, Partial, RecordIdentity
from deadwax.core.query import Query, with_kind
from deadwax.core.request import Request

# Source of errors about the lookup as a whole rather than one adapter.
LOOKUP_SOURCE = "deadwax"

logger = logging.getLogger(__name__)

_ERROR_KINDS: tuple[tuple[type[SourceError], ErrorKind], ...] = (
    (BlockedError, ErrorKind.BLOCKED),
    (RateLimitedError, ErrorKind.RATE_LIMITED),
    (NotFoundError, ErrorKind.NOT_FOUND),
)


def _now() -> datetime:
    return datetime.now(UTC)


def _milliseconds(start: float) -> int:
    return round((time.monotonic() - start) * 1000)


def _fingerprint(value: Request | LookupContext) -> str:
    data = value.model_dump(mode="json")
    if value.facets is not None:
        data["facets"] = sorted(value.facets)
    encoded = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


type _CheckpointOutcome = Literal["ok", "absent", "failed"]


def _checkpoint_outcome(partial: Partial) -> _CheckpointOutcome:
    if not partial.errors:
        return "ok"
    if all(error.kind in {ErrorKind.NOT_FOUND, ErrorKind.NO_MATCH} for error in partial.errors):
        return "absent"
    return "failed"


class AdapterCheckpoint(BaseModel):
    """Replayable output of one completed adapter call."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1]
    deadwax_version: str
    request_key: str
    sources: tuple[str, ...]
    pass_: Pass | Literal["resolve"]
    source: str
    context_key: str
    outcome: _CheckpointOutcome
    partial: Partial

    @model_validator(mode="after")
    def _check_partial(self) -> Self:
        if self.source not in self.sources or self.partial.source != self.source:
            raise ValueError("checkpoint source does not match the adapter result")
        if self.outcome != _checkpoint_outcome(self.partial):
            raise ValueError("checkpoint outcome does not match the adapter result")
        return self


class CheckpointReplay:
    """State for checkpoint validation and publication during one lookup."""

    def __init__(
        self,
        request: Request,
        version: str,
        resume: Collection[AdapterCheckpoint],
        callback: Callable[[AdapterCheckpoint], None] | None,
    ) -> None:
        self._request_key = _fingerprint(request)
        self._version = version
        self._resume = resume
        self._callback = callback
        self._sources: tuple[str, ...] = ()
        self._entries: dict[tuple[Pass | Literal["resolve"], str, str], AdapterCheckpoint] = {}

    def bind(self, sources: Collection[str]) -> None:
        """Validate saved entries against the selected sources before any adapter runs."""
        self._sources = tuple(sorted(sources))
        for supplied in self._resume:
            try:
                entry = AdapterCheckpoint.model_validate(supplied.model_dump(mode="json"))
            except ValidationError:
                raise InvalidQueryError("invalid adapter checkpoint") from None
            if (
                entry.deadwax_version != self._version
                or entry.request_key != self._request_key
                or entry.sources != self._sources
            ):
                raise InvalidQueryError(
                    "checkpoint belongs to a different deadwax version, request, or source set"
                )
            key = (entry.pass_, entry.source, entry.context_key)
            if key in self._entries:
                raise InvalidQueryError("duplicate adapter checkpoint")
            self._entries[key] = entry

    def get(
        self, pass_: Pass | Literal["resolve"], source: str, context_key: str
    ) -> Partial | None:
        """Return a terminal result that was produced with the same input."""
        entry = self._entries.get((pass_, source, context_key))
        return entry.partial if entry is not None and entry.outcome != "failed" else None

    def emit(self, pass_: Pass | Literal["resolve"], context_key: str, partial: Partial) -> None:
        """Publish a copy of the adapter output outside the adapter's concurrency slot."""
        if self._callback is not None:
            self._callback(
                AdapterCheckpoint(
                    schema_version=1,
                    deadwax_version=self._version,
                    request_key=self._request_key,
                    sources=self._sources,
                    pass_=pass_,
                    source=partial.source,
                    context_key=context_key,
                    outcome=_checkpoint_outcome(partial),
                    partial=partial.model_copy(deep=True),
                ),
            )


def _outcome(partial: Partial) -> dict[str, object]:
    """Describe an adapter's result for the `adapter.end` event."""
    candidate = partial.candidate
    return {
        "outcome": "error" if partial.errors else "ok",
        "errors": [
            error.model_dump(mode="json", exclude={"source", "access"}) for error in partial.errors
        ],
        "candidate": None if candidate is None else candidate.model_dump(mode="json"),
        "facts": {
            "tags": len(partial.tags),
            "credits": len(partial.credits),
            "texts": len(partial.texts),
            "relations": len(partial.relations),
            "metrics": len(partial.metrics),
            "links": len(partial.links),
            "artwork": len(partial.artwork),
        },
    }


async def _call(
    adapter: Adapter,
    lookup: BoundLookup,
    context: LookupContext,
    seconds: float,
    slots: asyncio.Semaphore | None,
) -> Partial:
    """Run one adapter; every failure except cancellation becomes an error in its partial.

    The timeout starts once the adapter has a slot, so waiting for one costs it nothing.
    """
    queued = time.monotonic()
    with trace_scope(source=adapter.name):
        async with slots or contextlib.nullcontext():
            started = time.monotonic()
            partial = await _timed(adapter, lookup, context, seconds)
        trace(
            logger,
            TraceEvent.ADAPTER_END,
            duration_ms=_milliseconds(started),
            slot_wait_ms=round((started - queued) * 1000),
            **_outcome(partial),
        )
        return partial


async def _timed(
    adapter: Adapter,
    lookup: BoundLookup,
    context: LookupContext,
    seconds: float,
) -> Partial:
    result = await run_source(adapter.name, lambda: lookup(context), seconds)
    if isinstance(result, AdapterError):
        return Partial(source=adapter.name, errors=[result])
    return result


async def run_source[T](
    source: str,
    call: Callable[[], Awaitable[T]],
    seconds: float,
) -> T | AdapterError:
    """Run one source operation within its deadline and capture source diagnostics."""
    try:
        async with adapter_deadline(seconds):
            return await call()
    except TimeoutError:
        return AdapterError(
            source=source, kind=ErrorKind.TIMEOUT, reason=f"no answer within {seconds:g} s"
        )
    except SourceError as error:
        return adapter_error(source, error)
    except Exception as error:
        logger.warning("%s failed", source, exc_info=True)
        return adapter_error(source, error)


def adapter_error(source: str, error: Exception) -> AdapterError:
    """Describe the failure of a source or of one of its requests."""
    if isinstance(error, SourceError):
        kind = next((k for cls, k in _ERROR_KINDS if isinstance(error, cls)), ErrorKind.FAILED)
        return AdapterError(
            source=source,
            kind=kind,
            reason=str(error),
            url=error.url,
            status=error.status,
            retry_at=error.retry_at if isinstance(error, RateLimitedError) else None,
        )
    if isinstance(error, TimeoutError):
        return AdapterError(source=source, kind=ErrorKind.TIMEOUT, reason=str(error))
    return AdapterError(
        source=source, kind=ErrorKind.FAILED, reason=f"{type(error).__name__}: {error}"
    )


class LookupOptions(BaseModel):
    """Which adapters run and how long each may take."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    adapter_timeout: float = Field(default=30.0, gt=0, description="Seconds per adapter")
    adapter_timeouts: dict[str, float] = Field(
        default_factory=dict,
        description="Per-adapter overrides of the timeout",
    )
    include: frozenset[str] | None = Field(
        default=None,
        description="Source and group names to run; all when unset",
    )
    exclude: frozenset[str] = Field(
        default=frozenset(),
        description="Source and group names not to run",
    )
    concurrency: int | None = Field(
        default=None,
        ge=1,
        description="Adapters run at once; unlimited when unset",
    )
    facets: frozenset[Capability] | None = Field(
        default=None,
        description="Kinds of facts wanted; adapters contributing none of them do not run",
    )
    artwork_min_size: int | None = Field(
        default=None,
        ge=1,
        description="Smallest image size wanted; adapters pick a rendition that reaches it",
    )

    def timeout_for(self, source: str) -> float:
        """Return the timeout of one adapter."""
        return self.adapter_timeouts.get(source, self.adapter_timeout)


def expand_names(names: Collection[str], adapters: Sequence[Adapter]) -> frozenset[str]:
    """Turn source, group, and all names into the adapters they denote."""
    sources = [adapter.name for adapter in adapters]
    groups = [*[group.value for group in SourceGroup], "all"]
    unknown = sorted(set(names) - {*sources, *groups})
    if unknown:
        raise ConfigurationError(
            f"unknown sources: {', '.join(unknown)}; "
            f"known: {', '.join(sources)}; groups: {', '.join(groups)}",
        )
    if "all" in names:
        return frozenset(sources)
    return frozenset(
        adapter.name for adapter in adapters if {adapter.name, adapter.group.value} & set(names)
    )


def _needed(adapter: Adapter, query: Query, facets: frozenset[Capability] | None) -> bool:
    """Whether an adapter contributes a wanted facet, finds identifiers, or reads the query URL."""
    if facets is None or adapter.pass_ is Pass.IDENTITY:
        return True
    if query.url is not None and adapter.resolves(query):
        return True
    return bool(adapter.capabilities & (facets - {Capability.IDENTITY}))


def _select(
    adapters: Sequence[Adapter],
    options: LookupOptions,
    query: Query,
) -> tuple[list[Adapter], list[AdapterError], list[str]]:
    include = expand_names(options.include, adapters) if options.include is not None else None
    exclude = expand_names(options.exclude, adapters)

    ready: list[Adapter] = []
    skipped: list[AdapterError] = []
    unsupported: list[str] = []
    selected: list[str] = []
    supporting = 0
    for adapter in adapters:
        if adapter.name in exclude or (include is not None and adapter.name not in include):
            continue
        if query.kind is not None and not adapter.lookups.supports(query.kind):
            unsupported.append(adapter.name)
            continue
        supporting += 1
        if not _needed(adapter, query, options.facets):
            continue
        selected.append(adapter.name)
        status = adapter.status()
        if status.state is SourceState.READY:
            ready.append(adapter)
        elif status.state is not SourceState.DISABLED:
            reason = status.detail or status.state.value
            skipped.append(AdapterError(source=adapter.name, kind=ErrorKind.SKIPPED, reason=reason))

    trace(
        logger,
        TraceEvent.LOOKUP_SELECTED,
        include=None if options.include is None else sorted(options.include),
        exclude=sorted(options.exclude),
        facets=None if options.facets is None else sorted(options.facets),
        ready=[adapter.name for adapter in ready],
        skipped={error.source: error.reason for error in skipped},
        unsupported=unsupported,
        not_selected=sorted(
            adapter.name
            for adapter in adapters
            if adapter not in ready
            and adapter.name not in {*unsupported, *(e.source for e in skipped)}
        ),
    )
    if unsupported and not supporting:
        skipped.append(
            AdapterError(
                source=LOOKUP_SOURCE,
                kind=ErrorKind.UNSUPPORTED,
                reason=f"no selected source looks up a record of kind {query.kind}",
            ),
        )
    return ready, skipped, selected


def _describe_identity(context: LookupContext) -> dict[str, object]:
    """Summarize the identity a pass starts from for the `pass.start` event."""
    identity = context.identity
    described: dict[str, object] = {"kind": identity.kind}
    if isinstance(identity, RecordIdentity):
        described |= {
            "artist": None if identity.artist is None else identity.artist.value,
            "title": None if identity.title is None else identity.title.value,
            "version": identity.version.model_dump(mode="json"),
        }
    else:
        described["name"] = None if identity.name is None else identity.name.value
    return described | {"external_ids": len(identity.external_ids)}


class _Run:
    def __init__(
        self,
        query: Query,
        options: LookupOptions,
        now: Callable[[], datetime],
        checkpoint: CheckpointReplay | None,
    ) -> None:
        self.query = query
        self.options = options
        self.now = now
        self.partials: list[Partial] = []
        self.slots = asyncio.Semaphore(options.concurrency) if options.concurrency else None
        self.checkpoint = checkpoint

    def context(self) -> LookupContext:
        with trace_scope(stage="context"):
            dossier = merge(self.query, self.partials, generated_at=self.now())
        return LookupContext(
            query=with_kind(self.query, dossier.identity.kind),
            identity=dossier.identity,
            links=dossier.links,
            review_links=dossier.review_links,
            facets=self.options.facets,
            artwork_min_size=self.options.artwork_min_size,
        )

    async def run(self, adapters: Sequence[Adapter], pass_: Pass | Literal["resolve"]) -> None:
        if not adapters:
            return
        with trace_scope(**{"pass": pass_}):
            await self._run(adapters, pass_)

    async def _run(self, adapters: Sequence[Adapter], pass_: Pass | Literal["resolve"]) -> None:
        context = self.context()
        lookups = [(adapter, adapter.lookups.bind(context.query)) for adapter in adapters]
        runnable = [(adapter, lookup) for adapter, lookup in lookups if lookup is not None]
        trace(
            logger,
            TraceEvent.PASS_START,
            sources=[adapter.name for adapter, _ in runnable],
            kind=context.kind,
            unsupported=[adapter.name for adapter, lookup in lookups if lookup is None],
            query=self.query.model_dump(mode="json"),
            identity=_describe_identity(context),
            links=len(context.links),
        )
        checkpoint = self.checkpoint
        context_key = _fingerprint(context) if checkpoint is not None else ""

        async def collect(adapter: Adapter, lookup: BoundLookup) -> Partial:
            partial = await _call(
                adapter,
                lookup,
                context,
                self.options.timeout_for(adapter.name),
                self.slots,
            )
            if checkpoint is not None:
                checkpoint.emit(pass_, context_key, partial)
            return partial

        results: list[Partial | asyncio.Task[Partial]] = []
        async with asyncio.TaskGroup() as group:
            for adapter, lookup in runnable:
                saved = (
                    None if checkpoint is None else checkpoint.get(pass_, adapter.name, context_key)
                )
                if saved is not None:
                    results.append(saved)
                else:
                    results.append(group.create_task(collect(adapter, lookup)))
        self.partials.extend(
            result if isinstance(result, Partial) else result.result() for result in results
        )

    def adopt_kind(self) -> None:
        """Give a URL query the kind found by its resolver, so later adapters know what to find."""
        if self.query.kind is not None:
            return
        candidate = self.partials[0].candidate
        if candidate is not None and candidate.kind is not None:
            self.query = with_kind(self.query, candidate.kind)
            trace(logger, TraceEvent.LOOKUP_KIND_ADOPTED, kind=candidate.kind)


async def run(
    query: Query,
    adapters: Sequence[Adapter],
    options: LookupOptions | None = None,
    *,
    now: Callable[[], datetime] = _now,
    checkpoint: CheckpointReplay | None = None,
) -> Dossier:
    """Look the query up with adapters pass by pass and merge their results into a dossier."""
    options = options or LookupOptions()
    ready, skipped, selected = _select(adapters, options, query)
    if checkpoint is not None:
        checkpoint.bind(selected)
    lookup = _Run(query, options, now, checkpoint)

    resolver = None
    if query.url is not None:
        resolver = next(
            (a for a in ready if a.resolves(query) and a.lookups.supports(query.kind)),
            None,
        )
        trace(
            logger,
            TraceEvent.LOOKUP_RESOLVER,
            source=None if resolver is None else resolver.name,
        )
    if resolver is not None:
        await lookup.run([resolver], "resolve")
        lookup.adopt_kind()

    remaining = [adapter for adapter in ready if adapter is not resolver]
    for pass_ in Pass:
        await lookup.run([adapter for adapter in remaining if adapter.pass_ is pass_], pass_)
    with trace_scope(stage="final"):
        return merge(query, lookup.partials, skipped, generated_at=now())
