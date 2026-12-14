import contextlib
import json
from urllib.parse import urlsplit

from deadwax.core import (
    EntityKind,
    Provenance,
    Rating,
    RecordCandidate,
    RecordKey,
    Scope,
    Text,
    TextKind,
    Verdict,
    compare,
)
from deadwax.sources._html import Document, attribute, parse_html, text_of
from deadwax.sources._search import SearchHit

MAX_SCORE = 10
PUBLICATION = "Pitchfork"
DOMAIN = "pitchfork.com"

# Pitchfork's search page is server-rendered: a plain GET answers the result rows.
SEARCH = "https://pitchfork.com/search/"

# The paragraphs of a review, in the site's own layouts.
SELECTOR = ".body__inner-container p, .contents p, article p"


def review_page(url: str) -> bool:
    """Whether the URL is a Pitchfork page this source reads."""
    host = (urlsplit(url).hostname or "").lower()
    return host == DOMAIN or host.endswith(f".{DOMAIN}")


def search_hits(content: bytes) -> list[SearchHit]:
    """Review rows of a search page, each naming its reviewed record."""
    hits = []
    for item in parse_html(content).css(".summary-item"):
        link = item.css_first(".summary-item__hed-link")
        href, title = attribute(link, "href"), text_of(item.css_first(".summary-item__hed"))
        artist = text_of(item.css_first(".summary-item__sub-hed"))
        if not (href and title and artist):
            continue
        kind = (
            EntityKind.TRACK
            if "/reviews/tracks/" in href
            else EntityKind.ALBUM
            if "/reviews/albums/" in href
            else None
        )
        if kind is None:
            continue
        hits.append(SearchHit(url=href, key=RecordKey(artist=artist, title=title, kind=kind)))
    return hits


def _identity(page: Document) -> tuple[str | None, str | None]:
    title = text_of(page.css_first("[itemprop='name'], h1"))
    artist = text_of(page.css_first("[itemprop='byArtist'], .artist-links, .artist"))
    artist = text_of(page.css_first("[class*='ContentHeaderArtistWrapper']")) or artist
    return artist, title


def _rating(page: Document) -> Rating | None:
    for script in page.css("script"):
        state = script.text().partition("window.__PRELOADED_STATE__ = ")
        if not state[1]:
            continue
        with contextlib.suppress(ValueError, KeyError, TypeError):
            data = json.loads(state[2].removesuffix(";"))
            value = data["transformed"]["review"]["headerProps"]["musicRating"]["score"]
            if isinstance(value, (int, float)) and 0 <= value <= MAX_SCORE:
                return Rating(value=float(value), scale=MAX_SCORE)
    score = attribute(page.css_first("[itemprop='ratingValue']"), "content")
    if score:
        with contextlib.suppress(ValueError):
            return Rating(value=float(score), scale=MAX_SCORE)
    return None


def review(content: bytes, url: str, key: RecordKey) -> tuple[RecordCandidate, Text] | None:
    """Read the reviewed record and the review text of a Pitchfork page."""
    if not review_page(url):
        return None
    page = parse_html(content)
    artist, title = _identity(page)
    if not title or not artist:
        return None
    found = RecordCandidate(kind=key.kind, artist=artist, title=title, url=url)
    found_key = RecordKey(artist=artist, title=title, kind=key.kind)
    if compare(key, found_key).verdict is not Verdict.MATCH:
        return None
    body = "\n\n".join(value for node in page.css(SELECTOR) if (value := text_of(node)))
    if not body:
        return None
    author = text_of(
        page.css_first(
            "[rel='author'], [itemprop='author'], .byline a, "
            "[class*='author'], .contributor-bylines a",
        ),
    )
    return found, Text(
        kind=TextKind.REVIEW,
        body=body,
        author=author,
        publication=PUBLICATION,
        rating=_rating(page),
        scope=Scope.RELEASE_GROUP if key.kind is EntityKind.ALBUM else Scope.RECORDING,
        sources=[Provenance(source="pitchfork", url=url)],
    )
