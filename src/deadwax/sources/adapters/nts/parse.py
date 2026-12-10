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
    Tag,
    TagKind,
    Verdict,
    compare,
)
from deadwax.sources.adapters.nts.models import Article, Episode, Hit, Track

API = "https://www.nts.live/api/v2"


def episode_url(article: Article) -> str | None:
    """Absolute URL of an NTS episode."""
    value = article.url or article.path
    return urljoin("https://www.nts.live", value) if value else None


def hit_matches(hit: Hit, key: RecordKey) -> bool:
    """Whether a search hit lists the record."""
    artist = hit.artists[0].name if hit.artists else None
    title = hit.title
    if not artist or not title:
        return False
    return (
        compare(
            key,
            RecordKey(artist=artist, title=title, kind=EntityKind.TRACK),
        ).verdict
        is Verdict.MATCH
    )


def matching_positions(tracklist: list[Track], key: RecordKey) -> list[int]:
    """Positions of the record in an episode tracklist."""
    return [
        index
        for index, track in enumerate(tracklist)
        if compare(
            key,
            RecordKey(
                artist=track.artist or "",
                title=track.title or "",
                kind=EntityKind.TRACK,
            ),
        ).verdict
        is Verdict.MATCH
    ]


def neighbours(
    tracklist: list[Track],
    positions: list[int],
    source: list[Provenance],
) -> list[Relation]:
    """Tracks played right before and after the record, as relations."""
    result = []
    for position in positions:
        for neighbour in (position - 1, position + 1):
            if not 0 <= neighbour < len(tracklist):
                continue
            track = tracklist[neighbour]
            title = track.title
            if not title:
                continue
            result.append(
                Relation(
                    kind=RelationKind.CO_PLAYED,
                    target=Entity(
                        type=EntityType.RECORDING,
                        name=title,
                        artist=track.artist,
                    ),
                    note="before" if neighbour < position else "after",
                    scope=Scope.RECORDING,
                    sources=source,
                ),
            )
    return result


def broadcast_relation(
    episode: Episode, article: Article, url: str, source: list[Provenance]
) -> Relation:
    """Relation to the episode as a broadcast, named after the show episode."""
    date = episode.broadcast or episode.broadcast_date or episode.date
    name = episode.name or article.name or "NTS"
    return Relation(
        kind=RelationKind.BROADCAST,
        target=Entity(
            type=EntityType.BROADCAST,
            name=f"NTS: {name}",
            date=date[:10] if date else None,
            url=url,
        ),
        scope=Scope.RECORDING,
        sources=source,
    )


def genre_tags(episode: Episode, url: str, source: list[Provenance]) -> list[Tag]:
    """Genres of an episode as tags."""
    return [
        Tag(
            name=label,
            kind=TagKind.GENRE,
            context_url=url,
            scope=Scope.RECORDING,
            sources=source,
        )
        for genre in episode.genres
        if (label := genre.value or genre.name)
    ]


def episode_partial(
    episode: Episode,
    article: Article,
    key: RecordKey,
    url: str,
    name: str,
) -> Partial | None:
    """Facts of an episode whose tracklist holds the record, or None when it does not."""
    tracklist = episode.embeds.tracklist.results
    positions = matching_positions(tracklist, key)
    if not positions:
        return None
    matched = tracklist[positions[0]]
    candidate = RecordCandidate(
        kind=EntityKind.TRACK,
        artist=matched.artist or key.artist,
        title=matched.title or key.title,
        url=url,
    )
    source = [Provenance(source=name, url=url)]
    relations = [
        broadcast_relation(episode, article, url, source),
        *neighbours(tracklist, positions, source),
    ]
    return Partial(
        source=name,
        candidate=candidate,
        relations=relations,
        tags=genre_tags(episode, url, source),
    )
