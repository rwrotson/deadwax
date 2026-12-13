import json
from pathlib import Path

import httpx
import pytest
from scripts.lookup_matrix import MatrixMode, Outcome, RequestSkipped, run_lookup_matrix
from scripts.matrix_corpus import Case, Corpus, load_corpus

from deadwax import Escalation, HttpSettings, LookupConfig, PerSourceSettings
from deadwax.sources import BoomkatSettings, MusicBrainzSettings, ResidentAdvisorSettings

_BOOMKAT = "https://boomkat.com/releases/untrue-c8630b"
_BOOMKAT_CANONICAL = "https://boomkat.com/artists/burial/releases/rpwizvhj/untrue-c8630b"
_BOOMKAT_PAGE = Path(__file__).parent / "fixtures" / "boomkat" / "pages" / "untrue.html"
_ALBUM_ID = "40000000-0000-0000-0000-000000000000"
_ARTIST_ID = "10000000-0000-0000-0000-000000000000"
_MB_ALBUM = f"https://musicbrainz.org/release-group/{_ALBUM_ID}"
_RPC_HOST = "flaresolverr"
_CONFIG = LookupConfig(
    http=HttpSettings.model_validate(
        {"flaresolverr_url": f"http://{_RPC_HOST}:8191/v1", "retries": 0}
    ),
    sources=PerSourceSettings(
        musicbrainz=MusicBrainzSettings(rate=1_000), ra=ResidentAdvisorSettings(rate=1_000)
    ),
)


def _boomkat_case() -> Case:
    return Case.model_validate(
        {
            "id": "boomkat-album-url",
            "source": "boomkat",
            "kind": "album",
            "form": "url",
            "query": f"{_BOOMKAT}?token=private-input",
            "identity": {"artist": "Burial", "title": "Untrue"},
            "fact": {"path": "tags.*.name", "value": "Dubstep", "url_prefix": _BOOMKAT_CANONICAL},
            "request": [{"method": "GET", "url_prefix": _BOOMKAT, "role": "html"}],
        },
    )


def _release_group(*, review_url: str | None = None) -> httpx.Response:
    relations = (
        [{"type": "review", "target-type": "url", "url": {"resource": review_url}}]
        if review_url
        else []
    )
    return httpx.Response(
        200,
        json={
            "id": _ALBUM_ID,
            "title": "Untrue",
            "first-release-date": "2007-11-05",
            "artist-credit": [{"artist": {"id": _ARTIST_ID, "name": "Burial"}, "name": "Burial"}],
            "relations": relations,
        },
    )


def _review_case(publication: str, url: str) -> Case:
    return Case.model_validate(
        {
            "id": "pressreviews-from-musicbrainz",
            "source": "pressreviews",
            "kind": "album",
            "form": "url",
            "query": _MB_ALBUM,
            "identity": {"artist": "Burial", "title": "Untrue"},
            "fact": {"path": "texts.*.publication", "value": publication, "url_prefix": url},
            "include": ["musicbrainz"],
            "request": [{"method": "GET", "url_prefix": url, "role": "html"}],
        },
    )


def _remote_page(url: str, html: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={"status": "ok", "solution": {"url": url, "status": 200, "response": html}},
    )


def _origin_url(request: httpx.Request) -> str:
    assert request.method == "POST"
    assert request.url.host == _RPC_HOST
    assert request.url.path == "/v1"
    payload = json.loads(request.content)
    assert payload["cmd"] == "request.get"
    return str(payload["url"])


def _native_trawl_config() -> LookupConfig:
    return LookupConfig.model_validate(
        {
            "http": {
                "browser_backend": "trawl",
                "trawl_url": f"http://{_RPC_HOST}:8191/scrape",
            },
        },
    )


