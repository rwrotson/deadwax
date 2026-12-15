import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import httpx
import pytest

from deadwax.core import (
    EntityKind,
    Link,
    LinkTarget,
    LookupContext,
    NotFoundError,
    Pass,
    Provenance,
    RateLimitedError,
    RecordCandidate,
    SourceError,
    SourceState,
    adapter_error,
)
from deadwax.sources import LookupConfig, parse_query
from deadwax.sources._http import HttpResources, Request, Response, ResponseCache, cache_key
from deadwax.sources.adapters.odesli import OdesliAdapter
from deadwax.sources.adapters.odesli.models import PageData
from deadwax.sources.adapters.odesli.parse import (
    check_page,
    page_data,
    page_url,
    partial,
    service_name,
)

SPOTIFY = "https://open.spotify.com/track/6LgJvl0Xdtc73RJ1mmpotq"
AMAZON = "https://music.amazon.com/albums/B01"
TIDAL = "https://listen.tidal.com/track/58990512"

# Page data in the shape song.link rendered on 2026-11-13; unmatched platforms have no URL.
PAGE_DATA = {
    "entityUniqueId": "spotify|song|6LgJvl0Xdtc73RJ1mmpotq",
    "pageUrl": "https://song.link/s/6LgJvl0Xdtc73RJ1mmpotq",
    "entityData": {
        "type": "song",
        "title": "Paranoid Android",
        "artistName": "Radiohead",
        "isrc": "GBAYE9701376",
    },
    "sections": [
        {"sectionId": "section|auto|albumArt", "title": "Paranoid Android"},
        {
            "sectionId": "section|auto|links|listen",
            "links": [
                {"platform": "spotify", "url": SPOTIFY, "show": True},
                {"platform": "appleMusic", "show": True},
                {"platform": "amazonMusic", "url": AMAZON, "show": True},
                {"platform": "tidal", "url": TIDAL, "show": False},
                {"platform": "yandex", "url": "spotify:track:x", "show": True},
            ],
        },
        {
            "sectionId": "section|auto|links|buy",
            "links": [
                {"platform": "itunes", "show": True},
                {"platform": "amazonStore", "url": "https://amazon.com/dp/B01", "show": True},
                {"platform": "spotify", "url": SPOTIFY, "show": True},
            ],
        },
    ],
}  # fmt: skip


def page(data: object) -> bytes:
    payload = json.dumps({"props": {"pageProps": data}, "page": "/[...pages]"})
    script = f'<script id="__NEXT_DATA__" type="application/json">{payload}</script>'
    return f"<html>{script}</html>".encode()


def adapter(requests: list[httpx.Request], body: bytes | None = None) -> OdesliAdapter:
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, content=body or page({"pageData": PAGE_DATA}))

    config = LookupConfig.model_validate(
        {"sources": {"odesli": {"rate": 1000}}, "http": {"escalation": []}},
    )
    return OdesliAdapter(config, HttpResources(transport=httpx.MockTransport(handler)))


@pytest.mark.asyncio
async def test_links_on_every_platform_from_a_curated_link() -> None:
    requests: list[httpx.Request] = []
    query = parse_query("Radiohead - Paranoid Android", EntityKind.TRACK)
    spotify = Link(
        service="spotify",
        url=SPOTIFY,
        target=LinkTarget.TRACK,
        sources=[Provenance(source="mb")],
    )

    found = await adapter(requests).lookup(query, LookupContext(query=query, links=[spotify]))

    # song.link's canonical Spotify track page; the embedded-URL form redirects
    # to /not-found (observed live on 2026-12-14).
    assert str(requests[0].url) == "https://song.link/s/6LgJvl0Xdtc73RJ1mmpotq"
    assert "Mozilla" in requests[0].headers["user-agent"]
    assert isinstance(found.candidate, RecordCandidate)
    assert (found.candidate.title, found.candidate.isrcs) == ("Paranoid Android", ["GBAYE9701376"])
    assert [(link.service, link.target) for link in found.links] == [
        ("spotify", LinkTarget.TRACK),
        ("amazon_music", LinkTarget.TRACK),
        ("amazon_store", LinkTarget.TRACK),
    ]
    assert found.links[0].sources[0].url == "https://song.link/s/6LgJvl0Xdtc73RJ1mmpotq"


