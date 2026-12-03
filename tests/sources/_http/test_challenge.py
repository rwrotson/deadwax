import pytest

from deadwax.sources._http import detect_challenge

FLAT_403 = b"<html><head><title>403 Forbidden</title></head></html>"
FLAT_403_MARKERS = (("<title>403 forbidden</title>", "HTTP 403"),)


@pytest.mark.parametrize(
    ("status", "headers", "body", "expected"),
    [
        (200, {}, b"<html><title>Discogs</title></html>", None),
        (403, {"cf-mitigated": "challenge"}, b"", "Cloudflare challenge"),
        (403, {"X-DataDome": "protected"}, b"", "DataDome block"),
        (200, {"x-datadome": "protected"}, b"<p>ok</p>", None),
        (503, {}, b"<TITLE>Just a moment...</TITLE>", "Cloudflare challenge"),
        (200, {}, b'<script src="/cdn-cgi/challenge-platform/h/b">', "Cloudflare challenge"),
        (
            200,
            {},
            b'<title>Search - Album of The Year</title><script src="https://www.albumoftheyear.org/cdn-cgi/challenge-platform/scripts/precursor/main.js"></script>',
            None,
        ),
        (307, {}, b"<script>var sucuri_cloudproxy_js='';</script>", "Sucuri challenge"),
        (202, {}, b"<script>window.awsWafCookieDomainList = [];</script>", "AWS WAF challenge"),
        (200, {}, b"<form class=g-recaptcha>", None),
        (403, {}, b"<div class=g-recaptcha>", "reCAPTCHA"),
        (403, {}, b"Attention Required! | Cloudflare", "Cloudflare block page"),
        (403, {"Server": "cloudflare"}, b"denied", "Cloudflare HTTP 403"),
        (429, {"server": "cloudflare"}, b"slow down", None),
        (404, {"server": "cloudflare"}, b"missing", None),
        (
            206,
            {},
            b"<html><head><title>1001Tracklists &sdot; The World's Leading DJ Tracklist/Playlist"
            b" Database</title></head><body>Please wait, you will be forwarded</body></html>",
            "1001Tracklists captcha",
        ),
        (
            401,
            {"www-authenticate": "reCaptcha"},
            b"<title>1001Tracklists &sdot; The World's Leading DJ Tracklist/Playlist"
            b" Database</title>",
            "1001Tracklists captcha",
        ),
        (
            503,
            {},
            b"<title>1001Tracklists &sdot; The World's Leading DJ Tracklist/Playlist"
            b" Database</title>",
            "1001Tracklists captcha",
        ),
        (200, {}, b"<title>Track search result</title>", None),
        (200, {}, b"<title>Burial - Archangel [HYPERDUB]</title>", None),
    ],
)
def test_detects_challenges(
    status: int,
    headers: dict[str, str],
    body: bytes,
    expected: str | None,
) -> None:
    assert detect_challenge(status, headers, body) == expected


@pytest.mark.parametrize(
    ("status", "expected"),
    [(403, "HTTP 403"), (429, "HTTP 403"), (503, "HTTP 403"), (200, None), (404, None)],
)
def test_extra_refusal_markers_count_only_on_refusal_statuses(
    status: int,
    expected: str | None,
) -> None:
    assert detect_challenge(status, {}, FLAT_403, refusal_markers=FLAT_403_MARKERS) == expected


def test_no_extra_refusal_markers_leaves_the_flat_403_unrecognised() -> None:
    assert detect_challenge(403, {}, FLAT_403) is None
    assert detect_challenge(403, {}, FLAT_403, refusal_markers=()) is None
