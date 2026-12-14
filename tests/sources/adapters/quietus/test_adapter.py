from pathlib import Path

import httpx
import pytest

from deadwax import (
    AlbumQuery,
    EntityKind,
    HttpSettings,
    LookupConfig,
    Provenance,
    ReviewLink,
    TextKind,
)
from deadwax.core import BlockedError, LookupContext, NotFoundError, RecordCandidate, RecordKey
from deadwax.sources._http import HttpResources
from deadwax.sources.adapters.quietus import QuietusAdapter, parse

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "quietus"

REVIEW = """
<h1 class="page-title">Rival Dreamer: Burial\u2019s Tunes, 2011 to 2019</h1>
<div class="entry-content"><p>The scene remains uniquely vivid.</p></div>
""".encode()


@pytest.mark.parametrize("selector", ["article-content", "entry-content"])
def test_quietus_page(selector: str) -> None:
    page = f"""
    <h1 class="page-title">Rival Dreamer: Burial\u2019s Tunes, 2011 to 2019</h1>
    <div class="{selector}"><p>A full review paragraph.</p></div>
    """.encode()
    key = RecordKey(kind=EntityKind.ALBUM, artist="Burial", title="Tunes 2011 to 2019")

    result = parse.review(
        page,
        "https://thequietus.com/quietus-reviews/album-of-the-week/example/",
        key,
    )

    assert result is not None
    candidate, review = result
    assert candidate.artist == "Burial"
    assert candidate.title == "Tunes, 2011 to 2019"
    assert review.kind is TextKind.REVIEW
    assert review.publication == "The Quietus"
    assert review.sources[0].source == "quietus"
    assert (
        review.sources[0].url == "https://thequietus.com/quietus-reviews/album-of-the-week/example/"
    )


def test_quietus_page_keeps_a_named_artist_link() -> None:
    page = b"""
    <h1 class="page-title">A column headline without a record</h1>
    <span class="artist-links">Burial</span>
    <div class="entry-content"><p>A full review paragraph.</p></div>
    """
    key = RecordKey(
        kind=EntityKind.ALBUM, artist="Burial", title="A column headline without a record"
    )

    result = parse.review(page, "https://thequietus.com/reviews/example/", key)

    assert result is not None
    assert result[0].artist == "Burial"


def test_quietus_rejects_other_version() -> None:
    page = (
        b"<h1 class='page-title'>Rival Dreamer: Burial\xe2\x80\x99s Tunes, 2011 to 2019</h1>"
        b"<div class='entry-content'><p>Review.</p></div>"
    )
    key = RecordKey(kind=EntityKind.ALBUM, artist="Burial", title="Untrue")

    assert parse.review(page, "https://thequietus.com/reviews/example/", key) is None


def test_quietus_search_feed_reads_headline_records() -> None:
    feed = (FIXTURES / "search_tunes.json").read_bytes()

    hits = parse.search_hits(feed)

    assert [(hit.key.kind, hit.key.artist, hit.key.title, hit.url) for hit in hits] == [
        (
            EntityKind.ALBUM,
            "Burial",
            "Tunes, 2011 to 2019",
            "https://thequietus.com/quietus-reviews/album-of-the-week/burial-tunes-2011-to-2019-review/",
        ),
        (
            EntityKind.ALBUM,
            "It",
            "Raining Menace: Burial\u2019s Antidawn",
            "https://thequietus.com/quietus-reviews/album-of-the-week/burial-antidawn-ep-review/",
        ),
        (
            EntityKind.ALBUM,
            "The Top 100 Albums Of The Quietus' Existence, As Picked By tQ",
            "Writers",
            "https://thequietus.com/tq-charts/albums-of-the-year/top-100-albums-of-the-quietus-existence-2008-2018-decade/",
        ),
    ]


def test_search_hits_skip_rows_without_a_possessive_headline() -> None:
    feed = b"""
    {"nbHits": 1, "hits": [
        {
            "permalink": "https://thequietus.com/news/example/",
            "post_title": "Burial To Release A Retrospective"
        }
    ]}
    """

    assert parse.search_hits(feed) == []


