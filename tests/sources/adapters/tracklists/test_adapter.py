import json
from pathlib import Path

import httpx
import pytest

from deadwax import ErrorKind, RelationKind, TrackQuery, UnresolvedQuery
from deadwax.sources import PerSourceSettings, TracklistsSettings
from deadwax.sources.config import Escalation, HttpSettings, LookupConfig
from deadwax.sources.lookup import lookup

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "tracklists"


@pytest.mark.asyncio
async def test_search_track_and_verified_set() -> None:
    search = (FIXTURES / "search.html").read_bytes()
    track = (FIXTURES / "tracklists.html").read_bytes()
    dj_set = (FIXTURES / "set.html").read_bytes()
    config = LookupConfig(
        sources=PerSourceSettings(
            tracklists=TracklistsSettings(rate=1000, html_transports=(Escalation.HTTPX,)),
        ),
    )

    def respond(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            assert b"search_selection=2" in request.content
            return httpx.Response(200, content=search)
        return httpx.Response(200, content=dj_set if "/tracklist/" in request.url.path else track)

    dossier = await lookup(
        TrackQuery(artist="Daft Punk", title="One More Time"),
        config,
        include=["tracklists"],
        transport=httpx.MockTransport(respond),
    )
    assert not dossier.errors
    mix = next(item for item in dossier.relations if item.kind is RelationKind.MIX)
    assert mix.target.artist == "Eric Hamilton"
    assert mix.target.date == "2026-11-11"
    neighbours = [item for item in dossier.relations if item.kind is RelationKind.CO_PLAYED]
    assert {item.note for item in neighbours} == {"before", "after"}
    assert all(item.sources[0].url for item in dossier.relations)


@pytest.mark.asyncio
async def test_missing_track() -> None:
    config = LookupConfig(
        sources=PerSourceSettings(
            tracklists=TracklistsSettings(html_transports=(Escalation.HTTPX,)),
        ),
    )
    dossier = await lookup(
        TrackQuery(artist="Daft Punk", title="One More Time"),
        config,
        include=["tracklists"],
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, content=b"<html></html>"),
        ),
    )
    assert dossier.errors[0].kind is ErrorKind.NOT_FOUND


@pytest.mark.asyncio
async def test_blocked_page() -> None:
    config = LookupConfig(
        sources=PerSourceSettings(
            tracklists=TracklistsSettings(html_transports=(Escalation.HTTPX,)),
        ),
    )
    dossier = await lookup(
        TrackQuery(artist="Daft Punk", title="One More Time"),
        config,
        include=["tracklists"],
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                403,
                headers={"cf-mitigated": "challenge"},
                text="Just a moment... Cloudflare",
            ),
        ),
    )
    assert dossier.errors[0].kind is ErrorKind.BLOCKED


@pytest.mark.asyncio
async def test_generic_page_is_blocked() -> None:
    search = (FIXTURES / "search.html").read_bytes()
    generic = (FIXTURES / "generic.html").read_bytes()
    config = LookupConfig(
        sources=PerSourceSettings(
            tracklists=TracklistsSettings(html_transports=(Escalation.HTTPX,)),
        ),
    )

    def respond(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, content=search)
        return httpx.Response(206, content=generic)

    dossier = await lookup(
        TrackQuery(artist="Daft Punk", title="One More Time"),
        config,
        include=["tracklists"],
        transport=httpx.MockTransport(respond),
    )
    assert dossier.errors[0].kind is ErrorKind.BLOCKED
    assert "1001Tracklists captcha" in dossier.errors[0].reason


@pytest.mark.asyncio
async def test_shell_page_is_refused() -> None:
    search = (FIXTURES / "search.html").read_bytes()
    # The shell the site serves instead of a track page: title and heading, no sections.
    shell = b'<html><body><h1 id="pageTitle"><a href="/artist/daft-punk/">Daft Punk</a>'
    config = LookupConfig(
        sources=PerSourceSettings(
            tracklists=TracklistsSettings(html_transports=(Escalation.HTTPX,)),
        ),
    )

    def respond(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, content=search)
        return httpx.Response(200, content=shell)

    dossier = await lookup(
        TrackQuery(artist="Daft Punk", title="One More Time"),
        config,
        include=["tracklists"],
        transport=httpx.MockTransport(respond),
    )
    assert dossier.errors[0].kind is ErrorKind.FAILED
    assert "required page state missing" in dossier.errors[0].reason


