from urllib.parse import urlsplit

from deadwax.core import (
    Capability,
    LookupContext,
    Lookups,
    NotFoundError,
    Partial,
    Pass,
    Query,
    Relation,
    RelationKind,
    SourceGroup,
)
from deadwax.sources._adapter import HttpAdapter
from deadwax.sources._html import Node, parse_html
from deadwax.sources._http import Profile
from deadwax.sources._search import search_key
from deadwax.sources.adapters.whosampled import parse


class WhoSampledAdapter(HttpAdapter):
    """Read samples, covers, and remixes from a verified recording page."""

    name = "whosampled"
    group = SourceGroup.SAMPLES
    pass_ = Pass.ENRICH
    service = "whosampled"
    profile = Profile.BROWSER
    capabilities = frozenset({Capability.RELATIONS})

    async def _offsets(self, url: str) -> tuple[int | None, int | None]:
        """Read where a sample plays in the sampling and in the sampled recording."""
        return parse.sample_offsets((await self.client.get(url)).content)

    async def _section_relations(
        self,
        section: Node,
        kind: RelationKind,
        failed: list[Exception],
    ) -> list[Relation]:
        relations = []
        for row in parse.sample_rows(section, kind):
            offsets: tuple[int | None, int | None] = (None, None)
            if row.element:
                offsets = await self.secondary(self._offsets(row.url), (None, None), failed)
            relations.append(parse.sample_relation(row, kind, offsets, self.name))
        return relations

    @property
    def lookups(self) -> Lookups:
        """Tracks, also from a track page URL."""
        return Lookups(track=self.find, unresolved=self.find)

    async def find(self, query: Query, context: LookupContext) -> Partial:
        """Open a record directly because the site's search path is excluded by robots.txt."""
        key = search_key(query, context)
        url = parse.record_url(query, key)
        response = await self.client.get(url, required_marker=parse.PAGE_MARKER)

        # The site redirects an unknown track to its artist's page.
        if len(urlsplit(response.url).path.strip("/").split("/")) == 1:
            raise NotFoundError("no WhoSampled page for the track", url=response.url)

        page = parse_html(response.content)
        candidate = parse.recording(page, key, response.url)
        failed: list[Exception] = []
        relations: list[Relation] = []
        for section in page.css("section.subsection"):
            kind = parse.section_kind(section)
            if kind is None:
                continue
            relations.extend(await self._section_relations(section, kind, failed))
        return Partial(
            source=self.name,
            candidate=candidate,
            relations=relations,
            errors=self.errors(failed),
        )
