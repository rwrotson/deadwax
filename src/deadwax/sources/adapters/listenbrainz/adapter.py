import asyncio
import contextlib
import json
from collections.abc import AsyncIterator

from deadwax.core import (
    Capability,
    IdKind,
    LookupContext,
    Lookups,
    Metric,
    NotFoundError,
    Partial,
    Pass,
    Query,
    Relation,
    Scope,
    SourceGroup,
    Text,
)
from deadwax.sources._adapter import HttpAdapter
from deadwax.sources.adapters.listenbrainz import models
from deadwax.sources.adapters.listenbrainz import parse as p

API = "https://api.listenbrainz.org/1"
LABS = "https://labs.api.listenbrainz.org"
CRITIQUEBRAINZ = "https://critiquebrainz.org/ws/1/review/"

# Datasets of the labs similarity endpoints; ListenBrainz lists them on its labs pages.
RECORDING_ALGORITHM = (
    "session_based_days_9000_session_300_contribution_5_threshold_15_limit_50_skip_30"
)
ARTIST_ALGORITHM = (
    "session_based_days_7500_session_300_contribution_5_threshold_10_limit_100_filter_True_skip_30"
)

SIMILAR_RECORDINGS = 20
SIMILAR_ARTISTS = 10
REVIEWS = "10"

# LB Radio: easy mode over the whole popularity range; titles resolved 40 at a time, once.
RADIO_MODE = "easy"
RADIO_POPULARITY = ("0", "100")
METADATA_BATCH = 40


