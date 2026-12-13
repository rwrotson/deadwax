import json

import httpx
import pytest

from deadwax.core import (
    ArtworkKind,
    EntityKind,
    Hints,
    Link,
    LinkTarget,
    LookupContext,
    NotFoundError,
    Query,
    RecordCandidate,
    RecordIdentity,
    RecordKey,
    ReleaseType,
    Sourced,
    SourceError,
)
from deadwax.sources import LookupConfig, parse_query
from deadwax.sources._http import HttpResources
from deadwax.sources.adapters.deezer import DeezerAdapter, models, parse

ALBUM_URL = "https://www.deezer.com/album/14880539"
TRACK_URL = "https://www.deezer.com/track/138539973"
SPOTIFY_URL = "https://open.spotify.com/track/6LgJvl0Xdtc73RJ1mmpotq"
API = "https://api.deezer.com"
API_ALBUM = f"{API}/album/14880539"
API_TRACK = f"{API}/track/138539973"
API_ALBUM_SEARCH = f"{API}/search/album?q=Radiohead+OK+Computer"
API_TRACK_SEARCH = f"{API}/search/track?q=Radiohead+Paranoid+Android"
HTML_SEARCH = "https://www.deezer.com/search/Radiohead%20Paranoid%20Android/track"
ISRC = f"{API}/track/isrc:GBAYE9701376"
UPC = f"{API}/album/upc:634904078164"


def page(data: dict[str, object]) -> bytes:
    return f"<script>window.__DZR_APP_STATE__ = {json.dumps({'DATA': data})};</script>".encode()


def adapter(routes: dict[str, tuple[int, bytes]], seen: list[str] | None = None) -> DeezerAdapter:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["accept-language"] == "en"
        if seen is not None:
            seen.append(str(request.url))
        status, body = routes.get(str(request.url), (404, b"missing"))
        return httpx.Response(status, content=body)

    config = LookupConfig.model_validate(
        {"sources": {"deezer": {"rate": 1000}}, "http": {"retries": 0, "escalation": []}},
    )
    return DeezerAdapter(config, HttpResources(transport=httpx.MockTransport(handler)))


def context(query: Query) -> LookupContext:
    return LookupContext(query=query)


def code(value: str) -> Sourced[str]:
    return Sourced(value=value, sources=[])


def album_page(title: str = "OK Computer") -> bytes:
    return page(
        {
            "ALB_TITLE": title,
            "ART_NAME": "Radiohead",
            "ART_ID": "399",
            "UPC": "634904078164",
            "LABEL_NAME": "XL Recordings",
            "DIGITAL_RELEASE_DATE": "1997-05-21",
            "GENRES": {"data": [{"name": "Rock"}]},
        },
    )


def track_page(title: str = "Paranoid Android") -> bytes:
    return page(
        {
            "SNG_TITLE": title,
            "ART_NAME": "Radiohead",
            "ART_ID": "399",
            "ALB_ID": "14880539",
            "ALB_TITLE": "OK Computer",
            "ISRC": "GBAYE9701376",
        },
    )


def refused() -> bytes:
    """An Akamai refusal, as the recorded fixtures serve it."""
    return (
        b"<html><head><title>Access Denied</title></head><body>"
        b"Reference #18.de641102.1794510440.cea2d01 "
        b"https://errors.edgesuite.net/18.de641102.1794510440.cea2d01</body></html>"
    )


def api_track(track_id: int = 138539973) -> bytes:
    return json.dumps(
        {
            "id": track_id,
            "title": "Paranoid Android",
            "isrc": "GBAYE9701376",
            "link": f"https://www.deezer.com/track/{track_id}",
            "preview": "https://cdns-preview-mp3.dzcdn.net/stream/preview.mp3",
            "release_date": "1997-05-21",
            "artist": {"id": 399, "name": "Radiohead", "link": "https://www.deezer.com/artist/399"},
            "album": {"id": 14880539, "title": "OK Computer"},
        },
    ).encode()


