import json
import logging
from pathlib import Path

import httpx
import pytest

from deadwax.core import TRACE_ATTRIBUTE, BlockedError, NotFoundError
from deadwax.sources import Escalation, LookupConfig
from deadwax.sources._http import ClientSpec, HttpClient, HttpResources, Profile, ResponseCache
from deadwax.sources._http.messages import TransportError

_FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "trawl"
_URL = "http://smoke.boomkat.com:8080/products/"
_TRAWL = "http://127.0.0.1:8191/scrape"


def _client(mock: httpx.MockTransport, *, cache: ResponseCache | None = None) -> HttpClient:
    config = LookupConfig.model_validate(
        {
            "http": {"browser_backend": "trawl", "max_response_bytes": 1024},
            "sources": {"boomkat": {"rate": 10000}},
        }
    )
    settings = config.client_settings("boomkat")
    assert settings.html_transports == (Escalation.TRAWL,)
    return HttpClient(
        ClientSpec("boomkat", Profile.BROWSER, secret_params=frozenset({"token"})),
        settings,
        HttpResources(cache=cache, transport=mock),
    )


@pytest.mark.asyncio
async def test_native_redirect_diagnostics_and_positive_cache(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="deadwax")
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        page = json.loads((_FIXTURES / "redirect.json").read_bytes())
        page["cookies"] = [{"value": "test-cookie-value"}]
        page["timings"][0]["reason"] = "untested service text"
        return httpx.Response(200, json=page)

    cache = ResponseCache(tmp_path / "cache.sqlite")
    try:
        async with _client(httpx.MockTransport(handle), cache=cache) as client:
            response = await client.get(_URL + "redirect")
            assert await client.get(_URL + "redirect") == response
    finally:
        cache.close()
    assert response.status == 200
    assert response.url == _URL + "html"
    assert "controlled-shop-text" in response.text

    (sent,) = requests
    assert (sent.method, str(sent.url)) == ("POST", _TRAWL)
    assert json.loads(sent.content) == {
        "url": _URL + "redirect",
        "maxTimeout": 13000,
        "solveEmbeddedCaptchas": False,
    }
    (record,) = (record for record in caplog.records if record.msg == "http.trawl")
    fields = getattr(record, TRACE_ATTRIBUTE)
    assert fields["tier"] == 1
    assert fields["fetch_method"] == "http"
    assert fields["session_reused"] is False
    assert fields["origin_status"] == 200
    assert fields["total_ms"] >= 0
    assert fields["timings"][0].keys() == {"tier", "status", "duration_ms"}
    assert "test-cookie-value" not in repr(fields)
    assert "controlled-shop-text" not in repr(fields)


@pytest.mark.parametrize(
    ("route", "rpc_status", "error"),
    [("missing", 200, NotFoundError), ("blocked", 500, BlockedError)],
)
@pytest.mark.asyncio
async def test_native_origin_errors(route: str, rpc_status: int, error: type[Exception]) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == _TRAWL
        return httpx.Response(rpc_status, content=(_FIXTURES / f"{route}.json").read_bytes())

    async with _client(httpx.MockTransport(handle)) as client:
        with pytest.raises(error):
            await client.get(_URL + route)


@pytest.mark.parametrize(
    ("body", "rpc_status", "message"),
    [
        (b"{}", 200, "invalid TRAWL response"),
        (b"{" + b"x" * 100_000, 200, "response envelope is too large"),
        (
            b'{"url":"http://smoke.boomkat.com","tier":1,"html":"' + b"x" * 2048 + b'"}',
            200,
            "page is too large",
        ),
        (
            b'{"url":"https://name:secret@example.com","tier":1,"html":"x"}',
            200,
            "invalid TRAWL page URL",
        ),
        (b'{"error":"Scrape deadline exceeded"}', 500, "TRAWL scrape timed out"),
        (b'{"error":"service trouble"}', 403, "TRAWL could not retrieve the page"),
    ],
)
@pytest.mark.asyncio
async def test_native_service_failure(body: bytes, rpc_status: int, message: str) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == _TRAWL
        return httpx.Response(rpc_status, content=body)

    async with _client(httpx.MockTransport(handle)) as client:
        with pytest.raises(TransportError, match=message):
            await client.get(_URL + "html")


@pytest.mark.asyncio
async def test_native_socket_timeout_and_ineligible_requests() -> None:
    calls: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise httpx.ReadTimeout("transport detail", request=request)

    async with _client(httpx.MockTransport(handle)) as client:
        with pytest.raises(TransportError, match="only public HTTP GET requests"):
            await client.request("POST", _URL + "html", body=b"{}")
        with pytest.raises(TransportError, match="request contains credentials"):
            await client.get(_URL + "html", params={"token": "private"})
        with pytest.raises(TransportError, match=r"TRAWL request failed \(ReadTimeout\)"):
            await client.get(_URL + "html")
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_native_browser_status_may_be_synthetic(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="deadwax")

    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "url": _URL + "html",
                "html": "<p>Rendered page</p>",
                "statusCode": 200,
                "tier": 2,
                "sessionCached": True,
            },
        )

    async with _client(httpx.MockTransport(handle)) as client:
        response = await client.get(_URL + "html")

    assert response.status is None
    assert response.text == "<p>Rendered page</p>"
    (record,) = (record for record in caplog.records if record.msg == "http.trawl")
    fields = getattr(record, TRACE_ATTRIBUTE)
    assert fields["fetch_method"] == "browser"
    assert fields["session_reused"] is True