@pytest.mark.asyncio
async def test_native_trawl_attributes_the_parsed_fact_and_origin_status() -> None:
    config = _native_trawl_config()

    def respond(request: httpx.Request) -> httpx.Response:
        assert (request.method, request.url.host, request.url.path) == (
            "POST",
            _RPC_HOST,
            "/scrape",
        )
        assert json.loads(request.content)["url"] == f"{_BOOMKAT}?token=private-input"
        return httpx.Response(
            200,
            json={
                "url": _BOOMKAT_CANONICAL,
                "html": _BOOMKAT_PAGE.read_text(encoding="utf-8"),
                "statusCode": 200,
                "tier": 1,
                "sessionCached": False,
                "redirectChain": [f"{_BOOMKAT}?token=private-input", _BOOMKAT_CANONICAL],
            },
        )

    (row,) = await run_lookup_matrix(
        Corpus(case=(_boomkat_case(),)),
        config,
        [MatrixMode.REMOTE_HTML],
        transport=httpx.MockTransport(respond),
    )

    (attempt,) = row.attempts
    assert row.fact == "pass"
    assert row.fact_attempts == (attempt.number,)
    assert row.trawl_calls == 1
    assert row.flaresolverr_calls == 0
    assert attempt.responding_transport == "trawl"
    assert attempt.origin_status == 200
    assert attempt.tier == 1
    assert attempt.session is None
    assert attempt.session_reused is False
    assert attempt.challenge is None
    assert attempt.blocked_evidence is False
    assert attempt.redirect_chain == ("https://boomkat.com", "https://boomkat.com")
    assert "private-" not in repr(row)


@pytest.mark.asyncio
async def test_native_trawl_blocked_reply_carries_remote_diagnostics() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/scrape"
        return httpx.Response(
            500,
            json={
                "error": "All tiers were blocked",
                "timings": [
                    {"tier": 1, "status": "blocked", "durationMs": 4, "reason": "http-403"},
                ],
                "blockedEvidence": {
                    "tier": 3,
                    "status": "blocked",
                    "reason": "cloudflare-persistent",
                    "url": _BOOMKAT,
                    "statusCode": 403,
                    "html": "<title>Just a moment...</title>",
                },
            },
        )

    (row,) = await run_lookup_matrix(
        Corpus(case=(_boomkat_case(),)),
        _native_trawl_config(),
        [MatrixMode.REMOTE_HTML],
        transport=httpx.MockTransport(respond),
    )

    (attempt,) = row.attempts
    assert row.result is Outcome.BLOCKED
    assert attempt.result is Outcome.BLOCKED
    assert attempt.origin_status == 403
    assert attempt.tier == 3
    assert attempt.challenge == "Cloudflare challenge"
    assert attempt.blocked_evidence is True
    assert "private-" not in repr(row)