def api_album(album_id: int = 14880539) -> bytes:
    return json.dumps(
        {
            "id": album_id,
            "title": "OK Computer",
            "upc": "634904078164",
            "link": f"https://www.deezer.com/album/{album_id}",
            "label": "XL Recordings",
            "release_date": "1997-05-21",
            "artist": {"id": 399, "name": "Radiohead", "link": "https://www.deezer.com/artist/399"},
            "genres": {"data": [{"id": 152, "name": "Rock"}]},
        },
    ).encode()


def search(*items: dict[str, object]) -> bytes:
    return json.dumps({"data": items, "total": len(items)}).encode()


def listed(item_id: int, title: str) -> dict[str, object]:
    """Search result, which carries less than the canonical object."""
    return {"id": item_id, "title": title, "artist": {"id": 399, "name": "Radiohead"}}


def no_data() -> bytes:
    return json.dumps(
        {"error": {"type": "DataException", "message": "no data", "code": 800}}
    ).encode()


def quota_error() -> bytes:
    return json.dumps(
        {"error": {"type": "QuotaException", "message": "quota", "code": 429}}
    ).encode()


@pytest.mark.asyncio
async def test_album_url_reads_the_api_object() -> None:
    query = parse_query(ALBUM_URL)
    seen: list[str] = []

    partial = await adapter({API_ALBUM: (200, api_album())}, seen).lookup(query, context(query))

    assert isinstance(partial.candidate, RecordCandidate)
    assert partial.candidate.title == "OK Computer"
    assert partial.candidate.upcs == ["634904078164"]
    assert [label.name for label in partial.candidate.labels] == ["XL Recordings"]
    assert [tag.name for tag in partial.tags] == ["Rock"]
    assert seen == [API_ALBUM]


@pytest.mark.asyncio
async def test_track_url_reads_the_api_object_and_fills_the_album_link() -> None:
    query = parse_query(TRACK_URL)
    seen: list[str] = []

    partial = await adapter({API_TRACK: (200, api_track())}, seen).lookup(query, context(query))

    assert isinstance(partial.candidate, RecordCandidate)
    assert partial.candidate.isrcs == ["GBAYE9701376"]
    assert seen == [API_TRACK]
    links = {link.target: link for link in partial.links}
    assert set(links) == {LinkTarget.TRACK, LinkTarget.ALBUM, LinkTarget.ARTIST}
    assert links[LinkTarget.TRACK].url == TRACK_URL
    assert (
        links[LinkTarget.TRACK].preview_url
        == "https://cdns-preview-mp3.dzcdn.net/stream/preview.mp3"
    )
    assert links[LinkTarget.ALBUM].url == ALBUM_URL
    assert links[LinkTarget.ARTIST].url == "https://www.deezer.com/artist/399"


@pytest.mark.asyncio
async def test_album_url_falls_back_to_the_page_when_the_api_refuses() -> None:
    query = parse_query(ALBUM_URL)
    seen: list[str] = []

    partial = await adapter(
        {API_ALBUM: (403, refused()), ALBUM_URL: (200, album_page())},
        seen,
    ).lookup(query, context(query))

    assert isinstance(partial.candidate, RecordCandidate)
    assert partial.candidate.title == "OK Computer"
    assert partial.candidate.upcs == ["634904078164"]
    assert [tag.name for tag in partial.tags] == ["Rock"]
    assert seen == [API_ALBUM, ALBUM_URL]


@pytest.mark.asyncio
async def test_track_url_falls_back_to_the_page_when_the_api_refuses() -> None:
    query = parse_query(TRACK_URL)

    partial = await adapter({API_TRACK: (403, refused()), TRACK_URL: (200, track_page())}).lookup(
        query,
        context(query),
    )

    assert isinstance(partial.candidate, RecordCandidate)
    assert partial.candidate.isrcs == ["GBAYE9701376"]
    assert {link.url for link in partial.links} == {
        TRACK_URL,
        ALBUM_URL,
        "https://www.deezer.com/artist/399",
    }


