import re
from urllib.parse import urljoin, urlsplit

from deadwax.core import (
    Entity,
    EntityKind,
    EntityType,
    NotFoundError,
    Partial,
    Provenance,
    RecordCandidate,
    RecordKey,
    Relation,
    RelationKind,
    Scope,
    SourceError,
    Verdict,
    compare,
)
from deadwax.sources._html import Document, Node, attribute, parse_html, text_of
from deadwax.sources._search import SearchHit

SOURCE = "tracklists"
ROOT = "https://www.1001tracklists.com"
SEARCH = f"{ROOT}/search/result.php"
MAX_SETS = 5

# The site also serves shells of these pages, with the title and heading but without the
# content, when it distrusts the client; these mark a page that is complete instead.
TRACK_MARKER = b'id="sDivTracklists"'  # the section that lists the sets playing a track
SET_MARKER = b'itemprop="tracks"'  # the tracklist rows of a set page


def row_key(row: Node) -> RecordKey | None:
    """Record listed in a tracklist row."""
    artist = attribute(row.css_first('meta[itemprop="byArtist"]'), "content")
    full = attribute(row.css_first('meta[itemprop="name"]'), "content")
    if not artist or not full:
        return None
    title = full.removeprefix(f"{artist} - ")
    return RecordKey(artist=artist, title=title, kind=EntityKind.TRACK)


def search_hits(content: bytes) -> list[SearchHit]:
    """Read the record labels and links shown in search results."""
    hits = []
    for link in parse_html(content).css('a[href*="/track/"]'):
        label = text_of(link)
        href = attribute(link, "href")
        if not label or not href or " - " not in label:
            continue
        artist, title = label.split(" - ", 1)
        hits.append(
            SearchHit(
                url=href,
                key=RecordKey(artist=artist, title=title, kind=EntityKind.TRACK),
            ),
        )
    return hits


def page_partial(content: bytes, url: str, key: RecordKey | None) -> Partial:
    """Verify the track page before any set contributes relations."""
    page = parse_html(content)
    heading = page.css_first("h1#pageTitle")
    artist = text_of(heading.css_first("a[href*='/artist/']")) if heading else None
    if heading is None or not artist:
        raise SourceError("1001Tracklists page names no track", url=url)
    name = heading.text(deep=False, strip=True).removeprefix("-").strip()
    if (
        key is not None
        and compare(key, RecordKey(artist=artist, title=name, kind=EntityKind.TRACK)).verdict
        is not Verdict.MATCH
    ):
        raise NotFoundError("1001Tracklists page is another version", url=url)
    return Partial(
        source=SOURCE,
        candidate=RecordCandidate(kind=EntityKind.TRACK, artist=artist, title=name, url=url),
    )


def set_links(content: bytes) -> list[str]:
    """URLs of the sets a track page lists, without repeats, in page order."""
    sets: list[str] = []
    for link in parse_html(content).css('a[href*="/tracklist/"]'):
        href = attribute(link, "href")
        if href and "#tr_" in href:
            set_url = urljoin(ROOT, href).split("#", 1)[0]
            if set_url not in sets:
                sets.append(set_url)
    return sets


def set_title(page: Document, url: str) -> tuple[str, str, str | None]:
    """Name, DJ, and date of a set page; the date comes from the URL."""
    heading = text_of(page.css_first("h1#pageTitle")) or text_of(page.css_first("h1")) or "DJ set"
    date_match = re.search(r"-(\d{4}-\d{2}-\d{2})\.html$", urlsplit(url).path)
    date = date_match[1] if date_match else None
    name = heading.removesuffix(f" {date}") if date else heading
    dj = re.split(r" - | @ ", name, maxsplit=1)[0]
    return name, dj, date


def matching_rows(rows: list[Node], key: RecordKey) -> list[int]:
    """Positions of the tracklist rows that list the record."""
    return [
        i
        for i, row in enumerate(rows)
        if (found := row_key(row)) is not None and compare(key, found).verdict is Verdict.MATCH
    ]


def neighbour_relations(
    rows: list[Node],
    positions: list[int],
    source: list[Provenance],
) -> list[Relation]:
    """Co-played relations to the rows before and after each matching row."""
    relations: list[Relation] = []
    for position in positions:
        for neighbour in (position - 1, position + 1):
            if not 0 <= neighbour < len(rows):
                continue
            found = row_key(rows[neighbour])
            if found is None:
                continue
            relations.append(
                Relation(
                    kind=RelationKind.CO_PLAYED,
                    target=Entity(type=EntityType.RECORDING, name=found.title, artist=found.artist),
                    note="before" if neighbour < position else "after",
                    scope=Scope.RECORDING,
                    sources=source,
                ),
            )
    return relations


def set_relations(
    content: bytes,
    url: str,
    key: RecordKey,
    source: list[Provenance],
) -> list[Relation]:
    """The set as a mix relation, then the neighbours of each row listing the record."""
    page = parse_html(content)
    rows = page.css('[itemprop="tracks"]')
    positions = matching_rows(rows, key)
    if not positions:
        return []
    name, dj, date = set_title(page, url)
    mix = Relation(
        kind=RelationKind.MIX,
        target=Entity(type=EntityType.MIX, name=name, artist=dj, date=date, url=url),
        scope=Scope.RECORDING,
        sources=source,
    )
    return [mix, *neighbour_relations(rows, positions, source)]
