import contextlib
import json
import re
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

_SITES = {
    "pitchfork.com": ("Pitchfork", ".body__inner-container p, .contents p, article p"),
    "thequietus.com": ("The Quietus", ".article-content p, .entry-content p, article p"),
    "thewire.co.uk": ("The Wire", ".article-body p, .entry-content p, article p"),
}

# Pitchfork's search page is server-rendered: a plain GET answers the result rows.
PITCHFORK_SEARCH = "https://pitchfork.com/search/"

# The Quietus search form runs an Algolia instant-search app in the reader's browser;
# every page publishes the backend's application ID and public search-only key
# (the wp-search-with-algolia plugin), and the backend answers the same queries
# directly. Observed 2026-12-14; the key searches, and nothing else.
QUIETUS_APP_ID = "5BA25IQHLM"
QUIETUS_SEARCH_KEY = "a9c332cde880017f8b705a4ff2556be0"
QUIETUS_SEARCH = (
    f"https://{QUIETUS_APP_ID.lower()}-dsn.algolia.net/1/indexes/wp_searchable_posts/query"
)
QUIETUS_HITS_PER_PAGE = 15

# A Quietus headline names its record as "<kicker>: <artist>'s <title>".
_QUIETUS_HEADLINE = re.compile(r"([^:]+?)[\u2019']s (.+)$")


def review_site(url: str) -> tuple[str, str] | None:
    """Publication name and text selector of a supported review site."""
    host = (urlsplit(url).hostname or "").lower()
    return next(
        (site for domain, site in _SITES.items() if host == domain or host.endswith(f".{domain}")),
        None,
    )


def search_hits(content: bytes, url: str) -> list[SearchHit]:
    """Read the results of one publication's search: Pitchfork's page, the Quietus's feed."""
    host = (urlsplit(url).hostname or "").lower()
    if host == urlsplit(QUIETUS_SEARCH).hostname:
        return _quietus_hits(content)
    if host == "pitchfork.com" or host.endswith(".pitchfork.com"):
        return _pitchfork_hits(parse_html(content))
    return []


def _pitchfork_hits(page: Document) -> list[SearchHit]:
    """Review rows of a Pitchfork search page, each naming its reviewed record."""
    hits = []
    for item in page.css(".summary-item"):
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


def _quietus_hits(feed: bytes) -> list[SearchHit]:
    """Records of the Quietus search feed, named the way its review pages name them."""
    hits = []
    with contextlib.suppress(ValueError, TypeError):
        rows = json.loads(feed).get("hits", [])
        for row in rows if isinstance(rows, list) else ():
            permalink, title = row.get("permalink"), row.get("post_title")
            if not (isinstance(permalink, str) and isinstance(title, str) and title):
                continue
            artist, headline = quietus_headline(title)
            if artist is None:
                continue
            hits.append(
                SearchHit(
                    url=permalink,
                    key=RecordKey(artist=artist, title=headline, kind=EntityKind.ALBUM),
                ),
            )
    return hits


def quietus_headline(title: str) -> tuple[str | None, str]:
    """Split a Quietus headline into the reviewed artist and the record's title."""
    match = _QUIETUS_HEADLINE.search(title)
    if match is None:
        return None, title
    return match[1].strip(), match[2].strip()


def _identity(page: Document, publication: str) -> tuple[str | None, str | None]:
    title = text_of(page.css_first("[itemprop='name'], h1"))
    artist = text_of(page.css_first("[itemprop='byArtist'], .artist-links, .artist"))
    if publication == "Pitchfork":
        artist = text_of(page.css_first("[class*='ContentHeaderArtistWrapper']")) or artist
    elif publication == "The Quietus" and title:
        headline_artist, headline_title = quietus_headline(title)
        if headline_artist is not None:
            artist, title = headline_artist, headline_title
    elif publication == "The Wire":
        record = page.css_first(".article .body p")
        if record is not None:
            artist = text_of(record.css_first("strong"))
            title = text_of(record.css_first("em"))
    return artist, title


def _body(page: Document, publication: str, selector: str) -> str:
    if publication == "The Wire":
        paragraphs = []
        for node in page.css(".article .body p")[1:]:
            if node.css_first("strong") is not None and node.css_first("em") is not None:
                break
            value = text_of(node)
            if value and not value.startswith("This review appears in The Wire"):
                paragraphs.append(value)
        return "\n\n".join(paragraphs)
    return "\n\n".join(value for node in page.css(selector) if (value := text_of(node)))


def _rating(page: Document, publication: str) -> Rating | None:
    if publication == "Pitchfork":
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
    """Read the reviewed record and the review text of a press page."""
    site = review_site(url)
    if site is None:
        return None
    publication, selector = site
    page = parse_html(content)
    artist, title = _identity(page, publication)
    if not title or not artist:
        return None
    found = RecordCandidate(kind=key.kind, artist=artist, title=title, url=url)
    found_key = RecordKey(artist=artist, title=title, kind=key.kind)
    if compare(key, found_key).verdict is not Verdict.MATCH:
        return None
    body = _body(page, publication, selector)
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
        publication=publication,
        rating=_rating(page, publication),
        scope=Scope.RELEASE_GROUP if key.kind is EntityKind.ALBUM else Scope.RECORDING,
        sources=[Provenance(source="pressreviews", url=url)],
    )
