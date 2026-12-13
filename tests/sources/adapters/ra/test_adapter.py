import json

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
    Scope,
    TextKind,
    lookup,
)
from deadwax.core import BlockedError, LookupContext, RecordKey, SourceError
from deadwax.sources._http import HttpResources
from deadwax.sources.adapters.ra import ResidentAdvisorAdapter
from deadwax.sources.adapters.ra.models import Review
from deadwax.sources.adapters.ra.parse import extract, review_id


def test_review_link_and_graphql_record() -> None:
    assert review_id("https://ra.co/reviews/4920") == "4920"
    record: dict[str, object] = {
        "id": "4920",
        "type": "ALBUM",
        "title": "Burial - Untrue",
        "content": "<p>First paragraph.</p><p>Second paragraph.</p>",
        "author": {"name": "Chris Mann"},
        "artists": [{"name": "Burial", "biography": {"blurb": "Artist biography."}}],
        "labels": [{"name": "Hyperdub", "blurb": "Label biography."}],
    }
    key = RecordKey(kind=EntityKind.ALBUM, artist="Burial", title="Untrue")

    result = extract(Review.model_validate(record), key, "https://ra.co/reviews/4920")

    assert result is not None
    candidate, texts = result
    assert candidate.artist == "Burial"
    assert [text.scope for text in texts] == [Scope.RELEASE_GROUP, Scope.ARTIST, Scope.LABEL]
    assert texts[0].kind is TextKind.REVIEW
    assert texts[0].author == "Chris Mann"
    assert "First paragraph." in texts[0].body


def test_other_version_and_other_host_are_rejected() -> None:
    assert review_id("https://elsewhere.example/reviews/4920") is None
    key = RecordKey(kind=EntityKind.ALBUM, artist="Burial", title="Untrue")
    record: dict[str, object] = {
        "type": "ALBUM",
        "title": "Burial - Untrue (Live)",
        "artists": [{"name": "Burial"}],
    }

    assert extract(Review.model_validate(record), key, "https://ra.co/reviews/4920") is None


@pytest.mark.asyncio
async def test_search_finds_review_without_an_incoming_link() -> None:
    operations: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        operation = payload["operationName"]
        operations.append(operation)
        if operation == "DEADWAX_SEARCH":
            data: dict[str, object] = {
                "search": [
                    {
                        "id": "4920",
                        "value": "Burial - Untrue",
                        "contentUrl": "/reviews/4920",
                    },
                ],
            }
        else:
            data = {
                "review": {
                    "type": "ALBUM",
                    "title": "Burial - Untrue",
                    "content": "<p>Full review.</p>",
                    "artists": [{"name": "Burial"}],
                },
            }
        return httpx.Response(200, json={"data": data})

    query = AlbumQuery(artist="Burial", title="Untrue")
    config = LookupConfig(http=HttpSettings(escalation=()))

    result = await lookup(
        query,
        config,
        include=("ra",),
        transport=httpx.MockTransport(respond),
    )

    assert operations == ["DEADWAX_SEARCH", "DEADWAX_REVIEW"]
    assert [text.body for text in result.texts] == ["Full review."]
    assert result.errors == []


@pytest.mark.asyncio
async def test_search_rejects_another_version() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content)["operationName"] == "DEADWAX_SEARCH"
        return httpx.Response(
            200,
            json={
                "data": {
                    "search": [{"value": "Burial - Untrue (Live)", "contentUrl": "/reviews/5"}],
                },
            },
        )

    query = AlbumQuery(artist="Burial", title="Untrue")
    config = LookupConfig(http=HttpSettings(escalation=()))

    result = await lookup(
        query,
        config,
        include=("ra",),
        transport=httpx.MockTransport(respond),
    )

    assert result.texts == []
    assert result.errors[0].kind is ErrorKind.NOT_FOUND