@pytest.mark.asyncio
async def test_query_url_is_the_seed_and_albums_have_album_links() -> None:
    requests: list[httpx.Request] = []
    entity = {"type": "album", "title": "OK Computer", "artistName": "Radiohead",
              "upc": "634904078164"}  # fmt: skip
    album = PAGE_DATA | {"entityData": entity}
    query = parse_query("https://open.spotify.com/album/6dVIqQ8qmQ5GBnJ9shOYGE")

    found = await adapter(requests, page({"pageData": album})).lookup(
        query,
        LookupContext(query=query),
    )

    assert str(requests[0].url) == "https://album.link/s/6dVIqQ8qmQ5GBnJ9shOYGE"
    assert isinstance(found.candidate, RecordCandidate)
    assert (found.candidate.kind, found.candidate.upcs) == (EntityKind.ALBUM, ["634904078164"])
    assert {link.target for link in found.links} == {LinkTarget.ALBUM}


@pytest.mark.asyncio
async def test_without_a_streaming_url_there_is_nothing_to_expand() -> None:
    query = parse_query("Radiohead - Paranoid Android", EntityKind.TRACK)

    with pytest.raises(NotFoundError):
        await adapter([]).lookup(query, LookupContext(query=query))


def test_unknown_record_redirects_to_a_page_without_data() -> None:
    with pytest.raises(NotFoundError):
        page_data(page({}), "https://song.link/not-found")


@pytest.mark.parametrize(
    "body",
    [
        b"<html>Just text</html>",
        b'<script id="__NEXT_DATA__">broken</script>',
        page({"pageData": {"sections": "wrong"}}),
        page({}),
    ],
)
def test_unexpected_pages(body: bytes) -> None:
    with pytest.raises(SourceError):
        page_data(body, "https://song.link/x")


def error_page(status: int) -> bytes:
    return page(
        {"error": {"statusCode": status}, "cookies": {}, "pageData": {"facebookPixelId": "x"}}
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("old_status", [429, 502])
async def test_cached_error_page_is_refetched_without_a_new_cooldown(
    tmp_path: Path, old_status: int
) -> None:
    url = page_url(SPOTIFY)
    key = cache_key("odesli", Request("GET", url), ())
    requests: list[httpx.Request] = []
    source = adapter(requests)
    cache = source.resources.cache = ResponseCache(tmp_path / "cache.sqlite")
    await cache.put(key, Response(url, 200, error_page(old_status)), 3600)

    try:
        query = parse_query(SPOTIFY)
        context = LookupContext(query=query)
        for _ in range(2):
            assert (await source.lookup(query, context)).candidate is not None
        assert await cache.rate_limit_deadline("song.link") is None
        saved = await cache.get(key)
        assert saved is not None
        assert b"entityUniqueId" in saved.content
    finally:
        await source.aclose()
        cache.close()

    assert len(requests) == 1


@pytest.mark.asyncio
async def test_trawl_body_rate_limit_persists_and_expires(tmp_path: Path) -> None:
    started = datetime(2026, 12, 15, tzinfo=UTC)
    now = started
    requests: list[httpx.Request] = []
    url = page_url(SPOTIFY)
    key = cache_key("odesli", Request("GET", url), ())
    second_url = page_url(SPOTIFY.replace("6LgJvl0Xdtc73RJ1mmpotq", "A123"))
    config = LookupConfig.model_validate(
        {
            "http": {"browser_backend": "trawl"},
            "sources": {"odesli": {"rate": 10000, "html_transports": ["browser"]}},
        },
    )

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        content = error_page(429) if len(requests) == 1 else page({"pageData": PAGE_DATA})
        return httpx.Response(
            200,
            json={
                "url": "https://album.link/s/6LgJvl0Xdtc73RJ1mmpotq",
                "html": content.decode(),
                "statusCode": 200,
                "tier": 1,
            },
        )

    def current_time() -> datetime:
        return now

    def current_timestamp() -> float:
        return now.timestamp()

    location = tmp_path / "cache.sqlite"
    for first in (True, False):
        cache = ResponseCache(location, clock=current_timestamp)
        source = OdesliAdapter(
            config,
            HttpResources(cache=cache, transport=httpx.MockTransport(handle), now=current_time),
        )
        try:
            if first:
                with pytest.raises(RateLimitedError) as found:
                    await source.client.get_page(url, check_page)
                error = adapter_error("odesli", found.value).model_dump(mode="json")
                assert error["kind"] == "rate_limited"
                assert error["status"] == 429
                assert error["retry_at"] == "2026-12-15T00:15:00Z"
                assert await cache.get(key) is None
            else:
                with pytest.raises(RateLimitedError, match="asked to wait") as found:
                    await source.client.get_page(second_url, check_page)
                assert found.value.retry_at == started + timedelta(minutes=15)
                assert len(requests) == 1
                now += timedelta(minutes=15)
                assert (await source.client.get_page(url, check_page)).ok
                assert (await source.client.get_page(url, check_page)).ok
        finally:
            await source.aclose()
            cache.close()

    assert len(requests) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("http_status", "body_status"), [(200, 429), (429, 429), (200, 502), (200, 404)]
)
async def test_http_and_landing_page_errors_are_classified(
    tmp_path: Path, http_status: int, body_status: int
) -> None:
    now = datetime(2026, 12, 15, tzinfo=UTC)
    calls = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            http_status, content=error_page(body_status), headers={"retry-after": "120"}
        )

    config = LookupConfig.model_validate({"http": {"escalation": []}})
    cache = ResponseCache(tmp_path / "cache.sqlite", clock=now.timestamp)
    source = OdesliAdapter(
        config, HttpResources(cache=cache, transport=httpx.MockTransport(handle), now=lambda: now)
    )
    url = page_url(SPOTIFY)
    key = cache_key("odesli", Request("GET", url), ())
    exc_type = {429: RateLimitedError, 502: SourceError, 404: NotFoundError}[body_status]

    try:
        for _ in range(2):
            with pytest.raises(exc_type) as found:
                await source.client.get_page(url, check_page)
            if isinstance(found.value, RateLimitedError):
                assert found.value.retry_at == now + timedelta(seconds=120)
            elif body_status == 502:
                assert found.value.status == 502
        cached = await cache.get(key)
        if body_status == 404:
            assert cached is not None
            assert cached.status == 404
        else:
            assert cached is None
    finally:
        await source.aclose()
        cache.close()

    assert calls == (2 if body_status == 502 else 1)


