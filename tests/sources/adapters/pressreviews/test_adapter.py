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
from deadwax.sources.adapters.pressreviews import PressAdapter, parse

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "pressreviews"

PITCHFORK_REVIEW = b"""
<h1 data-testid="ContentHeaderHed">Monomania</h1>
<ul class="SplitScreenContentHeaderArtistWrapper-jwNVF"><li>Deerhunter</li></ul>
<div class="body__inner-container"><p>Deerhunter lose some gloom and gain a roar.</p></div>
"""
QUIETUS_REVIEW = """
<h1 class="page-title">Rival Dreamer: Burial\u2019s Tunes, 2011 to 2019</h1>
<div class="entry-content"><p>The scene remains uniquely vivid.</p></div>
""".encode()


@pytest.mark.parametrize(
    ("url", "selector", "publication"),
    [
        ("https://pitchfork.com/reviews/albums/example/", "body__inner-container", "Pitchfork"),
        ("https://thequietus.com/reviews/example/", "article-content", "The Quietus"),
    ],
)
def test_press_page(url: str, selector: str, publication: str) -> None:
    page = f"""
    <h1>Untrue</h1><span class="artist">Burial</span>
    <div class="{selector}"><p>First paragraph.</p><p>Second paragraph.</p></div>
    <a rel="author">A Critic</a><meta itemprop="ratingValue" content="8.5">
    """.encode()
    key = RecordKey(kind=EntityKind.ALBUM, artist="Burial", title="Untrue")

    result = parse.review(page, url, key)

    assert result is not None
    candidate, review = result
    assert candidate.title == "Untrue"
    assert review.kind is TextKind.REVIEW
    assert review.body == "First paragraph.\n\nSecond paragraph."
    assert review.publication == publication
    assert review.sources[0].url == url


def test_press_rejects_other_version() -> None:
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


def test_current_quietus_markup() -> None:
    page = """
    <h1 class="page-title">Rival Dreamer: Burial\u2019s Tunes, 2011 to 2019</h1>
    <div class="entry-content"><p>A full review paragraph.</p></div>
    """.encode()
    key = RecordKey(kind=EntityKind.ALBUM, artist="Burial", title="Tunes 2011 to 2019")

    result = parse.review(
        page,
        "https://thequietus.com/quietus-reviews/album-of-the-week/example/",
        key,
    )

    assert result is not None
    assert result[1].body == "A full review paragraph."


def test_current_wire_markup() -> None:
    page = b"""
    <article class="article"><h1>Hen Ogledd reviewed</h1><div class="body">
    <p><strong>Hen Ogledd<br></strong><em>Discombobulated<br></em>Domino CD</p>
    <p>A full review paragraph.</p>
    <p>This review appears in The Wire 505.</p>
    </div><footer><div class="contributor-bylines"><a>Abi Bliss</a></div></footer></article>
    """
    key = RecordKey(kind=EntityKind.ALBUM, artist="Hen Ogledd", title="Discombobulated")

    result = parse.review(
        page,
        "https://www.thewire.co.uk/in-writing/essays/hen-ogledd-reviewed",
        key,
    )

    assert result is not None
    assert result[1].body == "A full review paragraph."
    assert result[1].author == "Abi Bliss"


def test_pitchfork_search_page_reads_review_rows() -> None:
    page = (FIXTURES / "pages" / "pitchfork_search_monomania.html").read_bytes()

    hits = parse.search_hits(page, "https://pitchfork.com/search/?q=deerhunter+-+monomania")

    assert [(hit.key.kind, hit.key.artist, hit.key.title, hit.url) for hit in hits] == [
        (
            EntityKind.ALBUM,
            "Deerhunter",
            "Monomania",
            "/reviews/albums/17966-deerhunter-monomania/",
        ),
        (EntityKind.TRACK, "Deerhunter", '"Monomania"', "/reviews/tracks/15231-monomania/"),
    ]


def test_quietus_search_feed_reads_headline_records() -> None:
    feed = (FIXTURES / "quietus_search_tunes.json").read_bytes()

    hits = parse.search_hits(feed, parse.QUIETUS_SEARCH)

    assert [(hit.key.artist, hit.key.title, hit.url) for hit in hits] == [
        (
            "Burial",
            "Tunes, 2011 to 2019",
            "https://thequietus.com/quietus-reviews/album-of-the-week/burial-tunes-2011-to-2019-review/",
        ),
        (
            "It",
            "Raining Menace: Burial\u2019s Antidawn",
            "https://thequietus.com/quietus-reviews/album-of-the-week/burial-antidawn-ep-review/",
        ),
        (
            "The Top 100 Albums Of The Quietus' Existence, As Picked By tQ",
            "Writers",
            "https://thequietus.com/tq-charts/albums-of-the-year/top-100-albums-of-the-quietus-existence-2008-2018-decade/",
        ),
    ]


