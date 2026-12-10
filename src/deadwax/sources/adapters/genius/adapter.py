from collections.abc import Mapping

from deadwax.core import (
    Capability,
    EntityKind,
    Link,
    LinkTarget,
    LookupContext,
    Lookups,
    NotFoundError,
    Partial,
    Pass,
    Provenance,
    Query,
    RecordKey,
    Requirement,
    SourceError,
    SourceGroup,
    Text,
)
from deadwax.sources._adapter import HttpAdapter
from deadwax.sources._http import HttpClient, Profile
from deadwax.sources._search import SearchHit, pick_hit, search_key
from deadwax.sources.adapters.genius import models, parse


class GeniusAdapter(HttpAdapter):
    """Song descriptions, annotations, credits, relations, and lyrics from Genius."""

    name = "genius"
    pass_ = Pass.ENRICH
    group = SourceGroup.CATALOGUES
    service = None
    additional_profiles = (Profile.BROWSER,)
    capabilities = frozenset(
        {
            Capability.IDENTITY,
            Capability.TEXTS,
            Capability.CREDITS,
            Capability.RELATIONS,
            Capability.LINKS,
        },
    )
    requires = (Requirement(setting="sources.genius.token", purpose="every lookup"),)

    def missing_credential(self) -> str | None:
        """Report when the API token is unavailable."""
        return "sources.genius.token" if self.config.sources.genius.token is None else None

    def headers(self) -> Mapping[str, str]:
        """Authorize API calls with the configured token."""
        token = self.config.sources.genius.token
        return {"authorization": f"Bearer {token.get_secret_value()}"} if token else {}

    @property
    def page_client(self) -> HttpClient:
        """Fetch public song HTML without sending the API token."""
        return self.client_for("page", Profile.BROWSER, authorized=False)

    async def _get[M: models.ApiModel](self, model: type[M], path: str, **params: str) -> M:
        response = await self.client.get(f"{parse.API}{path}", params=params or None)
        return model.model_validate(models.Envelope.model_validate_json(response.content).response)

    async def _find(self, key: RecordKey) -> int:
        results = await self._get(models.Search, "/search", q=f"{key.artist} {key.title}")
        hits: list[SearchHit] = []
        ids: dict[str, int] = {}
        for found in results.hits:
            song = found.result
            candidate = parse.candidate(song)
            song_id = song.id
            if candidate is not None and song_id is not None and candidate.url:
                hits.append(
                    SearchHit(
                        key=RecordKey(
                            artist=candidate.artist,
                            title=candidate.title,
                            kind=EntityKind.TRACK,
                        ),
                        url=candidate.url,
                    ),
                )
                ids[candidate.url] = song_id
        hit = pick_hit(key, hits)
        if hit is None:
            raise NotFoundError("no matching Genius song")
        return ids[hit.url]

    async def _annotations(
        self,
        song_id: int,
        url: str,
        failed: list[Exception],
    ) -> list[Text]:
        texts: list[Text] = []
        page = 1
        while page <= parse.MAX_ANNOTATION_PAGES:
            referents = await self.secondary(
                self._get(
                    models.Referents,
                    "/referents",
                    song_id=str(song_id),
                    page=str(page),
                    per_page="20",
                    text_format="plain",
                ),
                models.Referents(),
                failed,
            )
            texts.extend(parse.annotation_texts(referents, self.name, url))
            if not referents.next_page:
                break
            page += 1
        return texts

    async def _page_lyrics(self, url: str, source: list[Provenance]) -> list[Text]:
        return parse.lyrics_texts((await self.page_client.get(url)).content, source)

    @property
    def lookups(self) -> Lookups:
        """Songs only."""
        return Lookups(track=self.find)

    async def find(self, query: Query, context: LookupContext) -> Partial:
        """Find a matching song and collect its API data and page lyrics."""
        key = search_key(query, context)
        if key is None:
            raise NotFoundError("neither the query nor earlier sources name the record")
        song_id = await self._find(key)
        song = (await self._get(models.SongData, f"/songs/{song_id}")).song
        candidate = parse.candidate(song)
        if candidate is None:
            raise SourceError("Genius returned a song without artist or title")
        url = song.url or ""
        source = [Provenance(source=self.name, url=url)]
        failed: list[Exception] = []
        texts: list[Text] = []
        if context.wants(Capability.TEXTS):
            texts = parse.description_texts(song, source)
            texts.extend(await self._annotations(song_id, url, failed))
            if url:
                texts.extend(await self.secondary(self._page_lyrics(url, source), [], failed))
        return Partial(
            source=self.name,
            candidate=candidate,
            texts=texts,
            relations=parse.song_relations(song, source),
            credits=parse.song_credits(song, source),
            links=[Link(service=self.name, url=url, target=LinkTarget.TRACK, sources=source)]
            if url
            else [],
            errors=self.errors(failed),
        )