@pytest.mark.asyncio
async def test_known_link_of_another_kind_does_not_replace_search() -> None:
    query = parse_query("Radiohead - Paranoid Android", EntityKind.TRACK)
    lookup_context = LookupContext(
        query=query,
        links=[Link(service="deezer", url=ALBUM_URL, target=LinkTarget.ALBUM, sources=[])],
    )
    seen: list[str] = []

    partial = await adapter(
        {
            API_TRACK_SEARCH: (200, search(listed(138539973, "Paranoid Android"))),
            API_TRACK: (200, api_track()),
        },
        seen,
    ).lookup(query, lookup_context)

    assert partial.candidate is not None
    assert partial.candidate.url == TRACK_URL
    assert seen == [API_TRACK_SEARCH, API_TRACK]


@pytest.mark.asyncio
async def test_search_skips_other_versions() -> None:
    query = parse_query("Radiohead - Paranoid Android", EntityKind.TRACK)
    items = search(listed(1, "Paranoid Android (Live)"), listed(138539973, "Paranoid Android"))
    seen: list[str] = []

    partial = await adapter(
        {API_TRACK_SEARCH: (200, items), API_TRACK: (200, api_track())}, seen
    ).lookup(
        query,
        context(query),
    )

    assert partial.candidate is not None
    assert partial.candidate.url == TRACK_URL
    assert seen == [API_TRACK_SEARCH, API_TRACK]


@pytest.mark.asyncio
async def test_search_without_candidates_is_not_found() -> None:
    query = parse_query("Radiohead - OK Computer", EntityKind.ALBUM)

    with pytest.raises(NotFoundError, match="no matching Deezer album"):
        await adapter({API_ALBUM_SEARCH: (200, search())}).lookup(query, context(query))


@pytest.mark.asyncio
async def test_album_search_reads_the_canonical_object() -> None:
    query = parse_query("Radiohead - OK Computer", EntityKind.ALBUM)
    seen: list[str] = []

    partial = await adapter(
        {
            API_ALBUM_SEARCH: (200, search(listed(14880539, "OK Computer"))),
            API_ALBUM: (200, api_album()),
        },
        seen,
    ).lookup(query, context(query))

    assert isinstance(partial.candidate, RecordCandidate)
    assert partial.candidate.title == "OK Computer"
    assert partial.candidate.upcs == ["634904078164"]
    assert [label.name for label in partial.candidate.labels] == ["XL Recordings"]
    assert [tag.name for tag in partial.tags] == ["Rock"]
    assert seen == [API_ALBUM_SEARCH, API_ALBUM]


@pytest.mark.asyncio
async def test_missing_record_data_is_an_error() -> None:
    query = parse_query(TRACK_URL)

    with pytest.raises(SourceError, match="no record data"):
        await adapter({API_TRACK: (403, refused()), TRACK_URL: (200, b"<html></html>")}).lookup(
            query,
            context(query),
        )


@pytest.mark.asyncio
async def test_isrcs_answer_one_by_one_until_one_has_data() -> None:
    query = parse_query("Radiohead - Paranoid Android", EntityKind.TRACK)
    lookup_context = LookupContext(
        query=query,
        identity=RecordIdentity(isrcs=[code("GBAYE0000000"), code("GBAYE9701376")]),
    )
    seen: list[str] = []

    partial = await adapter(
        {f"{API}/track/isrc:GBAYE0000000": (200, no_data()), ISRC: (200, api_track())},
        seen,
    ).lookup(query, lookup_context)

    assert isinstance(partial.candidate, RecordCandidate)
    assert partial.candidate.isrcs == ["GBAYE9701376"]
    assert seen == [f"{API}/track/isrc:GBAYE0000000", ISRC]


@pytest.mark.asyncio
async def test_upcs_answer_one_by_one_until_one_has_data() -> None:
    query = parse_query("Radiohead - OK Computer", EntityKind.ALBUM)
    lookup_context = LookupContext(
        query=query,
        identity=RecordIdentity(upcs=[code("000000000000"), code("634904078164")]),
    )
    seen: list[str] = []

    partial = await adapter(
        {f"{API}/album/upc:000000000000": (200, no_data()), UPC: (200, api_album())},
        seen,
    ).lookup(query, lookup_context)

    assert isinstance(partial.candidate, RecordCandidate)
    assert partial.candidate.upcs == ["634904078164"]
    assert [tag.name for tag in partial.tags] == ["Rock"]
    assert seen == [f"{API}/album/upc:000000000000", UPC]