def test_search_hits_skip_rows_without_a_review_url() -> None:
    page = b"""
    <div class="summary-item"><a class="summary-item__hed-link" href="/news/example/">
    <h3 class="summary-item__hed">A news headline</h3></a>
    <div class="summary-item__sub-hed">Deerhunter</div></div>
    <div class="summary-item"><a class="summary-item__hed-link" href="/reviews/albums/example/">
    <h3 class="summary-item__hed"></h3></a></div>
    """

    assert parse.search_hits(page, "https://pitchfork.com/search/") == []


@pytest.mark.asyncio
async def test_blocked_press_page() -> None:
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
    adapter = PressAdapter(config, HttpResources(transport=transport))

    try:
        with pytest.raises(BlockedError):
            await adapter.lookup(query, context)
    finally:
        await adapter.aclose()


@pytest.mark.asyncio
async def test_a_blocked_review_keeps_the_others() -> None:
    blocked = "https://thequietus.com/reviews/example/"
    readable = "https://pitchfork.com/reviews/albums/example/"
    page = """
    <h1>Untrue</h1><span class="artist">Burial</span>
    <div class="body__inner-container"><p>A review.</p></div>
    """

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host == "thequietus.com":
            return httpx.Response(403, text="<title>Just a moment...</title>")
        return httpx.Response(200, text=page)

    query = AlbumQuery(artist="Burial", title="Untrue")
    context = LookupContext(
        query=query,
        review_links=[
            ReviewLink(url=url, sources=[Provenance(source="test", url=url)])
            for url in (blocked, readable)
        ],
    )
    config = LookupConfig(http=HttpSettings(escalation=(), retries=0))
    adapter = PressAdapter(config, HttpResources(transport=httpx.MockTransport(respond)))

    partial = await adapter.lookup(query, context)
    await adapter.aclose()

    assert [text.body for text in partial.texts] == ["A review."]
    assert [error.kind for error in partial.errors] == [ErrorKind.BLOCKED]


@pytest.mark.asyncio
async def test_a_linked_review_needs_no_search() -> None:
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.url.host == "pitchfork.com"
        assert request.url.path == "/reviews/albums/17966-deerhunter-monomania/"
        return httpx.Response(200, content=PITCHFORK_REVIEW)

    query = AlbumQuery(artist="Deerhunter", title="Monomania")
    url = "https://pitchfork.com/reviews/albums/17966-deerhunter-monomania/"
    context = LookupContext(
        query=query,
        review_links=[ReviewLink(url=url, sources=[Provenance(source="test", url=url)])],
    )
    config = LookupConfig(http=HttpSettings(escalation=(), retries=0))
    adapter = PressAdapter(config, HttpResources(transport=httpx.MockTransport(respond)))

    partial = await adapter.lookup(query, context)
    await adapter.aclose()

    assert [text.publication for text in partial.texts] == ["Pitchfork"]
    assert [request.url.host for request in requests] == ["pitchfork.com"]


@pytest.mark.asyncio
async def test_press_search_by_name_reads_pitchfork() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host == "pitchfork.com" and request.url.path == "/search/":
            assert request.url.params["q"] == "Deerhunter - Monomania"
            page = (FIXTURES / "pages" / "pitchfork_search_monomania.html").read_bytes()
            return httpx.Response(200, content=page)
        if request.url.host == "pitchfork.com":
            assert request.url.path == "/reviews/albums/17966-deerhunter-monomania/"
            return httpx.Response(200, content=PITCHFORK_REVIEW)
        assert request.url.host == "5ba25iqhlm-dsn.algolia.net"
        return httpx.Response(200, content=b'{"nbHits": 0, "hits": []}')

    query = AlbumQuery(artist="Deerhunter", title="Monomania")
    config = LookupConfig(http=HttpSettings(escalation=(), retries=0))
    adapter = PressAdapter(config, HttpResources(transport=httpx.MockTransport(respond)))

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
async def test_press_search_collects_both_publications() -> None:
    # The Pitchfork row mirrors the live search observed on 2026-12-14 for this record.
    search = b"""
    <div class="summary-item"><a class="summary-item__hed-link"
    href="/reviews/albums/burial-tunes-2011-to-2019/">
    <h3 class="summary-item__hed"><em>Tunes 2011 to 2019</em></h3></a>
    <div class="summary-item__sub-hed">Burial</div></div>
    """
    review = b"""
    <h1 data-testid="ContentHeaderHed">Tunes 2011 to 2019</h1>
    <ul class="SplitScreenContentHeaderArtistWrapper-jwNVF"><li>Burial</li></ul>
    <div class="body__inner-container"><p>A compilation that keeps its glow.</p></div>
    """

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host == "pitchfork.com" and request.url.path == "/search/":
            return httpx.Response(200, content=search)
        if request.url.host == "pitchfork.com":
            return httpx.Response(200, content=review)
        if request.url.host == "5ba25iqhlm-dsn.algolia.net":
            feed = (FIXTURES / "quietus_search_tunes.json").read_bytes()
            return httpx.Response(200, content=feed)
        assert request.url.host == "thequietus.com"
        return httpx.Response(200, content=QUIETUS_REVIEW)

    query = AlbumQuery(artist="Burial", title="Tunes 2011 to 2019")
    config = LookupConfig(http=HttpSettings(escalation=(), retries=0))
    adapter = PressAdapter(config, HttpResources(transport=httpx.MockTransport(respond)))

    partial = await adapter.lookup(query, LookupContext(query=query))
    await adapter.aclose()

    assert [text.publication for text in partial.texts] == ["Pitchfork", "The Quietus"]
    assert [text.sources[0].url for text in partial.texts] == [
        "https://pitchfork.com/reviews/albums/burial-tunes-2011-to-2019/",
        "https://thequietus.com/quietus-reviews/album-of-the-week/burial-tunes-2011-to-2019-review/",
    ]
    assert partial.errors == []