@pytest.mark.asyncio
async def test_blocked_graphql_search() -> None:
    query = AlbumQuery(artist="Burial", title="Untrue")
    config = LookupConfig(http=HttpSettings(escalation=(), retries=0))
    transport = httpx.MockTransport(
        lambda _: httpx.Response(403, text="<title>Just a moment...</title>"),
    )
    adapter = ResidentAdvisorAdapter(config, HttpResources(transport=transport))

    try:
        with pytest.raises(BlockedError):
            await adapter.lookup(query, LookupContext(query=query))
    finally:
        await adapter.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("good", ["1", None])
async def test_a_failed_review_keeps_the_others(good: str | None) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if json.loads(request.content)["variables"]["id"] != good:
            return httpx.Response(200, json={"errors": [{"message": "down"}], "data": {}})
        review = {
            "type": "ALBUM",
            "title": "Burial - Untrue",
            "content": "<p>Full review.</p>",
            "artists": [{"name": "Burial"}],
        }
        return httpx.Response(200, json={"data": {"review": review}})

    query = AlbumQuery(artist="Burial", title="Untrue")
    context = LookupContext(
        query=query,
        review_links=[
            ReviewLink(url=url, sources=[Provenance(source="test", url=url)])
            for url in ("https://ra.co/reviews/1", "https://ra.co/reviews/2")
        ],
    )
    config = LookupConfig(http=HttpSettings(escalation=(), retries=0))
    adapter = ResidentAdvisorAdapter(config, HttpResources(transport=httpx.MockTransport(respond)))

    try:
        if good is None:
            with pytest.raises(SourceError, match="GraphQL returned errors"):
                await adapter.lookup(query, context)
            return
        partial = await adapter.lookup(query, context)
    finally:
        await adapter.aclose()

    assert [text.body for text in partial.texts] == ["Full review."]
    assert len(partial.errors) == 1


def trawl_page(url: str, content: bytes, *, tier: int = 2) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "url": url,
            "html": content.decode(),
            "statusCode": 200,
            "tier": tier,
            "sessionCached": False,
        },
    )


@pytest.mark.asyncio
async def test_graphql_posts_share_one_trawl_session() -> None:
    sessions: list[httpx.Request] = []
    scrapes: list[dict[str, object]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/sessions":
            sessions.append(request)
            return httpx.Response(201, json={"id": "deadwax-ra-search"})
        assert request.url.path == "/scrape"
        payload = json.loads(request.content)
        scrapes.append(payload)
        operation = json.loads(str(payload["body"]))["operationName"]
        if operation == "DEADWAX_SEARCH":
            data: dict[str, object] = {
                "search": [
                    {
                        "id": "4920",
                        "value": "Burial - Untrue",
                        "contentUrl": "/reviews/4920",
                    },
                ],
            }
        else:
            data = {
                "review": {
                    "type": "ALBUM",
                    "title": "Burial - Untrue",
                    "content": "<p>Full review.</p>",
                    "artists": [{"name": "Burial"}],
                },
            }
        return trawl_page("https://ra.co/graphql", json.dumps({"data": data}).encode())

    config = LookupConfig.model_validate(
        {
            "sources": {"ra": {"rate": 1000, "html_transports": ["browser"]}},
            "http": {"browser_backend": "trawl", "retries": 0, "escalation": ["browser"]},
        },
    )
    adapter = ResidentAdvisorAdapter(config, HttpResources(transport=httpx.MockTransport(handle)))
    query = AlbumQuery(artist="Burial", title="Untrue")
    try:
        partial = await adapter.lookup(query, LookupContext(query=query))
    finally:
        await adapter.aclose()

    (session,) = sessions
    assert json.loads(session.content) == {"id": "deadwax-ra-search"}
    assert [json.loads(str(scrape["body"]))["operationName"] for scrape in scrapes] == [
        "DEADWAX_SEARCH",
        "DEADWAX_REVIEW",
    ]
    for scrape in scrapes:
        assert (scrape["url"], scrape["method"]) == ("https://ra.co/graphql", "POST")
        assert scrape["headers"] == {"content-type": "application/json"}
        assert (scrape["sessionId"], scrape["maxTier"], scrape["skipHttp"]) == (
            "deadwax-ra-search",
            3,
            True,
        )
    assert [text.body for text in partial.texts] == ["Full review."]