def test_links_to_another_record_on_the_seed_provider_are_dropped() -> None:
    # song.link's page of Apple track 5027215 linked the instrumental 5027223 (2026-11-13).
    original = "https://geo.music.apple.com/de/album/_/5027229?i=5027215&mt=1&app=music"
    instrumental = "https://geo.music.apple.com/de/album/_/5027229?i=5027223&mt=1&app=music"
    deezer = "https://www.deezer.com/track/67629072"
    data = PageData.model_validate(
        {
            "entityUniqueId": "itunes|song|5027215",
            "entityData": {
                "type": "song",
                "id": "5027215",
                "provider": "itunes",
                "title": "Planet of the Blue",
                "artistName": "Billie Ray Martin",
            },
            "sections": [
                {
                    "links": [
                        {"platform": "appleMusic", "url": instrumental},
                        {"platform": "itunes", "url": original},
                        {"platform": "deezer", "url": deezer},
                    ],
                },
            ],
        },
    )

    links = partial(data).links

    assert [link.url for link in links] == [original, deezer]


def test_page_without_entity_has_links_only() -> None:
    data = page_data(page({"pageData": PAGE_DATA | {"entityData": None}}), "u")

    found = partial(data)

    assert found.candidate is None
    assert found.links[0].target is LinkTarget.TRACK


def test_ready_without_a_key() -> None:
    assert adapter([]).status().state is SourceState.READY
    assert adapter([]).pass_ is Pass.LINKS
    query = parse_query(SPOTIFY)
    assert adapter([]).resolves(query)
    assert not adapter([]).resolves(parse_query("Radiohead - Creep", EntityKind.TRACK))


def test_page_url_uses_the_canonical_spotify_page() -> None:
    # Live evidence from 2026-12-14: the embedded-URL path redirects tracks to
    # /not-found, song.link/s/<id> serves tracks and album.link/s/<id> serves
    # albums, and other services keep the quoted-URL form.
    track = "https://open.spotify.com/track/6LgJvl0Xdtc73RJ1mmpotq"
    intl = "https://open.spotify.com/intl-de/track/6LgJvl0Xdtc73RJ1mmpotq"
    album = "https://open.spotify.com/album/6dVIqQ8qmQ5GBnJ9shOYGE"
    apple = "https://geo.music.apple.com/de/album/_/5027229?i=5027215&mt=1&app=music"

    assert page_url(track) == "https://song.link/s/6LgJvl0Xdtc73RJ1mmpotq"
    assert page_url(intl) == "https://song.link/s/6LgJvl0Xdtc73RJ1mmpotq"
    assert page_url(album) == "https://album.link/s/6dVIqQ8qmQ5GBnJ9shOYGE"
    assert page_url(apple) == f"https://song.link/{quote(apple, safe='')}"


@pytest.mark.parametrize(
    ("platform", "service"),
    [("appleMusic", "apple_music"), ("amazonMusic", "amazon_music"), ("itunes", "itunes_store"),
     ("youtubeMusic", "youtube_music"), ("spotify", "spotify")],
)  # fmt: skip
def test_service_names(platform: str, service: str) -> None:
    assert service_name(platform) == service
