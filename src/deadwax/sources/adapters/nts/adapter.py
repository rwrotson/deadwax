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
)
from deadwax.sources._adapter import HttpAdapter
from deadwax.sources._http import Profile
from deadwax.sources._search import search_key
from deadwax.sources.adapters.nts import models, parse


class NtsAdapter(HttpAdapter):
    """Find NTS episodes containing a track and describe their nearby music."""

    name = "nts"
    group = SourceGroup.RADIO
    pass_ = Pass.ENRICH
    service = None
    profile = Profile.API
    capabilities = frozenset({Capability.RELATIONS, Capability.TAGS})

    async def _episode(self, hit: models.Hit, key: RecordKey) -> Partial | None:
        url = parse.episode_url(hit.article)
        if not url or "/shows/" not in url or "/episodes/" not in url:
            return None
        path = url.split("/shows/", 1)[1]
        detail = await self.client.get(f"{parse.API}/shows/{path}")
        episode = models.Episode.model_validate_json(detail.content)
        return parse.episode_partial(episode, hit.article, key, url, self.name)

    @property
    def lookups(self) -> Lookups:
        """Tracks only: episode tracklists list tracks."""
        return Lookups(track=self.find)

    async def find(self, query: Query, context: LookupContext) -> Partial:
        """Search the public track index, then verify each episode tracklist."""
        key = search_key(query, context)
        if key is None:
            raise NotFoundError("NTS track search needs an artist and track title")
        response = await self.client.get(
            f"{parse.API}/search",
            params={
                "q": f"{key.artist} {key.title}",
                "version": "2",
                "offset": "0",
                "limit": "36",
                "types[]": "track",
            },
        )
        hits = models.Search.model_validate_json(response.content).results
        matching = [hit for hit in hits if parse.hit_matches(hit, key)]
        failed: list[Exception] = []
        partials = [
            partial
            for hit in matching[:10]
            if (partial := await self.secondary(self._episode(hit, key), None, failed)) is not None
        ]
        if failed and not partials:
            raise failed[0]
        if not partials:
            raise NotFoundError("no NTS episode with this recording", url=response.url)
        return Partial(
            source=self.name,
            candidate=partials[0].candidate,
            relations=[relation for partial in partials for relation in partial.relations],
            tags=[tag for partial in partials for tag in partial.tags],
            errors=self.errors(failed),
        )
