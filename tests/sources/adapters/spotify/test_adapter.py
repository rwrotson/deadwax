import base64
import json
import re
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from deadwax import Deadwax, ErrorKind
from deadwax.core import (
    AlbumQuery,
    ArtworkKind,
    EntityKind,
    Hints,
    IdKind,
    Link,
    LinkTarget,
    LookupContext,
    MetricKind,
    NotFoundError,
    Provenance,
    RecordCandidate,
    RecordIdentity,
    RecordKey,
    RelationKind,
    ReleaseType,
    Sourced,
    SourceError,
    SourceState,
    merge,
)
from deadwax.sources import CacheSettings, LookupConfig, parse_query
from deadwax.sources._http import HttpResources, open_cache
from deadwax.sources._search import pick_hit
from deadwax.sources.adapters.spotify import SpotifyAdapter
from deadwax.sources.adapters.spotify.models import Copyright, Image, SearchResults
from deadwax.sources.adapters.spotify.parse import (
    album_hits,
    artwork,
    copyright_line,
    track_hits,
)

API = "https://api.spotify.com/v1"
ARTIST = {
    "id": "a1",
    "name": "Radiohead",
    "external_urls": {"spotify": "https://open.spotify.com/artist/a1"},
}
ALBUM_REF = {
    "id": "al1",
    "name": "OK Computer",
    "href": f"{API}/albums/al1",
    "album_type": "album",
    "release_date": "1997-05-21",
    "artists": [ARTIST],
    "external_urls": {"spotify": "https://open.spotify.com/album/al1"},
    "images": [
        {"url": "https://i.scdn.co/image/640", "width": 640, "height": 640},
        {"url": "https://i.scdn.co/image/300", "width": 300, "height": 300},
        {"url": "https://i.scdn.co/image/64", "width": 64, "height": 64},
    ],
}
ALBUM = {
    **ALBUM_REF,
    "label": "XL Recordings",
    "popularity": 80,
    "copyrights": [
        {"text": "1997 XL Recordings Ltd", "type": "C"},
        {"text": "℗ 1997 XL Recordings Ltd", "type": "P"},
    ],
    "external_ids": {"upc": "634904078164"},
}


def track(track_id: str, name: str, **fields: object) -> dict[str, object]:
    return {
        "id": track_id,
        "name": name,
        "href": f"{API}/tracks/{track_id}",
        "artists": [ARTIST],
        "album": ALBUM_REF,
        "popularity": 70,
        "preview_url": None,
        "external_ids": {"isrc": "GBAYE9701376"},
        "external_urls": {"spotify": f"https://open.spotify.com/track/{track_id}"},
        **fields,
    }


TRACKS = {
    "t1": track("t1", "Paranoid Android", preview_url="https://p.scdn.co/mp3-preview/x"),
    "t2": track("t2", "Paranoid Android - Live", external_ids={}),
}


class Server:
    def __init__(self, token_status: int = 200, *, only_live: bool = False) -> None:
        self.token_status = token_status
        self.only_live = only_live
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if request.url.host == "accounts.spotify.com":
            if self.token_status != 200:
                return httpx.Response(self.token_status, json={"error": "invalid_client"})
            return httpx.Response(200, json={"access_token": "abc", "expires_in": 3600})
        assert request.headers["authorization"] == "Bearer abc"
        if path.startswith("/v1/tracks/"):
            found = TRACKS.get(path.rsplit("/", 1)[1])
            return httpx.Response(200, json=found) if found else httpx.Response(404)
        if path == "/v1/albums/al1":
            return httpx.Response(200, json=ALBUM)
        if path == "/v1/search":
            return self.search(request.url.params["q"], request.url.params["type"])
        return httpx.Response(404)

    def search(self, q: str, kind: str) -> httpx.Response:
        if kind == "album":
            return httpx.Response(200, json={"albums": {"items": [None, ALBUM_REF]}})
        if q.startswith("isrc:"):
            return httpx.Response(200, json={"tracks": {"items": [TRACKS["t1"]]}})
        if "Nothing" in q:
            return httpx.Response(200, json={"tracks": {"items": []}})
        live_only = self.only_live or "Live" in q
        items = [TRACKS["t2"]] if live_only else [TRACKS["t2"], TRACKS["t1"]]
        return httpx.Response(200, json={"tracks": {"items": items}})


