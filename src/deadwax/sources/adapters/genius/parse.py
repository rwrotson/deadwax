from deadwax.core import (
    Credit,
    Entity,
    EntityKind,
    EntityType,
    Provenance,
    RecordCandidate,
    Relation,
    RelationKind,
    Scope,
    Text,
    TextKind,
)
from deadwax.sources._html import parse_html
from deadwax.sources.adapters.genius.models import Referents, RichText, Song

API = "https://api.genius.com"
MAX_ANNOTATION_PAGES = 3

RELATION_KINDS = {
    "samples": RelationKind.SAMPLES,
    "sampled_in": RelationKind.SAMPLED_BY,
    "cover_of": RelationKind.COVER_OF,
    "covered_by": RelationKind.COVERED_BY,
    "remix_of": RelationKind.REMIX_OF,
    "remixed_by": RelationKind.REMIXED_BY,
    "interpolates": RelationKind.INTERPOLATES,
    "interpolated_by": RelationKind.INTERPOLATED_BY,
}


def plain_text(value: RichText) -> str:
    """Plain-text rendering of a Genius rich-text field."""
    return (value.plain or "").strip()


def candidate(song: Song) -> RecordCandidate | None:
    """Describe a Genius song as a record candidate."""
    artist = song.primary_artist.name
    if song.title is None or not artist:
        return None
    return RecordCandidate(
        kind=EntityKind.TRACK,
        artist=artist,
        title=song.title,
        url=song.url or "",
    )


def lyrics(content: bytes) -> str:
    """Lyrics shown on a Genius song page."""
    tree = parse_html(content)
    containers = tree.css('[data-lyrics-container="true"]')
    lines = [container.text(separator="\n", strip=True) for container in containers]
    return "\n".join(line for line in lines if line).strip()


def description_texts(song: Song, source: list[Provenance]) -> list[Text]:
    """The song's editorial description as texts, empty when it has none."""
    description = plain_text(song.description)
    if not description:
        return []
    return [Text(kind=TextKind.EDITORIAL, body=description, scope=Scope.WORK, sources=source)]


def lyrics_texts(content: bytes, source: list[Provenance]) -> list[Text]:
    """The lyrics of a song page as texts, empty when the page shows none."""
    body = lyrics(content)
    if not body:
        return []
    return [Text(kind=TextKind.LYRICS, body=body, scope=Scope.WORK, sources=source)]


def annotation_texts(referents: Referents, name: str, url: str) -> list[Text]:
    """Annotations of one page of referents as user texts, each sourced to its own URL."""
    texts: list[Text] = []
    for referent in referents.referents:
        for note in referent.annotations:
            body = plain_text(note.body)
            if body:
                note_source = [Provenance(source=name, url=note.url or url)]
                texts.append(
                    Text(kind=TextKind.USER, body=body, scope=Scope.WORK, sources=note_source),
                )
    return texts


def song_relations(song: Song, source: list[Provenance]) -> list[Relation]:
    """Relations to the songs a song samples, covers, remixes, or interpolates, and the reverse."""
    found: list[Relation] = []
    for relationship in song.song_relationships:
        kind = RELATION_KINDS.get(relationship.relationship_type or "")
        if kind is None:
            continue
        for related in relationship.songs:
            if related.title is not None:
                target = Entity(
                    type=EntityType.RECORDING,
                    name=related.title,
                    artist=related.primary_artist.name,
                    url=related.url,
                )
                found.append(Relation(kind=kind, target=target, scope=Scope.WORK, sources=source))
    return found


def song_credits(song: Song, source: list[Provenance]) -> list[Credit]:
    """Writer and producer credits of a song."""
    return [
        Credit(role=role, name=artist.name, scope=Scope.WORK, sources=source)
        for artists, role in ((song.writer_artists, "writer"), (song.producer_artists, "producer"))
        for artist in artists
        if artist.name
    ]