@pytest.mark.asyncio
async def test_no_data_for_a_url_is_not_found_without_a_fallback() -> None:
    query = parse_query(TRACK_URL)
    seen: list[str] = []

    with pytest.raises(NotFoundError, match="no data"):
        await adapter({API_TRACK: (200, no_data())}, seen).lookup(query, context(query))

    assert seen == [API_TRACK]


@pytest.mark.asyncio
async def test_an_api_error_falls_back_to_the_page_search() -> None:
    query = parse_query("Radiohead - Paranoid Android", EntityKind.TRACK)
    dead_url = "https://www.deezer.com/track/1"
    links = f'<a href="{dead_url}">Dead</a><a href="{TRACK_URL}">Track</a>'.encode()
    seen: list[str] = []

    partial = await adapter(
        {
            API_TRACK_SEARCH: (200, quota_error()),
            HTML_SEARCH: (200, links),
            TRACK_URL: (200, track_page()),
        },
        seen,
    ).lookup(query, context(query))

    assert partial.candidate is not None
    assert partial.candidate.url == TRACK_URL
    assert seen == [API_TRACK_SEARCH, HTML_SEARCH, dead_url, TRACK_URL]


@pytest.mark.asyncio
async def test_an_answer_that_does_not_validate_falls_back_to_the_page() -> None:
    query = parse_query(TRACK_URL)

    partial = await adapter(
        {API_TRACK: (200, b"<html>not the api</html>"), TRACK_URL: (200, track_page())},
    ).lookup(query, context(query))

    assert partial.candidate is not None
    assert partial.candidate.url == TRACK_URL


@pytest.mark.asyncio
async def test_a_query_no_source_names_is_not_found() -> None:
    query = parse_query(SPOTIFY_URL)

    with pytest.raises(NotFoundError, match="name the record"):
        await adapter({}).lookup(query, context(query))


@pytest.mark.asyncio
async def test_a_refused_code_of_a_query_no_source_names_is_not_found() -> None:
    query = parse_query(SPOTIFY_URL)
    lookup_context = LookupContext(
        query=query, identity=RecordIdentity(isrcs=[code("GBAYE9701376")])
    )

    with pytest.raises(NotFoundError, match="name the record"):
        await adapter({ISRC: (403, refused())}).lookup(query, lookup_context)


def test_with_album_link_keeps_a_link_the_answer_gives() -> None:
    linked = models.Track(
        id=1,
        title="Archangel",
        artist=models.Named(id=2, name="Burial"),
        album=models.Named(id=3, link="https://www.deezer.com/album/3"),
    )
    assert parse.with_album_link(linked) is linked
    without_album = models.Track(id=1, title="Archangel", artist=models.Named(id=2, name="Burial"))
    assert parse.with_album_link(without_album) is without_album


COVER = "https://cdn-images.dzcdn.net/images/cover/c1"
COVERS = {
    "cover_medium": f"{COVER}/250x250-000000-80-0-0.jpg",
    "cover_big": f"{COVER}/500x500-000000-80-0-0.jpg",
    "cover_xl": f"{COVER}/1000x1000-000000-80-0-0.jpg",
}


def with_covers(body: bytes, *, nested: bool = False) -> bytes:
    data = json.loads(body)
    if nested:
        data["album"] |= COVERS
    else:
        data |= COVERS
    return json.dumps(data).encode()


@pytest.mark.asyncio
async def test_album_cover_is_the_smallest_rendition_that_reaches_the_minimum() -> None:
    query = parse_query(ALBUM_URL)
    found = adapter({API_ALBUM: (200, with_covers(api_album()))})

    partial = await found.lookup(query, LookupContext(query=query, artwork_min_size=400))

    [cover] = partial.artwork
    assert (cover.kind, cover.url, cover.width, cover.height) == (
        ArtworkKind.FRONT,
        COVERS["cover_big"],
        500,
        500,
    )
    assert cover.thumbnail_url == COVERS["cover_medium"]