@pytest.mark.asyncio
async def test_blocked_quietus_page() -> None:
    url = "https://thequietus.com/reviews/example/"
    query = AlbumQuery(artist="Burial", title="Untrue")
    context = LookupContext(
        query=query,
        review_links=[ReviewLink(url=url, sources=[Provenance(source="test", url=url)])],
    )
    config = LookupConfig(http=HttpSettings(escalation=(), retries=0))
    transport = httpx.MockTransport(
        lambda _: httpx.Response(403, text="<title>Just a moment...</title>"),
    )
    adapter = QuietusAdapter(config, HttpResources(transport=transport))

    try:
        with pytest.raises(BlockedError):
            await adapter.lookup(query, context)
    finally:
        await adapter.aclose()


@pytest.mark.asyncio
async def test_a_linked_review_needs_no_search() -> None:
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.url.host == "thequietus.com"
        return httpx.Response(200, content=REVIEW)

    query = AlbumQuery(artist="Burial", title="Tunes 2011 to 2019")
    url = (
        "https://thequietus.com/quietus-reviews/album-of-the-week/burial-tunes-2011-to-2019-review/"
    )
    context = LookupContext(
        query=query,
        review_links=[ReviewLink(url=url, sources=[Provenance(source="test", url=url)])],
    )
    config = LookupConfig(http=HttpSettings(escalation=(), retries=0))
    adapter = QuietusAdapter(config, HttpResources(transport=httpx.MockTransport(respond)))

    partial = await adapter.lookup(query, context)
    await adapter.aclose()

    assert [text.publication for text in partial.texts] == ["The Quietus"]
    assert [request.url.host for request in requests] == ["thequietus.com"]


@pytest.mark.asyncio
async def test_quietus_search_by_name() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host == "5ba25iqhlm-dsn.algolia.net":
            assert request.method == "POST"
            assert request.url.path == "/1/indexes/wp_searchable_posts/query"
            assert request.headers["x-algolia-application-id"] == parse.APP_ID
            assert request.headers["x-algolia-api-key"] == parse.SEARCH_KEY
            assert b'"query": "Burial Tunes 2011 to 2019"' in request.content
            feed = (FIXTURES / "search_tunes.json").read_bytes()
            return httpx.Response(200, content=feed)
        assert request.url.host == "thequietus.com"
        return httpx.Response(200, content=REVIEW)

    query = AlbumQuery(artist="Burial", title="Tunes 2011 to 2019")
    config = LookupConfig(http=HttpSettings(escalation=(), retries=0))
    adapter = QuietusAdapter(config, HttpResources(transport=httpx.MockTransport(respond)))

    partial = await adapter.lookup(query, LookupContext(query=query))
    await adapter.aclose()

    assert isinstance(partial.candidate, RecordCandidate)
    assert partial.candidate.title == "Tunes, 2011 to 2019"
    assert [text.publication for text in partial.texts] == ["The Quietus"]
    assert partial.texts[0].body == "The scene remains uniquely vivid."
    assert partial.texts[0].sources[0].url == (
        "https://thequietus.com/quietus-reviews/album-of-the-week/burial-tunes-2011-to-2019-review/"
    )
    assert partial.errors == []


@pytest.mark.asyncio
async def test_quietus_search_finds_nothing() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host == "5ba25iqhlm-dsn.algolia.net":
            return httpx.Response(200, content=b'{"nbHits": 0, "hits": []}')
        return httpx.Response(200, content=REVIEW)

    query = AlbumQuery(artist="Burial", title="Untrue")
    config = LookupConfig(http=HttpSettings(escalation=(), retries=0))
    adapter = QuietusAdapter(config, HttpResources(transport=httpx.MockTransport(respond)))

    with pytest.raises(NotFoundError):
        await adapter.lookup(query, LookupContext(query=query))
    await adapter.aclose()


@pytest.mark.asyncio
async def test_a_blocked_review_page_raises() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host == "thequietus.com":
            return httpx.Response(403, text="<title>Just a moment...</title>")
        feed = (FIXTURES / "search_tunes.json").read_bytes()
        return httpx.Response(200, content=feed)

    query = AlbumQuery(artist="Burial", title="Tunes 2011 to 2019")
    config = LookupConfig(http=HttpSettings(escalation=(), retries=0))
    adapter = QuietusAdapter(config, HttpResources(transport=httpx.MockTransport(respond)))

    try:
        with pytest.raises(BlockedError):
            await adapter.lookup(query, LookupContext(query=query))
    finally:
        await adapter.aclose()
