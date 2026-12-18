from pathlib import Path

import httpx
import pytest

from deadwax import (
    AlbumQuery,
    ArtworkKind,
    EntityKind,
    MetricKind,
    Rating,
    RelationKind,
    Scope,
    TrackQuery,
)
from deadwax.core import (
    LookupContext,
    NotFoundError,
    RecordCandidate,
    RecordKey,
    SourceError,
)
from deadwax.sources import AlbumOfTheYearSettings, PerSourceSettings
from deadwax.sources._http import HttpResources, Request, Response, ResponseCache, cache_key
from deadwax.sources.adapters.albumoftheyear import AlbumOfTheYearAdapter
from deadwax.sources.config import Escalation, LookupConfig
from deadwax.sources.lookup import lookup

AOTY_PAGES = Path(__file__).resolve().parents[3] / "fixtures" / "albumoftheyear" / "pages"


THERE_THERE = "https://www.albumoftheyear.org/album/54781-radiohead-there-there.php"


def test_albumoftheyear_real_page_structure() -> None:
    adapter = object.__new__(AlbumOfTheYearAdapter)
    hits = adapter.search_hits(
        (AOTY_PAGES / "search_ok_computer.html").read_bytes(),
        "https://www.albumoftheyear.org/search/?q=Radiohead+OK+Computer",
    )
    result = adapter.read_page(
        (AOTY_PAGES / "ok_computer.html").read_bytes(),
        "https://www.albumoftheyear.org/album/362-radiohead-ok-computer.php",
        None,
    )

    assert (hits[0].key.artist, hits[0].key.title) == ("Radiohead", "OK Computer")
    assert isinstance(result.candidate, RecordCandidate)
    assert (result.candidate.artist, result.candidate.title) == ("Radiohead", "OK Computer")
    assert len(result.texts) == 16
    assert result.metrics[0].kind is MetricKind.USER_SCORE
    assert result.metrics[0].value == 93
    assert {tag.name for tag in result.tags} >= {"Alternative Rock", "Art Rock"}
    assert any(link.publication == "Pitchfork" for link in result.review_links)


def test_albumoftheyear_page_extracts_scores_and_review_link() -> None:
    html = b"""
    <h1 class="albumTitle">OK Computer</h1><div class="artistTitle">Radiohead</div>
    <div class="criticReview"><span class="publication">Pitchfork</span>
    <span class="score">95</span><a href="https://pitchfork.com/reviews/albums/ok-computer/">Read</a></div>
    <div class="userScore">93</div><div class="genre"><a>Art Rock</a></div>
    """
    adapter = object.__new__(AlbumOfTheYearAdapter)
    result = adapter.read_page(html, "https://www.albumoftheyear.org/album/ok-computer.php", None)
    assert result.texts[0].publication == "Pitchfork"
    assert result.texts[0].rating == Rating(value=95, scale=100)
    assert result.metrics[0].kind is MetricKind.USER_SCORE
    assert result.metrics[0].value == 93
    assert result.review_links[0].url.startswith("https://pitchfork.com/")


def test_albumoftheyear_single_page_gives_the_track_on_its_release() -> None:
    adapter = object.__new__(AlbumOfTheYearAdapter)
    key = RecordKey("Radiohead", "There There", EntityKind.TRACK)

    result = adapter.read_page(
        (AOTY_PAGES / "there_there_single.html").read_bytes(),
        THERE_THERE,
        key,
    )

    assert isinstance(result.candidate, RecordCandidate)
    assert (result.candidate.kind, result.candidate.artist, result.candidate.title) == (
        EntityKind.TRACK,
        "Radiohead",
        "There, There",
    )
    [relation] = result.relations
    assert (relation.kind, relation.target.name) == (RelationKind.APPEARS_ON, "There, There")
    assert all(tag.scope is Scope.RELEASE_GROUP for tag in result.tags)


@pytest.mark.parametrize(
    ("image", "expected"),
    [
        ("https://cdn.albumoftheyear.org/album/5662-heroes_125248.jpg", True),
        ("https://cdn.albumoftheyear.org/album/2018/117685-missing-u.jpg", True),
        ("https://cdn.albumoftheyear.org/album/default.jpg", False),
        ("https://cdn.albumoftheyear.org/artist/1-david-bowie.jpg", False),
        ("", False),
    ],
)
def test_albumoftheyear_uses_only_the_albums_front_cover(image: str, expected: bool) -> None:
    html = (
        f'<meta property="og:image" content="{image}">'
        '<h1 class="albumTitle">Heroes</h1><div class="artistTitle">David Bowie</div>'
        '<img src="https://cdn.albumoftheyear.org/album/5689-low.jpg">'
    ).encode()
    url = "https://www.albumoftheyear.org/album/5662-david-bowie-heroes.php"
    adapter = object.__new__(AlbumOfTheYearAdapter)

    result = adapter.read_page(html, url, None)

    assert bool(result.artwork) is expected
    if expected:
        [cover] = result.artwork
        assert (cover.url, cover.kind, cover.scope) == (
            image,
            ArtworkKind.FRONT,
            Scope.RELEASE_GROUP,
        )
        assert [ref.url for ref in cover.sources] == [url]