def config(**changes: object) -> LookupConfig:
    return LookupConfig.model_validate(
        {
            "sources": {"spotify": {"rate": 1000, "client_id": "id", "client_secret": "secret"}},
            "http": {"retries": 0, "escalation": []},
            **changes,
        },
    )


def make(server: Server, settings: LookupConfig | None = None) -> SpotifyAdapter:
    resources = HttpResources(transport=httpx.MockTransport(server))
    return SpotifyAdapter(settings or config(), resources)


def context(text: str, kind: EntityKind, **identity: object) -> LookupContext:
    return LookupContext(
        query=parse_query(text, kind),
        identity=RecordIdentity.model_validate(identity),
    )


@pytest.mark.asyncio
async def test_track_by_search_with_album_facts() -> None:
    server = Server()
    adapter = make(server)
    found = context("Radiohead - Paranoid Android", EntityKind.TRACK)

    partial = await adapter.lookup(found.query, found)
    await adapter.aclose()

    token = server.requests[0]
    assert token.method == "POST"
    assert token.content == b"grant_type=client_credentials"
    assert token.headers["authorization"] == "Basic " + base64.b64encode(b"id:secret").decode()
    search = server.requests[1].url.params
    assert search["q"] == 'track:"Paranoid Android" artist:"Radiohead"'
    assert search["limit"] == "10"
    assert [r.url.path for r in server.requests[2:]] == ["/v1/tracks/t1", "/v1/albums/al1"]

    candidate = partial.candidate
    assert isinstance(candidate, RecordCandidate)
    assert (candidate.artist, candidate.title, candidate.date) == (
        "Radiohead",
        "Paranoid Android",
        "1997-05-21",
    )
    assert candidate.isrcs == ["GBAYE9701376"]
    assert candidate.ids == {IdKind.SPOTIFY: "t1"}
    assert [label.name for label in candidate.labels] == ["XL Recordings"]
    assert candidate.copyrights == ["© 1997 XL Recordings Ltd", "℗ 1997 XL Recordings Ltd"]
    assert [(m.kind, m.value, m.scale) for m in partial.metrics] == [
        (MetricKind.POPULARITY, 70, 100),
    ]
    assert [(link.target, link.url) for link in partial.links] == [
        (LinkTarget.TRACK, "https://open.spotify.com/track/t1"),
        (LinkTarget.ALBUM, "https://open.spotify.com/album/al1"),
        (LinkTarget.ARTIST, "https://open.spotify.com/artist/a1"),
    ]
    assert partial.links[0].preview_url == "https://p.scdn.co/mp3-preview/x"


@pytest.mark.asyncio
async def test_live_query_picks_the_live_track() -> None:
    adapter = make(Server())
    found = context("Radiohead - Paranoid Android (Live)", EntityKind.TRACK)

    partial = await adapter.lookup(found.query, found)
    await adapter.aclose()

    assert isinstance(partial.candidate, RecordCandidate)
    assert partial.candidate.title == "Paranoid Android - Live"
    assert partial.candidate.isrcs == []


@pytest.mark.asyncio
async def test_merge_drops_another_version() -> None:
    adapter = make(Server(only_live=True))
    query = parse_query("Radiohead - Paranoid Android", EntityKind.TRACK)

    partial = await adapter.lookup(query, LookupContext(query=query))
    await adapter.aclose()
    dossier = merge(query, [partial], generated_at=datetime.now(UTC))

    assert not dossier.links
    assert not dossier.metrics
    assert [r.kind for r in dossier.relations] == [RelationKind.OTHER_VERSION]
    assert [d.field for d in dossier.identity.discrepancies] == ["version"]


@pytest.mark.asyncio
async def test_url_query_reads_the_track() -> None:
    server = Server()
    adapter = make(server)
    query = parse_query("https://open.spotify.com/track/t1")

    assert adapter.resolves(query)
    partial = await adapter.lookup(query, LookupContext(query=query))
    await adapter.aclose()

    assert [r.url.path for r in server.requests[1:]] == ["/v1/tracks/t1", "/v1/albums/al1"]
    assert partial.candidate is not None
    assert partial.candidate.ids == {IdKind.SPOTIFY: "t1"}