@pytest.mark.asyncio
async def test_remote_html_fetch_attributes_the_parsed_fact_and_keeps_status_unknown() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert _origin_url(request) == f"{_BOOMKAT}?token=private-input"
        return _remote_page(
            f"{_BOOMKAT_CANONICAL}?signature=private-signature",
            _BOOMKAT_PAGE.read_text(encoding="utf-8"),
        )

    (row,) = await run_lookup_matrix(
        Corpus(case=(_boomkat_case(),)),
        _CONFIG,
        [MatrixMode.REMOTE_HTML],
        transport=httpx.MockTransport(respond),
    )

    (attempt,) = row.attempts
    assert row.fact == "pass"
    assert row.fact_attempts == (attempt.number,)
    assert row.flaresolverr_calls == 1
    assert attempt.responding_transport == "flaresolverr"
    assert attempt.origin_status is None
    assert attempt.url == attempt.final_url == "https://boomkat.com"
    assert "private-" not in repr(row)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("payload", "outcome"),
    [
        ("Cloudflare has blocked this request.", Outcome.BLOCKED),
        ("CAPTCHA error details must stay private", Outcome.SERVICE_FAILURE),
        ("timeout", Outcome.TIMEOUT),
    ],
)
async def test_remote_errors_are_classified_without_publishing_service_message(
    payload: str, outcome: Outcome
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        _origin_url(request)
        if payload == "timeout":
            raise httpx.ReadTimeout("details must stay private", request=request)
        return httpx.Response(500, json={"status": "error", "message": payload})

    (row,) = await run_lookup_matrix(
        Corpus(case=(_boomkat_case(),)),
        _CONFIG,
        [MatrixMode.REMOTE_HTML],
        transport=httpx.MockTransport(respond),
    )

    (attempt,) = row.attempts
    assert row.result is attempt.result is outcome
    assert row.fact is not Outcome.PASS
    assert attempt.origin_status is None
    assert attempt.responding_transport is None
    assert "must stay private" not in repr(row)


@pytest.mark.asyncio
async def test_remote_html_does_not_send_phonicas_required_post() -> None:
    case = Case.model_validate(
        {
            "id": "phonica-search-post",
            "source": "phonica",
            "kind": "album",
            "form": "search",
            "query": "Burial - Untrue",
            "identity": {"artist": "Burial", "title": "Untrue"},
            "fact": {
                "path": "texts.*.kind",
                "value": "shop",
                "url_prefix": "https://www.phonicarecords.com/",
            },
            "request": [
                {"method": "POST", "url_prefix": "https://www.phonicarecords.com/", "role": "html"}
            ],
        },
    )

    def respond(request: httpx.Request) -> httpx.Response:
        pytest.fail(f"incompatible request reached the transport: {request.method}")

    (row,) = await run_lookup_matrix(
        Corpus(case=(case,)),
        _CONFIG,
        [MatrixMode.REMOTE_HTML],
        transport=httpx.MockTransport(respond),
    )

    (attempt,) = row.attempts
    assert attempt.method == "POST"
    assert attempt.result is row.result is Outcome.INCOMPATIBLE_REQUEST
    assert row.flaresolverr_calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "outcome"),
    [(403, Outcome.ACCESS_REFUSED), (429, Outcome.RATE_LIMITED)],
)
async def test_explicit_refusal_or_rate_limit_halts_remaining_cases(
    status: int, outcome: Outcome
) -> None:
    case = _boomkat_case()
    calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        assert request.url.host == "boomkat.com"
        calls += 1
        return httpx.Response(status, text="Access unavailable")

    first, skipped = await run_lookup_matrix(
        Corpus(case=(case, case.model_copy(update={"id": "boomkat-next"}))),
        _CONFIG,
        [MatrixMode.NATIVE_HTTP],
        transport=httpx.MockTransport(respond),
    )

    assert calls == 1
    assert first.result is outcome
    assert skipped.result is Outcome.ACCESS_SKIPPED
    assert skipped.reason == f"boomkat stopped after {outcome}"
    assert not skipped.attempts


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [403, 429, 503])
async def test_musicbrainz_stops_at_secondary_refusal_across_modes(status: int) -> None:
    cases = {case.id: case for case in load_corpus().case}
    seen: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if len(seen) == 1:
            album = _release_group().json()
            album["id"] = request.url.path.rsplit("/", 1)[-1]
            album["releases"] = [{"id": _ALBUM_ID}]
            return httpx.Response(200, json=album)
        assert len(seen) == 2, seen
        return httpx.Response(status, json={})

    first, seed_skipped, skipped, next_seed_skipped = await run_lookup_matrix(
        Corpus(case=(cases["musicbrainz-album-url"], cases["wikipedia-album-url"])),
        _CONFIG.model_copy(update={"http": HttpSettings()}),
        [MatrixMode.NATIVE_HTTP, MatrixMode.SERVER],
        transport=httpx.MockTransport(respond),
    )

    outcome = Outcome.ACCESS_REFUSED if status == 403 else Outcome.RATE_LIMITED
    assert len(seen) == 2
    assert first.result is outcome
    assert first.attempts[1].origin_status == status
    assert first.attempts[1].result is outcome
    assert [attempt.result for attempt in first.attempts[2:]] == [Outcome.ACCESS_SKIPPED]
    assert first.attempts[2].attempts == 0
    assert skipped.result is Outcome.ACCESS_SKIPPED
    assert not skipped.attempts
    for row in (seed_skipped, next_seed_skipped):
        assert row.result is Outcome.SEED_UNAVAILABLE
        assert row.reason == f"seed musicbrainz stopped after {outcome}"
        assert not row.attempts


