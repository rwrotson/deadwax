import re

from deadwax.core import (
    Artwork,
    ArtworkKind,
    CandidateLabel,
    EntityKind,
    Hints,
    IdKind,
    Link,
    LinkTarget,
    Metric,
    MetricKind,
    Partial,
    Provenance,
    RecordCandidate,
    RecordKey,
    ReleaseType,
    Scope,
    year_of,
)
from deadwax.sources._search import SearchHit
from deadwax.sources.adapters.spotify import models

SOURCE = "spotify"
SERVICE = "spotify"
POPULARITY_SCALE = 100.0

# Smallest width of a rendition offered as the thumbnail.
THUMBNAIL_WIDTH = 250

# Copyright lines that already start with their mark.
_MARKED = re.compile(r"^\s*(?:℗|©|\([PpCc]\))")
_MARKS = {"P": "℗", "C": "©"}


# Release types of each album type; Spotify lists EPs as singles.
_RELEASE_TYPES = {
    "album": (ReleaseType.ALBUM,),
    "single": (ReleaseType.SINGLE, ReleaseType.EP),
    "compilation": (ReleaseType.COMPILATION,),
}


def artist_name(artists: list[models.Artist]) -> str:
    """Credited artists joined the way the matching gate splits collaborations."""
    return ", ".join(artist.name for artist in artists)


def copyright_line(copyright_: models.Copyright) -> str:
    """Copyright text with its ℗ or © mark, which Spotify gives as a separate type."""
    text = copyright_.text.strip()
    mark = _MARKS.get(copyright_.type or "")
    if mark is None or _MARKED.match(text):
        return text
    return f"{mark} {text}"


def _track_hints(track: models.Track) -> Hints:
    album = track.album
    return Hints(
        albums=(album.name,) if album is not None else (),
        year=year_of(album.release_date) if album is not None else None,
        duration=track.duration_ms / 1000 if track.duration_ms else None,
    )


def track_hits(results: models.SearchResults) -> list[SearchHit]:
    """Track search results as hits pointing at their API objects."""
    return [
        SearchHit(
            url=track.href,
            key=RecordKey(
                artist=artist_name(track.artists),
                title=track.name,
                kind=EntityKind.TRACK,
                hints=_track_hints(track),
            ),
        )
        for track in results.tracks.items
        if track is not None and track.href
    ]


def album_hits(results: models.SearchResults) -> list[SearchHit]:
    """Album search results as hits pointing at their API objects."""
    return [
        SearchHit(
            url=album.href,
            key=RecordKey(
                artist=artist_name(album.artists),
                title=album.name,
                kind=EntityKind.ALBUM,
                hints=Hints(
                    year=year_of(album.release_date),
                    release_types=_RELEASE_TYPES.get(album.album_type or "", ()),
                ),
            ),
        )
        for album in results.albums.items
        if album is not None and album.href
    ]


def _artist_links(artists: list[models.Artist], sources: list[Provenance]) -> list[Link]:
    return [
        Link(service=SERVICE, url=url, target=LinkTarget.ARTIST, sources=sources)
        for artist in artists
        if (url := artist.external_urls.spotify)
    ]


def _album_facts(album: models.Album | None) -> dict[str, object]:
    if album is None:
        return {}
    return {
        "labels": [CandidateLabel(name=album.label)] if album.label else [],
        "copyrights": [copyright_line(line) for line in album.copyrights if line.text.strip()],
    }


def _side(image: models.Image) -> int:
    return min(image.width or 0, image.height or 0)


def artwork(
    images: list[models.Image],
    sources: list[Provenance],
    min_size: int | None,
) -> list[Artwork]:
    """Album cover at the smallest rendition whose sides reach `min_size`, else the largest."""
    if not images:
        return []
    by_size = sorted(images, key=_side)
    chosen = next(
        (image for image in by_size if min_size is not None and _side(image) >= min_size),
        by_size[-1],
    )
    thumbnail = next((i for i in by_size if (i.width or 0) >= THUMBNAIL_WIDTH), None)
    return [
        Artwork(
            kind=ArtworkKind.FRONT,
            url=chosen.url,
            width=chosen.width,
            height=chosen.height,
            thumbnail_url=thumbnail.url if thumbnail is not None else None,
            scope=Scope.RELEASE,
            sources=sources,
        ),
    ]


def _popularity(value: int | None, scope: Scope, sources: list[Provenance]) -> list[Metric]:
    if value is None:
        return []
    return [
        Metric(
            kind=MetricKind.POPULARITY,
            value=value,
            scale=POPULARITY_SCALE,
            scope=scope,
            sources=sources,
        ),
    ]


def track_partial(
    track: models.Track,
    album: models.Album | None,
    min_size: int | None = None,
) -> Partial:
    """Describe a track with its codes, its album's label and copyrights, links and popularity.

    Copyrights and label belong to the album the track was read from.
    """
    url = track.external_urls.spotify
    sources = [Provenance(source=SOURCE, url=url)]

    links = []
    if url:
        links.append(
            Link(
                service=SERVICE,
                url=url,
                target=LinkTarget.TRACK,
                preview_url=track.preview_url or None,
                sources=sources,
            ),
        )
    if track.album is not None and (album_url := track.album.external_urls.spotify):
        links.append(Link(service=SERVICE, url=album_url, target=LinkTarget.ALBUM, sources=sources))
    links += _artist_links(track.artists, sources)

    candidate = RecordCandidate.model_validate(
        {
            "kind": EntityKind.TRACK,
            "artist": artist_name(track.artists),
            "title": track.name,
            "date": track.album.release_date if track.album is not None else None,
            "isrcs": [track.external_ids.isrc] if track.external_ids.isrc else [],
            "ids": {IdKind.SPOTIFY: track.id},
            "url": url,
            **_album_facts(album),
        },
    )
    return Partial(
        source=SOURCE,
        candidate=candidate,
        metrics=_popularity(track.popularity, Scope.RECORDING, sources),
        links=links,
        artwork=artwork(track.album.images, sources, min_size) if track.album is not None else [],
    )


def album_partial(album: models.Album, min_size: int | None = None) -> Partial:
    """Describe an album with its barcode, label, copyrights, links and popularity."""
    url = album.external_urls.spotify
    sources = [Provenance(source=SOURCE, url=url)]

    links = []
    if url:
        links.append(Link(service=SERVICE, url=url, target=LinkTarget.ALBUM, sources=sources))
    links += _artist_links(album.artists, sources)

    candidate = RecordCandidate.model_validate(
        {
            "kind": EntityKind.ALBUM,
            "artist": artist_name(album.artists),
            "title": album.name,
            "date": album.release_date,
            "upcs": [album.external_ids.upc] if album.external_ids.upc else [],
            "ids": {IdKind.SPOTIFY: album.id},
            "url": url,
            **_album_facts(album),
        },
    )
    return Partial(
        source=SOURCE,
        candidate=candidate,
        metrics=_popularity(album.popularity, Scope.RELEASE, sources),
        links=links,
        artwork=artwork(album.images, sources, min_size),
    )
