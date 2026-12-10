import httpx
import pytest

from deadwax.sources._http import (
    HttpxFetcher,
    Request,
    Response,
    ResponseTooLargeError,
    TransportError,
    plain,
)


@pytest.mark.parametrize(
    ("url", "params", "expected"),
    [
        ("https://x/a", (), "https://x/a"),
        ("https://x/a", (("q", "a b"),), "https://x/a?q=a+b"),
        ("https://x/a?fmt=json", (("q", "1"),), "https://x/a?fmt=json&q=1"),
    ],
)
def test_full_url(url: str, params: tuple[tuple[str, str], ...], expected: str) -> None:
    assert Request("GET", url, params).full_url == expected


@pytest.mark.parametrize(
    ("content_type", "content", "expected"),
    [
        (None, "Кино".encode(), "Кино"),
        ("text/html; charset=windows-1251", "Кино".encode("cp1251"), "Кино"),
        ('text/html; charset="utf-8"', b"ok", "ok"),
        ("text/html; charset=nonsense", b"ok", "ok"),
        ("text/html; boundary=x", b"ok", "ok"),
    ],
)
def test_text_uses_the_declared_charset(
    content_type: str | None,
    content: bytes,
    expected: str,
) -> None:
    headers = {"content-type": content_type} if content_type else {}

    response = Response(url="u", status=200, content=content, headers=headers)

    assert response.text == expected


def test_json_and_status() -> None:
    response = Response(url="u", status=204, content=b'{"a": [1]}')

    assert response.json() == {"a": [1]}
    assert response.ok
    assert not Response(url="u", status=302, content=b"").ok


