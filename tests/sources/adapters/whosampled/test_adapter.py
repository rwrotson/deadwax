from pathlib import Path

import httpx
import pytest

from deadwax import ErrorKind, RelationKind, TrackQuery, UnresolvedQuery
from deadwax.sources import PerSourceSettings, WhoSampledSettings
from deadwax.sources.config import Escalation, LookupConfig
from deadwax.sources.lookup import lookup

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "whosampled"


@pytest.mark.asyncio
async def test_real_record_page_extracts_connections_and_sample_offsets() -> None:
    page = (FIXTURES / "whosampled.html").read_bytes()
    sample = (FIXTURES / "sample.html").read_bytes()
    config = LookupConfig(
        sources=PerSourceSettings(
            whosampled=WhoSampledSettings(html_transports=(Escalation.HTTPX,)),
        ),
    )

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=sample if "/sample/" in request.url.path else page)

    dossier = await lookup(
        TrackQuery(artist="Daft Punk", title="One More Time"),
        config,
        include=["whosampled"],
        transport=httpx.MockTransport(respond),
    )
    assert not dossier.errors
    kinds = {item.kind for item in dossier.relations}
    assert {
        RelationKind.SAMPLES,
        RelationKind.SAMPLED_BY,
        RelationKind.COVERED_BY,
        RelationKind.REMIXED_BY,
    } <= kinds
    sample_relation = next(item for item in dossier.relations if item.kind is RelationKind.SAMPLES)
    assert sample_relation.element == "Multiple Elements"
    assert sample_relation.recording_offset == 8
    assert sample_relation.target_offset == 22
    assert sample_relation.sources[0].url is not None
    assert sample_relation.sources[0].url.startswith("https://www.whosampled.com/sample/")


@pytest.mark.asyncio
async def test_missing_record_is_reported() -> None:
    config = LookupConfig(
        sources=PerSourceSettings(
            whosampled=WhoSampledSettings(html_transports=(Escalation.HTTPX,)),
        ),
    )
    dossier = await lookup(
        TrackQuery(artist="Daft Punk", title="One More Time"),
        config,
        include=["whosampled"],
        transport=httpx.MockTransport(lambda request: httpx.Response(404)),
    )
    assert dossier.errors[0].kind is ErrorKind.NOT_FOUND


@pytest.mark.asyncio
async def test_redirect_to_the_artist_page_is_not_found() -> None:
    config = LookupConfig(
        sources=PerSourceSettings(
            whosampled=WhoSampledSettings(html_transports=(Escalation.HTTPX,)),
        ),
    )

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/Radiohead/":
            artist_page = b'<html><h1>Radiohead</h1><footer id="footer"></footer></html>'
            return httpx.Response(200, content=artist_page)
        return httpx.Response(301, headers={"location": "https://www.whosampled.com/Radiohead/"})

    dossier = await lookup(
        TrackQuery(artist="Radiohead", title="There There"),
        config,
        include=["whosampled"],
        transport=httpx.MockTransport(respond),
    )

    [error] = dossier.errors
    assert error.kind is ErrorKind.NOT_FOUND
    assert error.url == "https://www.whosampled.com/Radiohead/"


@pytest.mark.asyncio
async def test_a_page_still_parsing_is_not_read_as_a_page_without_a_recording() -> None:
    # Recorded from a hidden browser after a click: the head of the recording page, its
    # document still loading when the browser's load wait had passed.
    loading = (FIXTURES / "loading.html").read_bytes()
    config = LookupConfig(
        sources=PerSourceSettings(
            whosampled=WhoSampledSettings(html_transports=(Escalation.HTTPX,)),
        ),
    )
    dossier = await lookup(
        TrackQuery(artist="Radiohead", title="Paranoid Android"),
        config,
        include=["whosampled"],
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=loading)),
    )

    [error] = dossier.errors
    assert error.kind is ErrorKind.FAILED
    assert "required page state missing" in error.reason


@pytest.mark.asyncio
async def test_blocked_page_is_reported() -> None:
    config = LookupConfig(
        sources=PerSourceSettings(
            whosampled=WhoSampledSettings(html_transports=(Escalation.HTTPX,)),
        ),
    )
    dossier = await lookup(
        TrackQuery(artist="Daft Punk", title="One More Time"),
        config,
        include=["whosampled"],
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
async def test_different_version_adds_no_facts() -> None:
    page = (FIXTURES / "whosampled.html").read_bytes()
    config = LookupConfig(
        sources=PerSourceSettings(
            whosampled=WhoSampledSettings(html_transports=(Escalation.HTTPX,)),
        ),
    )
    dossier = await lookup(
        TrackQuery(artist="Daft Punk", title="One More Time (Extended Mix)"),
        config,
        include=["whosampled"],
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=page)),
    )
    assert not dossier.relations
    assert dossier.errors[0].kind is ErrorKind.NOT_FOUND


@pytest.mark.asyncio
async def test_direct_record_url_needs_no_search() -> None:
    page = (FIXTURES / "whosampled.html").read_bytes()
    sample = (FIXTURES / "sample.html").read_bytes()
    config = LookupConfig(
        sources=PerSourceSettings(
            whosampled=WhoSampledSettings(html_transports=(Escalation.HTTPX,)),
        ),
    )
    dossier = await lookup(
        UnresolvedQuery(url="https://www.whosampled.com/Daft-Punk/One-More-Time/"),
        config,
        include=["whosampled"],
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                content=sample if "/sample/" in request.url.path else page,
            ),
        ),
    )
    assert any(item.kind is RelationKind.SAMPLES for item in dossier.relations)


@pytest.mark.asyncio
async def test_failed_sample_pages_keep_the_relations_without_offsets() -> None:
    page = (FIXTURES / "whosampled.html").read_bytes()
    config = LookupConfig.model_validate(
        {
            "http": {"retries": 0},
            "sources": {"whosampled": {"rate": 1000, "html_transports": ["httpx"]}},
        }
    )

    def respond(request: httpx.Request) -> httpx.Response:
        if "/sample/" in request.url.path:
            return httpx.Response(500)
        return httpx.Response(200, content=page)

    dossier = await lookup(
        TrackQuery(artist="Daft Punk", title="One More Time"),
        config,
        include=["whosampled"],
        transport=httpx.MockTransport(respond),
    )

    sample = next(item for item in dossier.relations if item.kind is RelationKind.SAMPLES)
    assert sample.element == "Multiple Elements"
    assert (sample.recording_offset, sample.target_offset) == (None, None)
    assert {error.kind for error in dossier.errors} == {ErrorKind.FAILED}
