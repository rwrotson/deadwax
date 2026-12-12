import json
from pathlib import Path

import httpx
import pytest

from deadwax.core import BlockedError, SourceError
from deadwax.sources import Escalation, LookupConfig
from deadwax.sources._http import ClientSpec, HttpClient, HttpResources, Profile, ResponseCache

URL = "https://example.com/record"
SOLVER = "http://127.0.0.1:8191/v1"
CHALLENGE = "<title>Just a moment...</title>"


def _client(
    mock: httpx.MockTransport,
    steps: tuple[str, ...] = ("flaresolverr",),
    *,
    cache: ResponseCache | None = None,
    proxy: str | None = None,
    marker: bytes | None = None,
) -> HttpClient:
    config = LookupConfig.model_validate(
        {
            "http": {"escalation": steps, "proxy": proxy, "max_response_bytes": 1024},
            "sources": {"bandcamp": {"html_transports": steps, "rate": 10000}},
        }
    )
    return HttpClient(
        ClientSpec(
            "bandcamp", Profile.BROWSER, secret_params=frozenset({"token"}), required_marker=marker
        ),
        config.client_settings("bandcamp"),
        HttpResources(cache=cache, transport=mock),
    )


def _page(html: str, final_url: str = URL) -> httpx.Response:
    return httpx.Response(
        200, json={"status": "ok", "solution": {"url": final_url, "status": 200, "response": html}}
    )


def test_server_backend_replaces_only_permitted_local_browser_steps() -> None:
    config = LookupConfig.model_validate(
        {
            "http": {"browser_backend": "flaresolverr", "escalation": ["browser", "impersonate"]},
            "sources": {
                "bandcamp": {"html_transports": ["nodriver", "httpx", "browser", "impersonate"]}
            },
        }
    )
    assert config.client_settings("bandcamp").html_transports == (
        Escalation.HTTPX,
        Escalation.FLARESOLVERR,
        Escalation.IMPERSONATE,
    )


@pytest.mark.asyncio
async def test_remote_html_keeps_final_url_and_unknown_status_without_caching(
    tmp_path: Path,
) -> None:
    requests: list[httpx.Request] = []
    final_url = f"{URL}/redirected"

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return _page("<html>Édition</html>", final_url)

    cache = ResponseCache(tmp_path / "cache.sqlite")
    try:
        async with _client(httpx.MockTransport(handle), cache=cache, marker=b"<html>") as client:
            response = await client.get(URL, params={"q": "A B"})
            await client.get(URL, params={"q": "A B"})
    finally:
        cache.close()
    assert response.status is None
    assert (response.url, response.text) == (final_url, "<html>Édition</html>")
    assert len(requests) == 2
    sent = requests[0]
    assert (sent.method, str(sent.url)) == ("POST", SOLVER)
    assert sent.extensions["timeout"]["read"] == 15.0
    assert json.loads(sent.content) == {
        "cmd": "request.get",
        "url": f"{URL}?q=A+B",
        "maxTimeout": 13000,
    }


@pytest.mark.parametrize("error_envelope", [False, True])
@pytest.mark.asyncio
async def test_remote_block_is_reported_and_not_cached(
    tmp_path: Path, error_envelope: bool
) -> None:
    calls = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if error_envelope:
            return httpx.Response(
                500,
                json={
                    "status": "error",
                    "message": (
                        "Error: Error solving the challenge. Cloudflare has blocked this request."
                    ),
                },
            )
        return _page(CHALLENGE)

    cache = ResponseCache(tmp_path / "cache.sqlite")
    try:
        async with _client(httpx.MockTransport(handle), cache=cache) as client:
            for _ in range(2):
                with pytest.raises(BlockedError):
                    await client.get(URL)
    finally:
        cache.close()
    assert calls == 2


@pytest.mark.parametrize(
    ("method", "url", "proxy", "headers", "reason"),
    [
        ("POST", URL, None, {}, "only public HTTP GET"),
        ("GET", f"{URL}?token=private", None, {}, "contains credentials"),
        ("GET", URL, "direct", {}, "explicit proxy route"),
        ("GET", URL, None, {"X-Required": "sample"}, "needs custom headers"),
    ],
)
@pytest.mark.asyncio
async def test_remote_skips_unsupported_requests(
    method: str, url: str, proxy: str | None, headers: dict[str, str], reason: str
) -> None:
    async with _client(
        httpx.MockTransport(lambda _: pytest.fail("unexpected I/O")), proxy=proxy
    ) as client:
        with pytest.raises(SourceError, match=reason):
            await client.request(method, url, headers=headers)


@pytest.mark.parametrize(
    "failure", ["network", "invalid", "error", "incomplete", "too large", "envelope"]
)
@pytest.mark.asyncio
async def test_remote_failure_advances_to_explicit_fallback_once(failure: str) -> None:
    attempted: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        attempted.append(str(request.url))
        if str(request.url) == URL:
            return httpx.Response(200, content=b"<html>complete</html>")
        match failure:
            case "network":
                raise httpx.ConnectError("unavailable")
            case "invalid":
                return httpx.Response(404, text="gateway page")
            case "error":
                return httpx.Response(500, json={"status": "error", "message": "timed out"})
            case "incomplete":
                return _page("<html>loading</html>")
            case "too large":
                return _page("a" * 1025)
            case _:
                return httpx.Response(200, content=b"z" * 100_000)

    async with _client(
        httpx.MockTransport(handle), ("flaresolverr", "httpx"), marker=b"complete"
    ) as client:
        assert (await client.get(URL)).text == "<html>complete</html>"
    assert attempted == [SOLVER, URL]
