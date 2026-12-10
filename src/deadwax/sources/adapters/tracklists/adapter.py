from collections.abc import Mapping
from urllib.parse import urlencode, urljoin

from deadwax.core import (
    Capability,
    EntityKind,
    LookupContext,
    Lookups,
    NotFoundError,
    Partial,
    Pass,
    Provenance,
    Query,
    RecordCandidate,
    RecordKey,
    Relation,
    SourceError,
    SourceGroup,
)
from deadwax.sources._search import SearchHit, SearchPageAdapter, pick_hit, search_key
from deadwax.sources.adapters.tracklists import parse


class TracklistsAdapter(SearchPageAdapter):
    """Find DJ sets containing a recording and its immediate neighbours."""

    name = parse.SOURCE
    group = SourceGroup.RADIO
    pass_ = Pass.ENRICH
    service = "tracklists"
    capabilities = frozenset({Capability.RELATIONS})

    def search_request(self, key: RecordKey) -> tuple[str, Mapping[str, str]]:
        """Describe the site's track search form."""
        return parse.SEARCH, {"main_search": f"{key.artist} {key.title}", "search_selection": "2"}

    async def search(self, key: RecordKey) -> str | None:
        """Submit the site's public track search form and select a matching version."""
        url, data = self.search_request(key)
        response = await self.search_client.request(
            "POST",
            url,
            headers={"content-type": "application/x-www-form-urlencoded"},
            body=urlencode(data).encode(),
        )
        hit = pick_hit(key, self.search_hits(response.content, response.url))
        return urljoin(parse.ROOT, hit.url) if hit is not None else None

    def search_hits(self, content: bytes, url: str) -> list[SearchHit]:  # noqa: ARG002 -- links are relative to ROOT
        """Read the record labels and links shown in search results."""
        return parse.search_hits(content)

    def read_page(self, content: bytes, url: str, key: RecordKey | None) -> Partial:
        """Verify the track page before any set contributes relations."""
        return parse.page_partial(content, url, key)

    async def _set(self, url: str, key: RecordKey) -> list[Relation]:
        response = await self.client.get(url, required_marker=parse.SET_MARKER)
        provenance = [Provenance(source=self.name, url=url)]
        return parse.set_relations(response.content, url, key, provenance)

    @property
    def lookups(self) -> Lookups:
        """Tracks, also from a track page URL."""
        return Lookups(track=self.find, unresolved=self.find)

    async def find(self, query: Query, context: LookupContext) -> Partial:
        """Find a track page, then verify the sets that list that exact track."""
        key = search_key(query, context)
        if key is None and not self.resolves(query):
            raise NotFoundError("1001Tracklists needs an artist and track title")
        url = await self._page_url(query, context, key)
        response = await self.client.get(url, required_marker=parse.TRACK_MARKER)
        partial = self.read_page(response.content, response.url, key)
        sets = parse.set_links(response.content)
        candidate = partial.candidate
        if not isinstance(candidate, RecordCandidate):
            raise SourceError("1001Tracklists page names no track", url=response.url)
        confirmed = RecordKey(
            artist=candidate.artist,
            title=candidate.title,
            kind=EntityKind.TRACK,
        )
        failed: list[Exception] = []
        relations = [
            relation
            for set_url in sets[: parse.MAX_SETS]
            for relation in await self.secondary(self._set(set_url, confirmed), [], failed)
        ]
        if failed and not relations:
            raise failed[0]
        if not relations:
            raise NotFoundError("no verified 1001Tracklists set with this track", url=response.url)
        return partial.model_copy(update={"relations": relations, "errors": self.errors(failed)})
