from pathlib import Path

import httpx
import pytest

from deadwax import (
    AlbumQuery,
    EntityKind,
    ErrorKind,
    HttpSettings,
    LookupConfig,
    Provenance,
    ReviewLink,
    TextKind,
)
from deadwax.core import BlockedError, LookupContext, NotFoundError, RecordCandidate, RecordKey
from deadwax.sources._http import HttpResources
from deadwax.sources.adapters.pitchfork import PitchforkAdapter, parse

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "pitchfork"

REVIEW = b"""
<h1 data-testid="ContentHeaderHed">Monomania</h1>
<ul class="SplitScreenContentHeaderArtistWrapper-jwNVF"><li>Deerhunter</li></ul>
<div class="body__inner-container"><p>Deerhunter lose some gloom and gain a roar.</p></div>
"""


@pytest.mark.parametrize("selector", ["body__inner-container", "contents"])
def test_pitchfork_page(selector: str) -> None:
    page = f"""
    <h1>Untrue</h1><span class="artist">Burial</span>
    <div class="{selector}"><p>First paragraph.</p><p>Second paragraph.</p></div>
    <a rel="author">A Critic</a><meta itemprop="ratingValue" content="8.5">
    """.encode()
    key = RecordKey(kind=EntityKind.ALBUM, artist="Burial", title="Untrue")

    result = parse.review(page, "https://pitchfork.com/reviews/albums/example/", key)

    assert result is not None
    candidate, review = result
    assert candidate.title == "Untrue"
    assert review.kind is TextKind.REVIEW
    assert review.body == "First paragraph.\n\nSecond paragraph."
    assert review.publication == "Pitchfork"
    assert review.sources[0].source == "pitchfork"
    assert review.sources[0].url == "https://pitchfork.com/reviews/albums/example/"


def test_pitchfork_rejects_other_version() -> None:
    page = (
        b"<h1>Untrue (Live)</h1><span class='artist'>Burial</span><article><p>Review.</p></article>"
    )
    key = RecordKey(kind=EntityKind.ALBUM, artist="Burial", title="Untrue")

    assert parse.review(page, "https://pitchfork.com/reviews/albums/example/", key) is None


def test_current_pitchfork_markup() -> None:
    page = b"""
    <h1 data-testid="ContentHeaderHed">Amnesiac</h1>
    <ul class="SplitScreenContentHeaderArtistWrapper-jwNVF"><li>Radiohead</li></ul>
    <div class="body__inner-container"><p>A full review paragraph.</p></div>
    <script>window.__PRELOADED_STATE__ = {"transformed":{"review":{
    "headerProps":{"musicRating":{"score":9}}}}};</script>
    """
    key = RecordKey(kind=EntityKind.ALBUM, artist="Radiohead", title="Amnesiac")

    result = parse.review(page, "https://pitchfork.com/reviews/albums/6659-amnesiac/", key)

    assert result is not None
    assert result[1].body == "A full review paragraph."
    assert result[1].rating is not None
    assert result[1].rating.value == 9


def test_pitchfork_search_page_reads_review_rows() -> None:
    page = (FIXTURES / "pages" / "search_monomania.html").read_bytes()

    hits = parse.search_hits(page)

    assert [(hit.key.kind, hit.key.artist, hit.key.title, hit.url) for hit in hits] == [
        (
            EntityKind.ALBUM,
            "Deerhunter",
            "Monomania",
            "/reviews/albums/17966-deerhunter-monomania/",
        ),
        (EntityKind.TRACK, "Deerhunter", '"Monomania"', "/reviews/tracks/15231-monomania/"),
    ]


def test_search_hits_skip_rows_without_a_review_url() -> None:
    page = b"""
    <div class="summary-item"><a class="summary-item__hed-link" href="/news/example/">
    <h3 class="summary-item__hed">A news headline</h3></a>
    <div class="summary-item__sub-hed">Deerhunter</div></div>
    <div class="summary-item"><a class="summary-item__hed-link" href="/reviews/albums/example/">
    <h3 class="summary-item__hed"></h3></a></div>
    """

    assert parse.search_hits(page) == []


@pytest.mark.asyncio
async def test_blocked_pitchfork_page() -> None:
    url = "https://pitchfork.com/reviews/albums/example/"
    query = AlbumQuery(artist="Burial", title="Untrue")
    context = LookupContext(
        query=query,
        review_links=[ReviewLink(url=url, sources=[Provenance(source="test", url=url)])],
    )
    config = LookupConfig(http=HttpSettings(escalation=(), retries=0))
    transport = httpx.MockTransport(
        lambda _: httpx.Response(403, text="<title>Just a moment...</title>"),
    )
    adapter = PitchforkAdapter(config, HttpResources(transport=transport))

    try:
        with pytest.raises(BlockedError):
            await adapter.lookup(query, context)
    finally:
        await adapter.aclose()


