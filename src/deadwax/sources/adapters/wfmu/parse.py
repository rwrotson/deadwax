from datetime import UTC, datetime
from urllib.parse import urljoin

from deadwax.core import (
    Entity,
    EntityKind,
    EntityType,
    Partial,
    Provenance,
    RecordCandidate,
    RecordKey,
    Relation,
    RelationKind,
    Scope,
    Text,
    TextKind,
    Verdict,
    compare,
    normalize_artist,
)
from deadwax.sources._html import Document, Node, parse_html, text_of

ARTISTS = "https://wfmu.org/artistbrowser.php"
MIN_CELLS = 2
MIN_INDEX_CELLS = 4
MAX_PLAYLISTS = 10

# Seconds kept for one more playlist; with less, the playlists already read are returned.
PLAYLIST_RESERVE = 5.0


def _date(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        return datetime.strptime(value, "%b %d %Y").replace(tzinfo=UTC).date().isoformat()
    except ValueError:
        return None


def artist_id(content: bytes, artist: str) -> str | None:
    """WFMU's identifier of an artist on its search page."""
    page = parse_html(content)
    wanted = normalize_artist(artist)
    for button in page.css('button[name="id"]'):
        if normalize_artist(text_of(button) or "") == wanted:
            return button.attributes.get("value")
    return None


def plays(content: bytes, key: RecordKey) -> list[tuple[str, str | None]]:
    """Playlist URLs that played the record, with their dates, newest first."""
    page = parse_html(content)
    found: dict[str, str | None] = {}
    for row in page.css("tr"):
        cells = row.css("td")
        if len(cells) < MIN_INDEX_CELLS:
            continue
        artist = text_of(cells[0]) or ""
        title = (text_of(cells[1]) or "").split(" (plus", maxsplit=1)[0].strip('" ')
        if (
            compare(
                key,
                RecordKey(artist=artist, title=title, kind=EntityKind.TRACK),
            ).verdict
            is not Verdict.MATCH
        ):
            continue
        link = cells[-1].css_first('a[href*="/playlists/"]')
        if link is not None and (href := link.attributes.get("href")):
            found[urljoin("https://wfmu.org", href)] = _date(text_of(link))
    return sorted(found.items(), key=lambda item: item[1] or "", reverse=True)


def program_and_host(page: Document) -> tuple[str, str | None]:
    """Program name from the page title and its host, when the title names one."""
    title = text_of(page.css_first("title")) or "WFMU"
    program = title.split(": Playlist", maxsplit=1)[0]
    host = program.rsplit(" with ", maxsplit=1)[-1] if " with " in program else None
    return program, host


def row_record(row: Node) -> RecordCandidate | None:
    """Record of a playlist row, without a URL, or None for a row too short to hold one."""
    cells = row.css("td")
    if len(cells) < MIN_CELLS:
        return None
    artist = text_of(row.css_first(".col_artist font")) or text_of(cells[0]) or ""
    song = text_of(row.css_first(".col_song_title font")) or text_of(cells[1]) or ""
    return RecordCandidate(kind=EntityKind.TRACK, artist=artist, title=song)


def playlist(
    content: bytes,
    url: str,
    key: RecordKey,
    date: str | None,
    name: str,
) -> Partial | None:
    """Broadcast relations and DJ comments for each playlist row matching the record."""
    page = parse_html(content)
    program, host = program_and_host(page)
    source = [Provenance(source=name, url=url)]
    relations: list[Relation] = []
    texts: list[Text] = []
    candidate: RecordCandidate | None = None
    for row in page.css("tr"):
        found = row_record(row)
        if found is None:
            continue
        found_key = RecordKey(artist=found.artist, title=found.title, kind=EntityKind.TRACK)
        if compare(key, found_key).verdict is not Verdict.MATCH:
            continue
        candidate = found.model_copy(update={"url": url})
        relations.append(
            Relation(
                kind=RelationKind.BROADCAST,
                target=Entity(type=EntityType.BROADCAST, name=program, date=date, url=url),
                scope=Scope.RECORDING,
                sources=source,
            ),
        )
        comment = text_of(row.css_first(".col_comments font"))
        if comment:
            texts.append(
                Text(
                    kind=TextKind.BROADCAST,
                    body=comment,
                    author=host,
                    publication=program,
                    scope=Scope.RECORDING,
                    sources=source,
                ),
            )
    if candidate is None:
        return None
    return Partial(source=name, candidate=candidate, relations=relations, texts=texts)