class ListenBrainzAdapter(HttpAdapter):
    """Listen counts, similar recordings and artists, LB Radio, and CritiqueBrainz reviews."""

    name = "listenbrainz"
    pass_ = Pass.ENRICH
    group = SourceGroup.CATALOGUES
    service = None
    capabilities = frozenset({Capability.TEXTS, Capability.RELATIONS, Capability.METRICS})

    @property
    def lookups(self) -> Lookups:
        """Recordings and release groups that earlier sources identified in MusicBrainz."""
        return Lookups(track=self._find_track, album=self._find_album)

    async def _find_track(self, query: Query, context: LookupContext) -> Partial:  # noqa: ARG002 -- KindLookup
        recording = context.id(IdKind.MUSICBRAINZ_RECORDING)
        if recording is None:
            raise NotFoundError("no MusicBrainz recording from earlier sources")
        group = context.id(IdKind.MUSICBRAINZ_RELEASE_GROUP)
        return await self._track(recording, group, context.id(IdKind.MUSICBRAINZ_ARTIST), context)

    async def _find_album(self, query: Query, context: LookupContext) -> Partial:  # noqa: ARG002 -- KindLookup
        group = context.id(IdKind.MUSICBRAINZ_RELEASE_GROUP)
        if group is None:
            raise NotFoundError("no MusicBrainz release group from earlier sources")
        return await self._album(group, context.id(IdKind.MUSICBRAINZ_ARTIST), context)

    async def _popularity(self, entity: str, mbid: str) -> list[models.Popularity]:
        body = json.dumps({f"{entity.replace('-', '_')}_mbids": [mbid]}).encode()
        response = await self.client.request(
            "POST",
            f"{API}/popularity/{entity}",
            headers={"content-type": "application/json"},
            body=body,
        )
        return models.popularity_list.validate_json(response.content)

    async def _similar_artists(self, artist: str | None) -> list[Relation]:
        if artist is None:
            return []
        response = await self.client.get(
            f"{LABS}/similar-artists/json",
            params={"artist_mbids": artist, "algorithm": ARTIST_ALGORITHM},
        )
        found = models.similar_artists.validate_json(response.content)
        return p.similar_artists(found, p.page("artist", artist), SIMILAR_ARTISTS)

    async def _radio(self, artist: str | None) -> list[Relation]:
        if artist is None:
            return []
        settings = self.config.sources.listenbrainz
        begin, end = RADIO_POPULARITY
        response = await self.client.get(
            f"{API}/lb-radio/artist/{artist}",
            params={
                "mode": RADIO_MODE,
                "max_similar_artists": str(settings.radio_artists),
                "max_recordings_per_artist": str(settings.radio_per_artist),
                "pop_begin": begin,
                "pop_end": end,
            },
        )
        seeds = p.radio_seeds(models.radio.validate_json(response.content), artist)
        seeds = seeds[:METADATA_BATCH]
        if not seeds:
            return []
        response = await self.client.get(
            f"{API}/metadata/recording/",
            params={
                "recording_mbids": ",".join(item.recording_mbid for _, item in seeds),
                "inc": "artist",
            },
        )
        names = models.metadata.validate_json(response.content)
        return p.radio_recordings(seeds, names, p.page("artist", artist))

    async def _reviews(self, entity_type: str, mbid: str | None, scope: Scope) -> list[Text]:
        if mbid is None:
            return []
        response = await self.client.get(
            CRITIQUEBRAINZ,
            params={"entity_id": mbid, "entity_type": entity_type, "limit": REVIEWS},
        )
        return p.reviews(models.ReviewList.model_validate_json(response.content).reviews, scope)

    async def _metrics(self, entity: str, mbid: str | None, scope: Scope, url: str) -> list[Metric]:
        if mbid is None:
            return []
        return p.metrics(await self._popularity(entity, mbid), scope, url)

    async def _similar_recordings(self, recording: str | None, url: str) -> list[Relation]:
        if recording is None:
            return []
        response = await self.client.get(
            f"{LABS}/similar-recordings/json",
            params={"recording_mbids": recording, "algorithm": RECORDING_ALGORITHM},
        )
        similar = models.similar_recordings.validate_json(response.content)
        return p.similar_recordings(similar, url, SIMILAR_RECORDINGS)

    async def _track(
        self,
        recording: str,
        group: str | None,
        artist: str | None,
        context: LookupContext,
    ) -> Partial:
        url = p.page("track", recording)
        counted = recording if context.wants(Capability.METRICS) else None
        related = context.wants(Capability.RELATIONS)
        reviewed = context.wants(Capability.TEXTS)
        failed: list[Exception] = []
        async with _at_once() as requests:
            metrics = requests.create_task(
                self.secondary(
                    self._metrics("recording", counted, Scope.RECORDING, url), [], failed
                )
            )
            similar = requests.create_task(
                self.secondary(
                    self._similar_recordings(recording if related else None, url), [], failed
                )
            )
            artists = requests.create_task(
                self.secondary(self._similar_artists(artist if related else None), [], failed)
            )
            radio = requests.create_task(
                self.secondary(self._radio(artist if related else None), [], failed)
            )
            own = requests.create_task(
                self.secondary(
                    self._reviews("recording", recording if reviewed else None, Scope.RECORDING),
                    [],
                    failed,
                )
            )
            album = requests.create_task(
                self.secondary(
                    self._reviews(
                        "release_group", group if reviewed else None, Scope.RELEASE_GROUP
                    ),
                    [],
                    failed,
                )
            )
        return self._partial(
            metrics.result(),
            [*similar.result(), *artists.result(), *radio.result()],
            [*own.result(), *album.result()],
            failed,
        )

    async def _album(self, group: str, artist: str | None, context: LookupContext) -> Partial:
        url = p.page("album", group)
        counted = group if context.wants(Capability.METRICS) else None
        related = context.wants(Capability.RELATIONS)
        reviewed = context.wants(Capability.TEXTS)
        failed: list[Exception] = []
        async with _at_once() as requests:
            metrics = requests.create_task(
                self.secondary(
                    self._metrics("release-group", counted, Scope.RELEASE_GROUP, url), [], failed
                )
            )
            artists = requests.create_task(
                self.secondary(self._similar_artists(artist if related else None), [], failed)
            )
            texts = requests.create_task(
                self.secondary(
                    self._reviews(
                        "release_group", group if reviewed else None, Scope.RELEASE_GROUP
                    ),
                    [],
                    failed,
                )
            )
        return self._partial(metrics.result(), artists.result(), texts.result(), failed)

    def _partial(
        self,
        metrics: list[Metric],
        relations: list[Relation],
        texts: list[Text],
        failed: list[Exception],
    ) -> Partial:
        """Return what the requests found; raise the first failure when that is nothing."""
        if failed and not (metrics or relations or texts):
            raise failed[0]
        return Partial(
            source=self.name,
            metrics=metrics,
            relations=relations,
            texts=texts,
            errors=self.errors(failed),
        )


@contextlib.asynccontextmanager
async def _at_once() -> AsyncIterator[asyncio.TaskGroup]:
    """Run independent requests at once, so the slowest, not their sum, bounds the lookup.

    Failed requests are the caller's to handle; any other error cancels the rest and is raised.
    """
    try:
        async with asyncio.TaskGroup() as group:
            yield group
    except ExceptionGroup as failed:
        raise failed.exceptions[0] from None