@pytest.mark.asyncio
async def test_another_version_adds_no_set_relations() -> None:
    track = (FIXTURES / "tracklists.html").read_bytes()
    config = LookupConfig(
        sources=PerSourceSettings(
            tracklists=TracklistsSettings(html_transports=(Escalation.HTTPX,)),
        ),
    )
    dossier = await lookup(
        TrackQuery(artist="Daft Punk", title="One More Time (Extended Mix)"),
        config,
        include=["tracklists"],
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=track)),
    )
    assert not dossier.relations
    assert dossier.errors[0].kind is ErrorKind.NOT_FOUND


@pytest.mark.asyncio
async def test_direct_track_url_needs_no_search() -> None:
    track = (FIXTURES / "tracklists.html").read_bytes()
    dj_set = (FIXTURES / "set.html").read_bytes()
    config = LookupConfig(
        sources=PerSourceSettings(
            tracklists=TracklistsSettings(rate=1000, html_transports=(Escalation.HTTPX,)),
        ),
    )

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        return httpx.Response(200, content=dj_set if "/tracklist/" in request.url.path else track)

    dossier = await lookup(
        UnresolvedQuery(
            url="https://www.1001tracklists.com/track/j4rvgx/daft-punk-one-more-time/index.html",
        ),
        config,
        include=["tracklists"],
        transport=httpx.MockTransport(respond),
    )
    assert any(item.kind is RelationKind.MIX for item in dossier.relations)


@pytest.mark.asyncio
@pytest.mark.parametrize("readable", [1, 0])
async def test_a_failed_set_keeps_the_others(readable: int) -> None:
    track = (FIXTURES / "tracklists.html").read_bytes()
    dj_set = (FIXTURES / "set.html").read_bytes()
    sets: list[str] = []
    config = LookupConfig.model_validate(
        {
            "http": {"retries": 0},
            "sources": {"tracklists": {"rate": 1000, "html_transports": ["httpx"]}},
        }
    )

    def respond(request: httpx.Request) -> httpx.Response:
        if "/tracklist/" not in request.url.path:
            return httpx.Response(200, content=track)
        sets.append(request.url.path)
        if len(sets) > readable:
            return httpx.Response(403, headers={"cf-mitigated": "challenge"})
        return httpx.Response(200, content=dj_set)

    dossier = await lookup(
        UnresolvedQuery(
            url="https://www.1001tracklists.com/track/j4rvgx/daft-punk-one-more-time/index.html",
        ),
        config,
        include=["tracklists"],
        transport=httpx.MockTransport(respond),
    )

    assert len(sets) > 1
    mixes = [item for item in dossier.relations if item.kind is RelationKind.MIX]
    assert len(mixes) == readable
    assert {error.kind for error in dossier.errors} == {ErrorKind.BLOCKED}


def trawl_page(url: str, content: bytes) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "url": url,
            "html": content.decode(),
            "statusCode": 200,
            "tier": 1,
            "sessionCached": False,
        },
    )


@pytest.mark.asyncio
async def test_search_form_post_carries_the_derived_session() -> None:
    sessions: list[httpx.Request] = []
    scrapes: list[dict[str, object]] = []
    search = (FIXTURES / "search.html").read_bytes()
    track = (FIXTURES / "tracklists.html").read_bytes()
    dj_set = (FIXTURES / "set.html").read_bytes()

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/sessions":
            sessions.append(request)
            return httpx.Response(201, json={"id": "deadwax-tracklists-search"})
        assert request.url.path == "/scrape"
        payload = json.loads(request.content)
        scrapes.append(payload)
        url = str(payload["url"])
        if payload.get("method") == "POST":
            return trawl_page(url, search)
        return trawl_page(url, dj_set if "/tracklist/" in url else track)

    config = LookupConfig(
        sources=PerSourceSettings(
            tracklists=TracklistsSettings(rate=1000, html_transports=(Escalation.BROWSER,)),
        ),
        http=HttpSettings(
            browser_backend="trawl",
            retries=0,
            escalation=(Escalation.BROWSER,),
        ),
    )
    dossier = await lookup(
        TrackQuery(artist="Daft Punk", title="One More Time"),
        config,
        include=["tracklists"],
        transport=httpx.MockTransport(handle),
    )

    (session,) = sessions
    assert json.loads(session.content) == {"id": "deadwax-tracklists-search"}
    post, *reads = scrapes
    assert (post["url"], post["method"]) == (
        "https://www.1001tracklists.com/search/result.php",
        "POST",
    )
    assert post["headers"] == {"content-type": "application/x-www-form-urlencoded"}
    assert post["body"] == "main_search=Daft+Punk+One+More+Time&search_selection=2"
    assert (post["sessionId"], post["maxTier"], post["skipHttp"]) == (
        "deadwax-tracklists-search",
        3,
        True,
    )
    assert reads
    assert all("method" not in read for read in reads)
    assert any(item.kind is RelationKind.MIX for item in dossier.relations)
