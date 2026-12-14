from urllib.parse import urljoin

from deadwax.core import (
    Capability,
    LookupContext,
    Lookups,
    NotFoundError,
    Partial,
    Pass,
    Query,
    RecordCandidate,
    RecordKey,
    SourceGroup,
    Text,
)
from deadwax.sources._adapter import HttpAdapter
from deadwax.sources._http import Profile
from deadwax.sources._search import pick_hit, search_key
from deadwax.sources.adapters.pitchfork import parse


class PitchforkAdapter(HttpAdapter):
    """Reviews of tracks and albums that Pitchfork published, linked or searched by name."""

    name = "pitchfork"
    group = SourceGroup.PRESS
    pass_ = Pass.LINKS
    service = None
    profile = Profile.BROWSER
    capabilities = frozenset({Capability.TEXTS})

    @property
    def lookups(self) -> Lookups:
        """Reviews of tracks and albums."""
        return Lookups(track=self.find, album=self.find)

    async def _review(self, url: str, key: RecordKey) -> tuple[RecordCandidate, Text] | None:
        response = await self.client.get(url)
        return parse.review(response.content, response.url, key)

    async def _search(self, key: RecordKey) -> str | None:
        """Search the server-rendered Pitchfork page for the record's review."""
        response = await self.client.get(parse.SEARCH, params={"q": f"{key.artist} - {key.title}"})
        hit = pick_hit(key, parse.search_hits(response.content))
        return None if hit is None else urljoin(response.url, hit.url)

    async def find(self, query: Query, context: LookupContext) -> Partial:
        """Read the Pitchfork reviews an earlier pass linked, else search the site."""
        key = search_key(query, context)
        if key is None:
            raise NotFoundError("no record identity for Pitchfork reviews")
        links = [link.url for link in context.review_links if parse.review_page(link.url)]
        failed: list[Exception] = []
        texts: list[Text] = []
        candidate = None
        if not links:
            url = await self.secondary(self._search(key), None, failed)
            links = [url] if url is not None else []
        for url in dict.fromkeys(links):
            review = await self.secondary(self._review(url, key), None, failed)
            if review is None:
                continue
            candidate, text = review
            texts.append(text)
        if not texts:
            raise failed[0] if failed else NotFoundError("no matching accessible Pitchfork reviews")
        return Partial(
            source=self.name, candidate=candidate, texts=texts, errors=self.errors(failed)
        )