@pytest.mark.asyncio
async def test_a_blocked_review_keeps_the_other_linked_page() -> None:
    blocked = "https://pitchfork.com/reviews/albums/blocked/"
    readable = "https://pitchfork.com/reviews/albums/example/"

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "pitchfork.com"
        if request.url.path == "/reviews/albums/blocked/":
            return httpx.Response(403, text="<title>Just a moment...</title>")
        assert request.url.path == "/reviews/albums/example/"
        return httpx.Response(200, content=REVIEW)

    query = AlbumQuery(artist="Deerhunter", title="Monomania")
    context = LookupContext(
        query=query,
        review_links=[
            ReviewLink(url=url, sources=[Provenance(source="test", url=url)])
            for url in (blocked, readable)
        ],
    )
    config = LookupConfig(http=HttpSettings(escalation=(), retries=0))
    adapter = PitchforkAdapter(config, HttpResources(transport=httpx.MockTransport(respond)))

    partial = await adapter.lookup(query, context)
    await adapter.aclose()

    assert [text.body for text in partial.texts] == ["Deerhunter lose some gloom and gain a roar."]
    assert [error.kind for error in partial.errors] == [ErrorKind.BLOCKED]


@pytest.mark.asyncio
async def test_a_linked_review_needs_no_search() -> None:
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.url.host == "pitchfork.com"
        assert request.url.path == "/reviews/albums/17966-deerhunter-monomania/"
        return httpx.Response(200, content=REVIEW)

    query = AlbumQuery(artist="Deerhunter", title="Monomania")
    url = "https://pitchfork.com/reviews/albums/17966-deerhunter-monomania/"
    context = LookupContext(
        query=query,
        review_links=[ReviewLink(url=url, sources=[Provenance(source="test", url=url)])],
    )
    config = LookupConfig(http=HttpSettings(escalation=(), retries=0))
    adapter = PitchforkAdapter(config, HttpResources(transport=httpx.MockTransport(respond)))

    partial = await adapter.lookup(query, context)
    await adapter.aclose()

    assert [text.publication for text in partial.texts] == ["Pitchfork"]
    assert [request.url.host for request in requests] == ["pitchfork.com"]


@pytest.mark.asyncio
async def test_pitchfork_search_by_name() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "pitchfork.com"
        if request.url.path == "/search/":
            assert request.url.params["q"] == "Deerhunter - Monomania"
            page = (FIXTURES / "pages" / "search_monomania.html").read_bytes()
            return httpx.Response(200, content=page)
        assert request.url.path == "/reviews/albums/17966-deerhunter-monomania/"
        return httpx.Response(200, content=REVIEW)

    query = AlbumQuery(artist="Deerhunter", title="Monomania")
    config = LookupConfig(http=HttpSettings(escalation=(), retries=0))
    adapter = PitchforkAdapter(config, HttpResources(transport=httpx.MockTransport(respond)))

    partial = await adapter.lookup(query, LookupContext(query=query))
    await adapter.aclose()

    assert isinstance(partial.candidate, RecordCandidate)
    assert partial.candidate.title == "Monomania"
    assert [text.publication for text in partial.texts] == ["Pitchfork"]
    assert partial.texts[0].body == "Deerhunter lose some gloom and gain a roar."
    assert partial.texts[0].sources[0].url == (
        "https://pitchfork.com/reviews/albums/17966-deerhunter-monomania/"
    )
    assert partial.errors == []


@pytest.mark.asyncio
async def test_pitchfork_search_finds_nothing() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html><body></body></html>")

    query = AlbumQuery(artist="Burial", title="Untrue")
    config = LookupConfig(http=HttpSettings(escalation=(), retries=0))
    adapter = PitchforkAdapter(config, HttpResources(transport=httpx.MockTransport(respond)))

    with pytest.raises(NotFoundError):
        await adapter.lookup(query, LookupContext(query=query))
    await adapter.aclose()


@pytest.mark.asyncio
async def test_a_blocked_search_page_raises() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "pitchfork.com"
        return httpx.Response(403, text="<title>Just a moment...</title>")

    query = AlbumQuery(artist="Deerhunter", title="Monomania")
    config = LookupConfig(http=HttpSettings(escalation=(), retries=0))
    adapter = PitchforkAdapter(config, HttpResources(transport=httpx.MockTransport(respond)))

    try:
        with pytest.raises(BlockedError):
            await adapter.lookup(query, LookupContext(query=query))
    finally:
        await adapter.aclose()