def test_albumoftheyear_release_without_the_track_is_not_found() -> None:
    adapter = object.__new__(AlbumOfTheYearAdapter)
    key = RecordKey("Radiohead", "Creep", EntityKind.TRACK)

    with pytest.raises(NotFoundError, match="does not list the track"):
        adapter.read_page((AOTY_PAGES / "there_there_single.html").read_bytes(), THERE_THERE, key)


@pytest.mark.asyncio
async def test_albumoftheyear_track_query_finds_its_single() -> None:
    search = (
        '<div class="albumBlock"><a href="/album/54781-radiohead-there-there.php">'
        '<div class="albumTitle">There, There</div></a>'
        '<div class="artistTitle">Radiohead</div></div>'
    )
    single = (AOTY_PAGES / "there_there_single.html").read_bytes()

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/search/":
            return httpx.Response(200, text=search)
        return httpx.Response(200, content=single)

    dossier = await lookup(
        TrackQuery(artist="Radiohead", title="There There"),
        LookupConfig(
            sources=PerSourceSettings(
                albumoftheyear=AlbumOfTheYearSettings(html_transports=(Escalation.HTTPX,)),
            ),
        ),
        include=["albumoftheyear"],
        transport=httpx.MockTransport(respond),
    )

    assert dossier.errors == []
    assert any(relation.target.url == THERE_THERE for relation in dossier.relations)


@pytest.mark.parametrize(
    ("credit", "artist"),
    [
        ("Various Artists", "Various Artists"),
        (
            '<a href="/artist/1/">Akiko Kiyama</a> &amp; <a href="/artist/2/">Laurine Frost</a>',
            "Akiko Kiyama & Laurine Frost",
        ),
    ],
)
def test_albumoftheyear_reads_the_full_headline_credit(credit: str, artist: str) -> None:
    html = (
        f'<div class="albumHeadline"><div class="artist">{credit}</div>'
        '<h1 class="albumTitle">Release</h1></div>'
        '<div class="artistTitle">Recommended Artist</div>'
    ).encode()
    adapter = object.__new__(AlbumOfTheYearAdapter)

    result = adapter.read_page(html, THERE_THERE, None)

    assert isinstance(result.candidate, RecordCandidate)
    assert (result.candidate.artist, result.candidate.title) == (artist, "Release")


@pytest.mark.asyncio
async def test_albumoftheyear_rejects_incomplete_cached_and_fresh_pages(tmp_path: Path) -> None:
    url = "https://www.albumoftheyear.org/album/128957-various-artists-3am-spares.php"
    incomplete = (
        b'<div class="albumHeadline"><h1 class="albumTitle">3AM Spares</h1></div>'
        b'<div class="artistTitle">Recommended Artist</div>'
    )
    complete = (
        b'<div class="albumHeadline"><div class="artist">Various Artists</div>'
        b'<h1 class="albumTitle">3AM Spares</h1></div>'
    )
    requests: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(200, content=incomplete if len(requests) == 1 else complete)

    config = LookupConfig(
        sources=PerSourceSettings(
            albumoftheyear=AlbumOfTheYearSettings(html_transports=(Escalation.HTTPX,)),
        ),
    )
    cache = ResponseCache(tmp_path / "cache.sqlite")
    adapter = AlbumOfTheYearAdapter(
        config,
        HttpResources(cache=cache, transport=httpx.MockTransport(respond)),
    )
    key = cache_key("albumoftheyear", Request("GET", url), ())
    await cache.put(key, Response(url, 200, incomplete), 3600)
    query = AlbumQuery(url=url, artist="Various Artists", title="3AM Spares")
    context = LookupContext(query=query)
    try:
        with pytest.raises(SourceError, match="names no album"):
            await adapter.lookup(query, context)
        for _ in range(2):
            result = await adapter.lookup(query, context)
            assert isinstance(result.candidate, RecordCandidate)
            assert result.candidate.artist == "Various Artists"
        cached = await cache.get(key)
        assert cached is not None
        assert cached.content == complete
    finally:
        await adapter.aclose()
        cache.close()

    assert requests == [url, url]
