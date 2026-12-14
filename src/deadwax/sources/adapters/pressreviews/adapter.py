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
from deadwax.sources.adapters.pressreviews import parse


class PressAdapter(HttpAdapter):
    """Reviews of tracks and albums at the supported publications, linked or searched by name."""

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
        """Read reviews an earlier pass linked, else search the publications for the record."""
        key = search_key(query, context)
        if key is None:
            raise NotFoundError("no record identity for press reviews")
        links = [link.url for link in context.review_links if parse.review_site(link.url)]
        if links:
            return await self._linked(key, links)
        return await self._searched(key)

    async def _linked(self, key: RecordKey, links: list[str]) -> Partial:
        """Read the linked review pages whose identity matches the record."""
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

    async def _searched(self, key: RecordKey) -> Partial:
        """Search each publication in turn and read the review each one picked.

        Pitchfork comes first: its server-rendered search answers one tier-1 GET with rows
        that name artist and title, and its review page adds a rating. The Quietus follows
        with a round trip to its Algolia search backend and the record read out of the
        headline, so a record both publications reviewed yields both texts, the way several
        linked review pages do. The Wire is unreachable behind hCaptcha and is not searched.
        """
        failed: list[Exception] = []
        texts: list[Text] = []
        candidate = None
        for search in (self._search_pitchfork, self._search_quietus):
            url = await self.secondary(search(key), None, failed)
            if url is None:
                continue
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

    async def _search_pitchfork(self, key: RecordKey) -> str | None:
        """Search Pitchfork's server-rendered page for the record's review."""
        response = await self.client.get(
            parse.PITCHFORK_SEARCH, params={"q": f"{key.artist} - {key.title}"}
        )
        hit = pick_hit(key, parse.search_hits(response.content, response.url))
        return None if hit is None else urljoin(response.url, hit.url)

    async def _search_quietus(self, key: RecordKey) -> str | None:
        """Query the search backend the Quietus site itself runs."""
        response = await self.client_for("search", Profile.API).request(
            "POST",
            parse.QUIETUS_SEARCH,
            headers={
                "content-type": "application/json",
                "x-algolia-application-id": parse.QUIETUS_APP_ID,
                "x-algolia-api-key": parse.QUIETUS_SEARCH_KEY,
            },
            body=json.dumps(
                {"query": f"{key.artist} {key.title}", "hitsPerPage": parse.QUIETUS_HITS_PER_PAGE}
            ).encode(),
        )
        hit = pick_hit(key, parse.search_hits(response.content, response.url))
        return None if hit is None else urljoin(response.url, hit.url)