@pytest.mark.asyncio
async def test_known_link_and_isrc_skip_the_search() -> None:
    server = Server()
    adapter = make(server)
    linked = context("Radiohead - Paranoid Android", EntityKind.TRACK).model_copy(
        update={
            "links": [
                Link(
                    service="spotify",
                    url="https://open.spotify.com/album/al1",
                    target=LinkTarget.ALBUM,
                    sources=[Provenance(source="musicbrainz")],
                ),
                Link(
                    service="spotify",
                    url="https://open.spotify.com/track/t1",
                    target=LinkTarget.TRACK,
                    sources=[Provenance(source="musicbrainz")],
                ),
            ],
        },
    )
    by_isrc = context(
        "Radiohead - Paranoid Android",
        EntityKind.TRACK,
        isrcs=[{"value": "GBAYE9701376", "sources": [{"source": "musicbrainz"}]}],
    )

    await adapter.lookup(linked.query, linked)
    await adapter.lookup(by_isrc.query, by_isrc)
    await adapter.aclose()

    paths = [(r.url.path, r.url.params.get("q")) for r in server.requests[1:]]
    assert paths == [
        ("/v1/tracks/t1", None),
        ("/v1/albums/al1", None),
        ("/v1/search", "isrc:GBAYE9701376"),
        ("/v1/tracks/t1", None),
        ("/v1/albums/al1", None),
    ]
    assert len([r for r in server.requests if r.url.host == "accounts.spotify.com"]) == 1


@pytest.mark.asyncio
async def test_codes_without_a_key_take_the_first_hit() -> None:
    server = Server()
    adapter = make(server)
    query = parse_query("https://open.spotify.com/intl-de/album/zz")
    found = LookupContext(
        query=query.model_copy(update={"ids": {}}),
        identity=RecordIdentity(
            upcs=[Sourced(value="634904078164", sources=[Provenance(source="musicbrainz")])],
        ),
    )

    partial = await adapter.lookup(found.query, found)
    await adapter.aclose()

    assert server.requests[1].url.params["q"] == "upc:634904078164"
    assert partial.candidate is not None
    assert partial.candidate.kind is EntityKind.ALBUM
    assert partial.candidate.upcs == ["634904078164"]
    assert [m.scope for m in partial.metrics] == ["release"]


@pytest.mark.asyncio
async def test_album_by_search() -> None:
    server = Server()
    adapter = make(server)
    found = context("Radiohead - OK Computer", EntityKind.ALBUM)

    partial = await adapter.lookup(found.query, found)
    await adapter.aclose()

    assert server.requests[1].url.params["q"] == 'album:"OK Computer" artist:"Radiohead"'
    assert partial.candidate is not None
    assert partial.candidate.ids == {IdKind.SPOTIFY: "al1"}
    assert [link.target for link in partial.links] == [LinkTarget.ALBUM, LinkTarget.ARTIST]


@pytest.mark.asyncio
async def test_not_found() -> None:
    adapter = make(Server())
    found = context("Radiohead - Nothing", EntityKind.TRACK)
    missing = LookupContext(query=parse_query("https://open.spotify.com/track/zz"))

    with pytest.raises(NotFoundError, match="no matching Spotify track"):
        await adapter.lookup(found.query, found)
    with pytest.raises(NotFoundError):
        await adapter.lookup(missing.query, missing)
    url_only = LookupContext(query=parse_query("https://example.org/x"))
    with pytest.raises(NotFoundError, match="neither"):
        await adapter.lookup(url_only.query, url_only)
    await adapter.aclose()


@pytest.mark.asyncio
async def test_rejected_credentials() -> None:
    adapter = make(Server(token_status=400))
    found = context("Radiohead - Paranoid Android", EntityKind.TRACK)

    with pytest.raises(SourceError, match="refused the client credentials"):
        await adapter.lookup(found.query, found)
    await adapter.aclose()


@pytest.mark.asyncio
async def test_missing_token_endpoint_is_not_found() -> None:
    adapter = make(Server(token_status=404))
    found = context("Radiohead - Paranoid Android", EntityKind.TRACK)

    with pytest.raises(NotFoundError):
        await adapter.lookup(found.query, found)
    await adapter.aclose()