@pytest.mark.asyncio
@pytest.mark.parametrize("challenge", [True, False])
async def test_server_matrix_records_a_stop_without_sending_the_next_page(
    challenge: bool,
) -> None:
    config = LookupConfig(
        http=HttpSettings.model_validate(
            {
                "flaresolverr_url": f"http://{_RPC_HOST}:8191/v1",
                "escalation": (Escalation.FLARESOLVERR,),
            },
        ),
        sources=PerSourceSettings(
            boomkat=BoomkatSettings(html_transports=(Escalation.HTTPX, Escalation.FLARESOLVERR))
        ),
    )
    requests: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.host)
        if request.url.host == _RPC_HOST:
            assert not challenge
            raise RequestSkipped(after_stop=True)
        if challenge:
            return httpx.Response(200, headers={"cf-mitigated": "challenge"})
        raise httpx.ReadTimeout("offline timeout", request=request)

    rows = await run_lookup_matrix(
        Corpus(case=(_boomkat_case(),)),
        config,
        [MatrixMode.SERVER, MatrixMode.REMOTE_HTML] if challenge else [MatrixMode.SERVER],
        transport=httpx.MockTransport(respond),
    )

    first = rows[0]
    assert first.attempts[0].fetchers == ("httpx",)
    assert first.attempts[0].attempts == 1
    assert first.flaresolverr_calls == 0
    if challenge:
        assert requests == ["boomkat.com"]
        assert first.result is Outcome.BLOCKED
        assert rows[1].result is Outcome.ACCESS_SKIPPED
    else:
        assert requests == ["boomkat.com", _RPC_HOST]
        assert first.result is Outcome.ACCESS_SKIPPED
        assert first.reason == "request withheld after the series stopped"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provider_status", "target_result", "seed_result"),
    [
        (None, Outcome.ACCESS_SKIPPED, Outcome.SEED_UNAVAILABLE),
        (404, Outcome.NOT_FOUND, Outcome.NOT_FOUND),
        (500, Outcome.REQUEST_FAILED, Outcome.SEED_UNAVAILABLE),
    ],
)
async def test_withheld_requests_and_unavailable_seeds_have_distinct_results(
    provider_status: int | None, target_result: Outcome, seed_result: Outcome
) -> None:
    cases = {case.id: case for case in load_corpus().case}
    seen: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        if provider_status is None:
            raise RequestSkipped()
        return httpx.Response(provider_status, json={})

    target, seeded = await run_lookup_matrix(
        Corpus(case=(cases["wikipedia-track-search"], cases["wikipedia-track-url"])),
        _CONFIG,
        [MatrixMode.NATIVE_HTTP],
        transport=httpx.MockTransport(respond),
    )

    assert seen == ["www.wikidata.org", "musicbrainz.org"]
    assert target.result is target_result
    assert seeded.result is seed_result
    assert target.parse is Outcome.NOT_OBSERVED
    assert seeded.parse is Outcome.NOT_OBSERVED
    if provider_status is None:
        (attempt,) = target.attempts
        assert target.reason == attempt.reason == "request outside the permitted routes"
        assert attempt.attempts == 0
        assert not attempt.fetchers
        assert seeded.reason == "seed unavailable from musicbrainz"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("body", "result", "parse"),
    [
        ({"error": {"code": "internal_api_error"}}, Outcome.REQUEST_FAILED, Outcome.NOT_OBSERVED),
        ({"query": {"search": None}}, Outcome.PARSE_FAILED, Outcome.PARSE_FAILED),
    ],
)
async def test_wikidata_api_error_is_distinct_from_unreadable_search_data(
    body: dict[str, object], result: Outcome, parse: Outcome
) -> None:
    case = next(case for case in load_corpus().case if case.id == "wikipedia-artist-search")

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.params["action"] == "query"
        return httpx.Response(200, json=body)

    (row,) = await run_lookup_matrix(
        Corpus(case=(case,)),
        _CONFIG,
        [MatrixMode.NATIVE_HTTP],
        transport=httpx.MockTransport(respond),
    )

    assert row.attempts[0].origin_status == 200
    assert row.parse is parse
    assert row.result is result


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["flaresolverr", "trawl"])
async def test_api_only_server_case_stays_on_httpx(backend: str) -> None:
    case = Case.model_validate(
        {
            "id": "musicbrainz-album-url",
            "source": "musicbrainz",
            "kind": "album",
            "form": "url",
            "query": _MB_ALBUM,
            "identity": {"artist": "Burial", "title": "Untrue"},
            "fact": {
                "path": "identity.date.value",
                "value": "2007-11-05",
                "url_prefix": _MB_ALBUM,
            },
            "request": [
                {
                    "method": "GET",
                    "url_prefix": f"https://musicbrainz.org/ws/2/release-group/{_ALBUM_ID}",
                    "role": "api",
                    "used_by_fact": True,
                },
            ],
        },
    )

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "musicbrainz.org"
        if request.url.path.startswith("/ws/2/release-group/"):
            return _release_group()
        assert request.url.path.startswith("/ws/2/artist/")
        return httpx.Response(200, json={"id": _ARTIST_ID, "name": "Burial"})

    (row,) = await run_lookup_matrix(
        Corpus(case=(case,)),
        LookupConfig.model_validate({"http": {"browser_backend": backend}}),
        [MatrixMode.SERVER],
        transport=httpx.MockTransport(respond),
    )

    assert row.fact == "pass"
    assert row.flaresolverr_calls == 0
    assert row.trawl_calls == 0
    assert all(attempt.responding_transport == "httpx" for attempt in row.attempts)