def handler(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/fail":
        raise httpx.ConnectError("refused", request=request)
    return httpx.Response(
        200,
        content=request.url.query + b"|" + request.headers["x-extra"].encode(),
        headers={"X-Thing": "1"},
    )


@pytest.mark.asyncio
async def test_httpx_fetcher_sends_profile_and_request_headers() -> None:
    fetcher = HttpxFetcher(
        headers={"user-agent": "deadwax/test"},
        timeout=1,
        max_bytes=100,
        transport=httpx.MockTransport(handler),
    )
    request = Request("GET", "https://x/ok", (("a", "1"),), (("x-extra", "yes"),))

    response = await fetcher.fetch(request)
    await fetcher.aclose()

    assert response.content == b"a=1|yes"
    assert response.headers["x-thing"] == "1"
    assert response.url == "https://x/ok?a=1"


@pytest.mark.asyncio
async def test_httpx_fetcher_limits_size_and_wraps_transport_errors() -> None:
    fetcher = HttpxFetcher(
        headers={},
        timeout=1,
        max_bytes=3,
        transport=httpx.MockTransport(handler),
    )
    big = Request("GET", "https://x/ok", (("a", "1"),), (("x-extra", "yes"),))

    with pytest.raises(ResponseTooLargeError, match="larger than 3 bytes"):
        await fetcher.fetch(big)
    with pytest.raises(TransportError, match="ConnectError: refused"):
        await fetcher.fetch(Request("GET", "https://x/fail"))
    await fetcher.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(("seconds", "connect"), [(15.0, 5.0), (2.0, 2.0)])
async def test_httpx_fetcher_gives_up_on_a_stalled_connect_early(
    seconds: float,
    connect: float,
) -> None:
    timeouts: list[dict[str, float]] = []

    def record(request: httpx.Request) -> httpx.Response:
        timeouts.append(request.extensions["timeout"])
        return httpx.Response(200)

    fetcher = HttpxFetcher(
        headers={},
        timeout=seconds,
        max_bytes=3,
        transport=httpx.MockTransport(record),
    )

    await fetcher.fetch(Request("GET", "https://x/ok"))
    await fetcher.aclose()

    assert timeouts == [{"connect": connect, "read": seconds, "write": seconds, "pool": seconds}]


@pytest.mark.asyncio
async def test_httpx_fetcher_uses_a_proxy_url_or_none() -> None:
    proxied = HttpxFetcher(headers={}, timeout=1, max_bytes=3, proxy="http://proxy.example:8080")
    direct = HttpxFetcher(headers={}, timeout=1, max_bytes=3, proxy="direct")
    environment = HttpxFetcher(headers={}, timeout=1, max_bytes=3)

    assert not proxied._client.trust_env
    assert any(proxied._client._mounts.values())
    assert not direct._client.trust_env
    assert not any(direct._client._mounts.values())
    assert environment._client.trust_env
    for fetcher in (proxied, direct, environment):
        await fetcher.aclose()


@pytest.mark.asyncio
async def test_httpx_fetcher_sends_bypassed_hosts_directly() -> None:
    seen: list[tuple[str, str]] = []

    def answer(route_name: str) -> httpx.MockTransport:
        def handle(request: httpx.Request) -> httpx.Response:
            seen.append((route_name, request.url.host))
            if request.url.path == "/moved":
                return httpx.Response(302, headers={"location": "https://other.example/"})
            return httpx.Response(200)

        return httpx.MockTransport(handle)

    transport = plain._BypassTransport(answer("proxy"), answer("direct"), ("example.com",))
    fetcher = HttpxFetcher(headers={}, timeout=1, max_bytes=3, transport=transport)

    await fetcher.fetch(Request("GET", "https://example.com/"))
    await fetcher.fetch(Request("GET", "https://example.com/moved"))
    await fetcher.aclose()

    assert seen == [
        ("direct", "example.com"),
        ("direct", "example.com"),
        ("proxy", "other.example"),
    ]


@pytest.mark.parametrize(
    ("proxy", "bypass", "routed"),
    [
        ("http://proxy.example:8080", ("example.com",), True),
        ("http://proxy.example:8080", (), False),
        ("direct", ("example.com",), False),
        (None, ("example.com",), False),
    ],
)
@pytest.mark.asyncio
async def test_the_bypass_list_applies_to_an_explicit_proxy(
    proxy: str | None,
    bypass: tuple[str, ...],
    routed: bool,
) -> None:
    fetcher = HttpxFetcher(headers={}, timeout=1, max_bytes=3, proxy=proxy, bypass=bypass)

    assert isinstance(fetcher._client._transport, plain._BypassTransport) is routed
    if routed:
        assert not any(fetcher._client._mounts.values())
    await fetcher.aclose()


def test_a_given_transport_is_kept_with_a_bypass_list() -> None:
    transport = httpx.MockTransport(handler)

    assert plain._transport("http://proxy.example:8080", ("a",), transport) is transport


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [httpx.TooManyRedirects("loop"), httpx.DecodingError("bad gzip"), httpx.InvalidURL("bad url")],
)
async def test_httpx_fetcher_wraps_every_request_error(error: Exception) -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise error

    fetcher = HttpxFetcher(headers={}, timeout=1, max_bytes=3, transport=httpx.MockTransport(fail))
    with pytest.raises(TransportError, match=type(error).__name__):
        await fetcher.fetch(Request("GET", "https://x/a"))
    await fetcher.aclose()


@pytest.mark.asyncio
async def test_httpx_fetchers_share_one_tls_context_per_trust_env_value() -> None:
    plain.ssl_context.cache_clear()
    fetchers = [
        HttpxFetcher(headers={}, timeout=1, max_bytes=3),
        HttpxFetcher(headers={}, timeout=1, max_bytes=3),
        HttpxFetcher(headers={}, timeout=1, max_bytes=3, proxy="direct"),
    ]

    assert plain.ssl_context(trust_env=True) is plain.ssl_context(trust_env=True)
    assert plain.ssl_context(trust_env=True) is not plain.ssl_context(trust_env=False)
    assert plain.ssl_context.cache_info().misses == 2
    for fetcher in fetchers:
        await fetcher.aclose()