@pytest.mark.asyncio
async def test_only_cache_misses_fetch_a_token_and_tokens_stay_off_disk(tmp_path: Path) -> None:
    settings = config(cache={"path": str(tmp_path / "cache.sqlite")})
    cache = open_cache(CacheSettings(path=tmp_path / "cache.sqlite"))
    assert cache is not None
    server = Server()
    found = context("Radiohead - Paranoid Android", EntityKind.TRACK)

    async def look_up(found: LookupContext) -> None:
        resources = HttpResources(cache=cache, transport=httpx.MockTransport(server))
        adapter = SpotifyAdapter(settings, resources)
        try:
            await adapter.lookup(found.query, found)
        finally:
            await adapter.aclose()

    try:
        await look_up(found)
        assert [request.url.host for request in server.requests].count("accounts.spotify.com") == 1
        server.requests.clear()
        deadline = datetime.now(UTC).timestamp() + 600
        await cache.extend_rate_limit("api.spotify.com", deadline)
        server.token_status = 401
        await look_up(found)
        assert not server.requests
        assert await cache.rate_limit_deadline("api.spotify.com") == deadline
        await cache.clear_rate_limit("api.spotify.com", deadline)

        server.token_status = 200
        await look_up(context("https://open.spotify.com/track/t2", EntityKind.TRACK))
        assert [request.url.host for request in server.requests] == [
            "accounts.spotify.com",
            "api.spotify.com",
        ]
    finally:
        cache.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("host", ["accounts.spotify.com", "api.spotify.com"])
async def test_rate_limit_blocks_a_fresh_deadwax_before_authorization(
    tmp_path: Path, host: str
) -> None:
    settings = config(
        cache={"path": tmp_path / "cache.sqlite"},
        http={"retries": 1, "escalation": []},
    )
    server = Server()
    requests: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.host)
        if request.url.host == host:
            return httpx.Response(429, headers={"Retry-After": "600"})
        return server(request)

    query = parse_query("https://open.spotify.com/track/t1", EntityKind.TRACK)
    for expected in (
        ["accounts.spotify.com"]
        if host == "accounts.spotify.com"
        else ["accounts.spotify.com", host],
        [],
    ):
        requests.clear()
        async with Deadwax(settings, transport=httpx.MockTransport(respond)) as client:
            dossier = await client.lookup(query, include=["spotify"])
        assert requests == expected
        assert len(dossier.errors) == 1
        error = dossier.errors[0]
        assert error.kind is ErrorKind.RATE_LIMITED
        wait = re.fullmatch(r"asked to wait (\d+) s", error.reason)
        assert wait is not None
        assert 0 < int(wait[1]) <= 600
        assert error.url is not None
        assert httpx.URL(error.url).host == host


def test_missing_credentials_skip_the_source() -> None:
    adapter = SpotifyAdapter(
        LookupConfig.model_validate({"sources": {"spotify": {"client_id": "id"}}}),
        HttpResources(),
    )

    status = adapter.status()

    assert status.state is SourceState.MISSING_CREDENTIAL
    assert status.detail == "needs sources.spotify.client_id and sources.spotify.client_secret"


def test_copyright_marks() -> None:
    assert copyright_line(Copyright(text="2000 Label", type="P")) == "℗ 2000 Label"
    assert copyright_line(Copyright(text="(C) 2000 Label", type="C")) == "(C) 2000 Label"
    assert copyright_line(Copyright(text=" 2000 Label ")) == "2000 Label"


def test_search_items_may_be_null() -> None:
    body = json.dumps({"tracks": {"items": [None]}})

    assert track_hits(SearchResults.model_validate_json(body)) == []


@pytest.mark.asyncio
async def test_isrc_of_the_query_finds_the_track() -> None:
    server = Server()
    adapter = make(server)
    query = parse_query("Radiohead - Paranoid Android", EntityKind.TRACK, isrc="GBAYE9701376")

    partial = await adapter.lookup(query, LookupContext(query=query))
    await adapter.aclose()

    searches = [r.url.params["q"] for r in server.requests if r.url.path == "/v1/search"]
    assert searches == ["isrc:GBAYE9701376"]
    assert partial.candidate is not None
    assert partial.candidate.ids == {IdKind.SPOTIFY: "t1"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("minimum", "url", "size"),
    [
        (None, "https://i.scdn.co/image/640", 640),
        (250, "https://i.scdn.co/image/300", 300),
        (1000, "https://i.scdn.co/image/640", 640),
    ],
)
async def test_album_cover_is_the_smallest_image_that_reaches_the_minimum(
    minimum: int | None,
    url: str,
    size: int,
) -> None:
    adapter = make(Server())
    found = context("Radiohead - OK Computer", EntityKind.ALBUM)

    partial = await adapter.lookup(
        found.query, found.model_copy(update={"artwork_min_size": minimum})
    )
    await adapter.aclose()

    [cover] = partial.artwork
    assert (cover.kind, cover.url, cover.width, cover.height) == (
        ArtworkKind.FRONT,
        url,
        size,
        size,
    )
    assert cover.thumbnail_url == "https://i.scdn.co/image/300"