@pytest.mark.asyncio
async def test_track_carries_the_largest_cover_of_its_album() -> None:
    query = parse_query(TRACK_URL)
    found = adapter({API_TRACK: (200, with_covers(api_track(), nested=True))})

    partial = await found.lookup(query, context(query))

    assert [(cover.url, cover.width) for cover in partial.artwork] == [(COVERS["cover_xl"], 1000)]


def test_cover_falls_back_to_the_largest_rendition_and_needs_one() -> None:
    covers = models.Covers.model_validate(COVERS)

    [cover] = parse.artwork(covers, [], 2000)

    assert cover.url == COVERS["cover_xl"]
    assert parse.artwork(models.Covers(), [], None) == []


def test_album_search_prefers_the_hinted_release_type() -> None:
    artist = models.Named(name="Radiohead")
    types = {1: "single", 2: None, 3: "album", 4: "ep"}
    albums = [
        models.Album(id=n, title="Airbag", artist=artist, record_type=kind)
        for n, kind in types.items()
    ]
    tracks = [models.Track(id=5, title="Airbag", artist=artist)]

    def picked(*wanted: ReleaseType) -> int:
        key = RecordKey("Radiohead", "Airbag", hints=Hints(release_types=wanted))
        found = parse.pick(key, albums, EntityKind.ALBUM)
        assert found is not None
        return found.id

    assert picked() == 1
    assert picked(ReleaseType.ALBUM) == 3
    assert picked(ReleaseType.COMPILATION) == 2
    assert parse.pick(RecordKey("Radiohead", "Airbag"), tracks, EntityKind.TRACK) == tracks[0]


def test_track_search_prefers_the_hinted_album_and_length() -> None:
    artist = models.Named(name="Radiohead")
    tracks = [
        models.Track(id=1, title="Airbag", artist=artist, duration=100),
        models.Track(id=2, title="Airbag", artist=artist, album=models.Named(title="OK Computer")),
        models.Track(id=3, title="Airbag", artist=artist, duration=284),
    ]

    def picked(hints: Hints) -> int:
        found = parse.pick(RecordKey("Radiohead", "Airbag", hints=hints), tracks, EntityKind.TRACK)
        assert found is not None
        return found.id

    assert picked(Hints()) == 1
    assert picked(Hints(albums=("OK computer",))) == 2
    assert picked(Hints(duration=283)) == 3


def test_api_requests_ask_for_english_names() -> None:
    assert adapter({}).headers() == {"accept-language": "en"}


@pytest.mark.asyncio
async def test_forced_html_fallback_reads_the_page_through_trawl() -> None:
    scrapes: list[dict[str, object]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.deezer.com":
            return httpx.Response(403, content=refused())
        assert request.url.path == "/scrape"
        payload = json.loads(request.content)
        scrapes.append(payload)
        return httpx.Response(
            200,
            json={
                "url": TRACK_URL,
                "html": track_page().decode(),
                "statusCode": 200,
                "tier": 1,
                "sessionCached": False,
            },
        )

    config = LookupConfig.model_validate(
        {
            "sources": {"deezer": {"rate": 1000, "html_transports": ["browser"]}},
            "http": {"browser_backend": "trawl", "retries": 0, "escalation": ["browser"]},
        },
    )
    adapter = DeezerAdapter(config, HttpResources(transport=httpx.MockTransport(handle)))
    query = parse_query(TRACK_URL)
    try:
        partial = await adapter.lookup(query, context(query))
    finally:
        await adapter.aclose()

    (scrape,) = scrapes
    assert (scrape["url"], scrape.get("method")) == (TRACK_URL, None)
    assert scrape["maxTier"] == 3
    assert isinstance(partial.candidate, RecordCandidate)
    assert partial.candidate.title == "Paranoid Android"
