import re
from dataclasses import dataclass
from urllib.parse import quote, urljoin

from deadwax.core import (
    Entity,
    EntityKind,
    EntityType,
    NotFoundError,
    Provenance,
    Query,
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

ROOT = "https://www.whosampled.com"
MIN_CELLS = 3
MIN_SAMPLE_BOXES = 2
# The site footer follows the main content, so a page still parsing lacks it; the artist page
# that an unknown track redirects to carries it too.
PAGE_MARKER = b'id="footer"'
SECTION_KINDS = {
    "Contains samples": RelationKind.SAMPLES,
    "Sampled in": RelationKind.SAMPLED_BY,
    "Contains a cover": RelationKind.COVER_OF,
    "Covered in": RelationKind.COVERED_BY,
    "Contains a remix": RelationKind.REMIX_OF,
    "Remixed in": RelationKind.REMIXED_BY,
}


def offset(value: str | None) -> int | None:
    """Seconds of a sample timestamp such as '1:23'."""
    if value is None or not re.fullmatch(r"\d+(?::\d{1,2}){1,2}", value):
        return None
    result = 0
    for part in value.split(":"):
        result = result * 60 + int(part)
    return result


def _slug(value: str) -> str:
    return quote(re.sub(r"\s+", "-", value.strip()), safe="-'()")


def record_url(query: Query, key: RecordKey | None) -> str:
    """WhoSampled page of the queried recording."""
    if query.url is not None and "whosampled.com" in query.url:
        return query.url
    if key is not None:
        return f"{ROOT}/{_slug(key.artist)}/{_slug(key.title)}/"
    raise NotFoundError("WhoSampled needs an artist and track title")


@dataclass(frozen=True)
class SampleRow:
    """One related recording listed in a section of a recording page."""

    name: str
    artist: str | None
    url: str
    element: str | None


def recording(page: Document, key: RecordKey | None, url: str) -> RecordCandidate:
    """The recording a page describes, checked against the wanted record when there is one."""
    title = attribute(page.css_first('h1 meta[itemprop="name"]'), "content")
    if not title:
        raise SourceError("WhoSampled page names no recording", url=url)
    artist = text_of(page.css_first("h1 a")) or (key.artist if key else None)
    if artist is None:
        raise SourceError("WhoSampled page names no artist", url=url)
    if key is not None and (
        compare(key, RecordKey(artist=artist, title=title, kind=EntityKind.TRACK)).verdict
        is not Verdict.MATCH
    ):
        raise NotFoundError("WhoSampled page is another recording", url=url)
    return RecordCandidate(kind=EntityKind.TRACK, artist=artist, title=title, url=url)


def section_kind(section: Node) -> RelationKind | None:
    """Relation kind a section lists, from its heading, or None for any other section."""
    heading = text_of(section.css_first("header")) or ""
    return next(
        (kind for prefix, kind in SECTION_KINDS.items() if heading.startswith(prefix)), None
    )


def sample_rows(section: Node, kind: RelationKind) -> list[SampleRow]:
    """Rows of a section that name a recording and link to its page."""
    rows = []
    for row in section.css("tr"):
        name_node = row.css_first("a.trackName")
        name = text_of(name_node)
        link = attribute(name_node, "href")
        cells = row.css("td")
        if not name or not link or len(cells) < MIN_CELLS:
            continue
        element = (
            text_of(row.css_first(".tdata__badge"))
            if kind in {RelationKind.SAMPLES, RelationKind.SAMPLED_BY}
            else None
        )
        rows.append(
            SampleRow(
                name=name,
                artist=text_of(cells[2]),
                url=urljoin(ROOT, link),
                element=element,
            ),
        )
    return rows


def sample_offsets(content: bytes) -> tuple[int | None, int | None]:
    """Seconds where a sample plays in the sampling and in the sampled recording."""
    boxes = parse_html(content).css(".sampleEntryBox")
    if len(boxes) < MIN_SAMPLE_BOXES:
        return None, None
    return (
        offset(text_of(boxes[0].css_first(".timing"))),
        offset(text_of(boxes[1].css_first(".timing"))),
    )


def sample_relation(
    row: SampleRow,
    kind: RelationKind,
    offsets: tuple[int | None, int | None],
    name: str,
) -> Relation:
    """Relation to a row's recording; the offsets of a sampled-in row come reversed."""
    first, second = offsets
    if kind is not RelationKind.SAMPLES:
        first, second = second, first
    return Relation(
        kind=kind,
        target=Entity(type=EntityType.RECORDING, name=row.name, artist=row.artist),
        element=row.element,
        recording_offset=first,
        target_offset=second,
        scope=Scope.RECORDING,
        sources=[Provenance(source=name, url=row.url)],
    )
