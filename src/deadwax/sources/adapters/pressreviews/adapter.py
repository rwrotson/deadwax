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
from deadwax.sources._search import search_key
from deadwax.sources.adapters.pressreviews import parse


class PressAdapter(HttpAdapter):
    """Read reviews linked by earlier sources at three supported publications."""

    name = "pressreviews"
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

    async def find(self, query: Query, context: LookupContext) -> Partial:
        """Read linked reviews whose page identity matches the requested record."""
        key = search_key(query, context)
        if key is None:
            raise NotFoundError("no record identity for press reviews")
        links = [link.url for link in context.review_links if parse.review_site(link.url)]
        if not links:
            raise NotFoundError("no supported press review links")
        failed: list[Exception] = []
        texts: list[Text] = []
        candidate = None
        for url in dict.fromkeys(links):
            review = await self.secondary(self._review(url, key), None, failed)
            if review is None:
                continue
            candidate, text = review
            texts.append(text)
        if not texts:
            raise failed[0] if failed else NotFoundError("no matching accessible press reviews")
        return Partial(
            source=self.name, candidate=candidate, texts=texts, errors=self.errors(failed)
        )