def test_artwork_without_images_is_empty_and_unsized_images_have_no_thumbnail() -> None:
    [cover] = artwork([Image(url="https://i.scdn.co/image/x")], [], None)

    assert (cover.width, cover.thumbnail_url) == (None, None)
    assert artwork([], [], None) == []


def test_album_hits_rank_by_year_and_type() -> None:
    listed = [
        ALBUM_REF | {"href": "/reissue", "release_date": "2017"},
        ALBUM_REF | {"href": "/original"},
        ALBUM_REF | {"href": "/single", "album_type": "single", "release_date": None},
    ]
    hits = album_hits(SearchResults.model_validate({"albums": {"items": listed}}))

    def picked(hints: Hints) -> str | None:
        hit = pick_hit(RecordKey("Radiohead", "OK Computer", EntityKind.ALBUM, hints=hints), hits)
        return None if hit is None else hit.url

    assert picked(Hints()) == "/reissue"
    assert picked(Hints(year=1997)) == "/original"
    assert picked(Hints(release_types=(ReleaseType.EP,))) == "/single"


@pytest.mark.asyncio
async def test_a_barcode_of_the_query_is_searched_first() -> None:
    server = Server()
    adapter = make(server)
    query = AlbumQuery(artist="Radiohead", title="OK Computer", barcode="6 34904-07816 4")
    missing = AlbumQuery(artist="Radiohead", title="Missing", barcode="111")
    upcs = [Sourced(value="222", sources=[])]

    await adapter.lookup(query, LookupContext(query=query))
    with pytest.raises(NotFoundError):
        await adapter.lookup(
            missing,
            LookupContext(query=missing, identity=RecordIdentity(upcs=upcs)),
        )
    await adapter.aclose()

    searches = [r.url.params["q"] for r in server.requests if r.url.path == "/v1/search"]
    assert searches == [
        "upc:634904078164",
        "upc:111",
        "upc:222",
        'album:"Missing" artist:"Radiohead"',
    ]


def test_track_hits_rank_by_album_year_and_length() -> None:
    single = ALBUM_REF | {"name": "Paranoid Android", "release_date": "1998"}
    listed = [
        track("a", "Paranoid Android", album=None),
        track("b", "Paranoid Android", album=single, duration_ms=100000),
        track("c", "Paranoid Android", duration_ms=387000),
    ]
    hits = track_hits(SearchResults.model_validate({"tracks": {"items": listed}}))

    def picked(hints: Hints) -> int:
        key = RecordKey("Radiohead", "Paranoid Android", EntityKind.TRACK, hints=hints)
        hit = pick_hit(key, hits)
        assert hit is not None
        return hits.index(hit)

    assert picked(Hints()) == 0
    assert picked(Hints(albums=("OK Computer",))) == 2
    assert picked(Hints(year=1998)) == 1
    assert picked(Hints(duration=386)) == 2


@pytest.mark.asyncio
async def test_a_failed_album_keeps_the_track() -> None:
    class NoAlbums(Server):
        def __call__(self, request: httpx.Request) -> httpx.Response:
            if request.url.path.startswith("/v1/albums/"):
                return httpx.Response(500)
            return super().__call__(request)

    adapter = make(NoAlbums())
    found = context("Radiohead - Paranoid Android", EntityKind.TRACK)

    partial = await adapter.lookup(found.query, found)
    await adapter.aclose()

    assert isinstance(partial.candidate, RecordCandidate)
    assert partial.candidate.title == "Paranoid Android"
    assert len(partial.errors) == 1


@pytest.mark.asyncio
async def test_a_server_error_does_not_blame_the_credentials() -> None:
    adapter = make(Server(token_status=500))
    found = context("Radiohead - Paranoid Android", EntityKind.TRACK)

    with pytest.raises(SourceError, match="HTTP 500") as raised:
        await adapter.lookup(found.query, found)
    await adapter.aclose()

    assert "credentials" not in str(raised.value)