@pytest.mark.asyncio
async def test_resident_advisor_attributes_the_fact_to_the_review_graphql_post() -> None:
    case = next(case for case in load_corpus().case if case.id == "ra-album-search")
    operations: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert str(request.url) == "https://ra.co/graphql"
        operations.append(json.loads(request.content)["operationName"])
        if operations[-1] == "DEADWAX_SEARCH":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "search": [{"value": "Burial - Untrue", "contentUrl": "/reviews/4920"}]
                    }
                },
            )
        return httpx.Response(
            200,
            json={
                "data": {
                    "review": {
                        "type": "ALBUM",
                        "title": "Burial - Untrue",
                        "content": "<p>Controlled review.</p>",
                        "artists": [{"name": "Burial"}],
                    }
                },
            },
        )

    native, remote = await run_lookup_matrix(
        Corpus(case=(case,)),
        _CONFIG,
        [MatrixMode.NATIVE_HTTP, MatrixMode.REMOTE_HTML],
        transport=httpx.MockTransport(respond),
    )

    assert operations == ["DEADWAX_SEARCH", "DEADWAX_REVIEW"]
    search, review = native.attempts
    assert native.request_checks[0].attempts == (search.number,)
    assert native.request_checks[1].attempts == (review.number,)
    assert native.fact_attempts == (review.number,)
    assert native.fact is Outcome.PASS
    assert remote.result is Outcome.INCOMPATIBLE_REQUEST
    assert remote.flaresolverr_calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("publication", "url", "review_class"),
    [
        ("Pitchfork", "https://pitchfork.com/reviews/albums/example/", "body__inner-container"),
        ("The Quietus", "https://thequietus.com/reviews/example/", "article-content"),
        ("The Wire", "https://www.thewire.co.uk/in-writing/essays/example", "body"),
    ],
)
async def test_press_uses_prior_pass_but_attributes_only_its_own_fact(
    publication: str, url: str, review_class: str
) -> None:
    case = _review_case(publication, url)
    seed_only = case.model_copy(
        update={
            "id": "press-must-not-inherit-musicbrainz-fact",
            "fact": case.fact.model_copy(
                update={
                    "path": "identity.date.value",
                    "value": "2007-11-05",
                    "url_prefix": _MB_ALBUM,
                },
            ),
        },
    )

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host == "musicbrainz.org":
            if request.url.path.startswith("/ws/2/release-group/"):
                return _release_group(review_url=url)
            return httpx.Response(200, json={"id": _ARTIST_ID, "name": "Burial"})
        assert _origin_url(request) == url
        wire_title = (
            "<p><strong>Burial</strong><em>Untrue</em></p>" if publication == "The Wire" else ""
        )
        return _remote_page(
            url,
            f'<article class="article"><h1>Untrue</h1><span class="artist">Burial</span>'
            f'<div class="{review_class}">{wire_title}<p>A controlled review.</p></div></article>',
        )

    positive, negative = await run_lookup_matrix(
        Corpus(case=(case, seed_only)),
        _CONFIG,
        [MatrixMode.REMOTE_HTML],
        transport=httpx.MockTransport(respond),
    )

    assert positive.fact == "pass"
    assert positive.flaresolverr_calls == 1
    assert {
        attempt.source for attempt in positive.attempts if attempt.number in positive.fact_attempts
    } == {"pressreviews"}
    assert negative.fact != "pass"
    assert negative.fact_attempts == ()
