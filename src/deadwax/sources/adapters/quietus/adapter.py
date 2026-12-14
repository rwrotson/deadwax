import json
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
from deadwax.sources.adapters.quietus import parse


class QuietusAdapter(HttpAdapter):
    """Reviews of records that The Quietus published, linked or searched by name."""

    name = "quietus"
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
        """Query the search backend the Quietus site itself runs."""
        response = await self.client_for("search", Profile.API).request(
            "POST",
            parse.SEARCH,
            headers={
                "content-type": "application/json",
                "x-algolia-application-id": parse.APP_ID,
                "x-algolia-api-key": parse.SEARCH_KEY,
            },
            body=json.dumps(
                {"query": f"{key.artist} {key.title}", "hitsPerPage": parse.HITS_PER_PAGE}
            ).encode(),
        )
        hit = pick_hit(key, parse.search_hits(response.content))
        return None if hit is None else urljoin(response.url, hit.url)

    async def find(self, query: Query, context: LookupContext) -> Partial:
        """Read the Quietus reviews an earlier pass linked, else search the publication."""
        key = search_key(query, context)
        if key is None:
            raise NotFoundError("no record identity for Quietus reviews")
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
            raise failed[0] if failed else NotFoundError("no matching accessible Quietus reviews")
        return Partial(
            source=self.name, candidate=candidate, texts=texts, errors=self.errors(failed)
        )