@pytest.mark.asyncio
async def test_press_search_falls_through_to_quietus() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host == "pitchfork.com":
            return httpx.Response(200, content=b"<html><body></body></html>")
        if request.url.host == "5ba25iqhlm-dsn.algolia.net":
            assert request.method == "POST"
            assert request.url.path == "/1/indexes/wp_searchable_posts/query"
            assert request.headers["x-algolia-application-id"] == parse.QUIETUS_APP_ID
            assert request.headers["x-algolia-api-key"] == parse.QUIETUS_SEARCH_KEY
            assert b'"query": "Burial Tunes 2011 to 2019"' in request.content
            feed = (FIXTURES / "quietus_search_tunes.json").read_bytes()
            return httpx.Response(200, content=feed)
        assert request.url.host == "thequietus.com"
        return httpx.Response(200, content=QUIETUS_REVIEW)

    query = AlbumQuery(artist="Burial", title="Tunes 2011 to 2019")
    config = LookupConfig(http=HttpSettings(escalation=(), retries=0))
    adapter = PressAdapter(config, HttpResources(transport=httpx.MockTransport(respond)))

    partial = await adapter.lookup(query, LookupContext(query=query))
    await adapter.aclose()

    assert [text.publication for text in partial.texts] == ["The Quietus"]
    assert partial.texts[0].body == "The scene remains uniquely vivid."
    assert partial.texts[0].sources[0].url == (
        "https://thequietus.com/quietus-reviews/album-of-the-week/burial-tunes-2011-to-2019-review/"
    )
    assert partial.errors == []


@pytest.mark.asyncio
async def test_press_search_finds_nothing() -> None:
    feed = b'{"nbHits": 0, "hits": []}'

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host == "5ba25iqhlm-dsn.algolia.net":
            return httpx.Response(200, content=feed)
        return httpx.Response(200, content=b"<html><body></body></html>")

    query = AlbumQuery(artist="Burial", title="Untrue")
    config = LookupConfig(http=HttpSettings(escalation=(), retries=0))
    adapter = PressAdapter(config, HttpResources(transport=httpx.MockTransport(respond)))

    with pytest.raises(NotFoundError):
        await adapter.lookup(query, LookupContext(query=query))
    await adapter.aclose()


@pytest.mark.asyncio
async def test_a_failed_search_keeps_the_other_publication() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host == "pitchfork.com":
            return httpx.Response(403, text="<title>Just a moment...</title>")
        if request.url.host == "5ba25iqhlm-dsn.algolia.net":
            feed = (FIXTURES / "quietus_search_tunes.json").read_bytes()
            return httpx.Response(200, content=feed)
        assert request.url.host == "thequietus.com"
        return httpx.Response(200, content=QUIETUS_REVIEW)

    query = AlbumQuery(artist="Burial", title="Tunes 2011 to 2019")
    config = LookupConfig(http=HttpSettings(escalation=(), retries=0))
    adapter = PressAdapter(config, HttpResources(transport=httpx.MockTransport(respond)))

    partial = await adapter.lookup(query, LookupContext(query=query))
    await adapter.aclose()

    assert [text.publication for text in partial.texts] == ["The Quietus"]
    assert [error.kind for error in partial.errors] == [ErrorKind.BLOCKED]
