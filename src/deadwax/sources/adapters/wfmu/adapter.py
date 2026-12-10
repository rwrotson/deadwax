import logging
from urllib.parse import urlencode

from deadwax.core import (
    Capability,
    LookupContext,
    Lookups,
    NotFoundError,
    Partial,
    Pass,
    Query,
    RecordKey,
    SourceGroup,
    TraceEvent,
    adapter_time_left,
    trace,
)
from deadwax.sources._adapter import HttpAdapter
from deadwax.sources._http import Profile
from deadwax.sources._search import search_key
from deadwax.sources.adapters.wfmu import parse

logger = logging.getLogger(__name__)


class WfmuAdapter(HttpAdapter):
    """Find WFMU playlist entries and the DJ's comments on a track."""

    name = "wfmu"
    group = SourceGroup.RADIO
    pass_ = Pass.ENRICH
    service = None
    profile = Profile.BROWSER
    capabilities = frozenset({Capability.RELATIONS, Capability.TEXTS})

    async def _playlist(self, url: str, key: RecordKey, date: str | None) -> Partial | None:
        detail = await self.client.get(url)
        return parse.playlist(detail.content, url, key, date, self.name)

    @property
    def lookups(self) -> Lookups:
        """Tracks only: playlists list tracks."""
        return Lookups(track=self.find)

    async def find(self, query: Query, context: LookupContext) -> Partial:
        """Search posted playlists and check their track rows before adding facts."""
        key = search_key(query, context)
        if key is None:
            raise NotFoundError("WFMU playlist search needs an artist and track title")
        initial = key.artist[:1].upper()
        index = await self.client.get(
            parse.ARTISTS,
            params={"action": "artistlist", "initial": initial},
        )
        artist_id = parse.artist_id(index.content, key.artist)
        if artist_id is None:
            raise NotFoundError("artist absent from WFMU playlists", url=index.url)
        response = await self.client.request(
            "POST",
            parse.ARTISTS,
            params={"action": "artist"},
            headers={"content-type": "application/x-www-form-urlencoded"},
            body=urlencode({"id": artist_id}).encode(),
        )
        plays = parse.plays(response.content, key)[: parse.MAX_PLAYLISTS]
        failed: list[Exception] = []
        partials: list[Partial] = []
        for read, (url, date) in enumerate(plays):
            left = adapter_time_left()
            if partials and left is not None and left < parse.PLAYLIST_RESERVE:
                trace(logger, TraceEvent.WFMU_TRUNCATED, read=read, remaining=len(plays) - read)
                break
            partial = await self.secondary(self._playlist(url, key, date), None, failed)
            if partial is not None:
                partials.append(partial)
        if failed and not partials:
            raise failed[0]
        if not partials:
            raise NotFoundError("no WFMU playlist with this recording", url=response.url)
        return Partial(
            source=self.name,
            candidate=partials[0].candidate,
            relations=[relation for partial in partials for relation in partial.relations],
            texts=[text for partial in partials for text in partial.texts],
            errors=self.errors(failed),
        )
