# FlareSolverr compatibility, 2026-12-12 to 2026-12-13

Deadwax 0.6.0 ran in a CLI-only container on Docker Engine 29.4.3,
Compose 5.1.3 and `linux/arm64` (macOS arm64 host). The cached Deadwax
image ID was
`sha256:48047f0a1d0ce111331e5499d0f3c8627784eb386ffe172dfb36e31743873fa9`.
Its OCI revision is `0f004e8`. The wheel inputs were unchanged at
`2bbbd99`, whose scripts and corpus were mounted read-only. The container
used Python 3.14.11 as UID 10001, with no curl_cffi, Patchright or Nodriver.

The controlled run used FlareSolverr v3.5.2 with Chromium 152.0.7977.82,
OCI index
`sha256:c80ae007ce2ccdcd217a12426e4f039ef763ff90738c808d38810c3e59323767`
and `linux/arm64` manifest
`sha256:91c0774e7d634f8b55a69d5027fa13a7fcad9b59b420efb286364fc8236634f1`.
The stage 3 results cover this platform.

## Controlled Compose results

An internal Docker network served four synthetic product URLs through the
Boomkat adapter. The live gate in the tool enabled requests to this
fixture. The network had no external egress. The response cache was
disabled in all modes.

| Direct scenario | Mode | Fetch and origin status | Parsing and sourced fact | Actual transport |
| --- | --- | --- | --- | --- |
| HTML and redirect, separately | `native-http` | Both fetched, 200 | Both passed with the expected product and shop text | httpx, zero FlareSolverr calls |
| HTML and redirect, separately | `server`, `remote-html` | Both fetched, unknown status | Both passed with the expected product and shop text | One confirmed FlareSolverr GET per row |
| Missing product | `native-http` | `not_found`, 404 | No fact | httpx |
| Missing product | `server`, `remote-html` | Body fetched, unknown status | Parser rejected the body and no fact was extracted | One confirmed FlareSolverr GET per row |
| Refused product | `native-http` | `access_refused`, 403 | No fact | httpx |
| Refused product | `server`, `remote-html` | `blocked`, unknown status | No fact | One FlareSolverr attempt per row, no responding transport |

The service logged eight `POST /v1` calls, each asking for one HTML
GET. There were no timeouts. The fixture confirms remote HTML retrieval
and fact attribution without a local browser. Live Boomkat access
remains unconfirmed.

## Public source coverage

Search and direct URL counts are from the stage 3 corpus. A zero means
the corpus has no scenario of that form. The offline coverage command
validated 33 adapters, 108 scenarios and 35 explicitly unavailable
operations. Adapter tests use recorded or synthetic fixtures. An
offline pass establishes the behavior of those fixtures.

| Adapter | Search cases | Direct cases | Live result or reason for skipping |
| --- | ---: | ---: | --- |
| Spotify | 2 | 2 | Search and direct lookups passed on the Web API in all three modes. |
| MusicBrainz | 4 | 4 | Track search fetched and returned the expected sourced fact on httpx. The fourth request returned HTTP 503 and stopped the series, including direct cases. See the live results below. |
| Odesli | 2 | 2 | The corpus reads Songlink landing pages from streaming URLs. Automated access was unconfirmed. The retired public API is unavailable as an alternative. [API retirement](https://linktr.ee/help/en/articles/15201827-sunsetting-the-songlink-odesli-public-api) |
| iTunes | 2 | 2 | Search and ID lookups passed on the Apple Search API in all three modes. |
| Deezer | 2 | 3 | The API may fall back to HTML on invalid or failed responses. A permitted HTML fallback route was unconfirmed. The deliberately triggered fallback passed in fixtures. |
| Discogs | 4 | 3 | The authenticated search returned a challenge or block page. The guard held all remaining search and direct requests. |
| Bandcamp | 4 | 5 | Bandcamp's policy prohibits automated scraping. The corpus uses storefront HTML and site autocomplete or mobile endpoints. All nine cases were replayed locally. [Bandcamp policy](https://get.bandcamp.help/en/articles/15263124-bandcamp-s-acceptable-use-and-moderation-policy) |
| Last.fm | 3 | 1 | API key and applicable API-use terms required. The matrix disables caching. [Last.fm API Terms](https://www.last.fm/api/tos) |
| Wikipedia | 4 | 4 | Album search passed in all three modes. Other requests had missing facts or unconfirmed attribution, or required the withheld MusicBrainz seed. |
| ListenBrainz | 2 | 2 | All corpus cases seed MusicBrainz, whose series stopped at HTTP 503. |
| SecondHandSongs | 1 | 0 | Track search passed on the public API in all three modes. |
| KEXP | 2 | 0 | The track scenario depends on MusicBrainz. The API route for the independent album case was unconfirmed for this run. |
| YouTube | 2 | 0 | Both Data API cases seed MusicBrainz, whose series stopped at HTTP 503. |
| SoundCloud | 2 | 2 | Permission for the adapter's `api-v2` client-ID route was unconfirmed. Both album cases use mocked set responses. |
| Beatport | 2 | 2 | The permitted route requires partner API credentials and the adapter reads HTML. Both forms passed on recorded fixtures. |
| Hard Wax | 2 | 1 | JSON feed and product GET were replayed separately in fixtures. Automated access to both endpoints was unconfirmed. |
| Soundohm | 1 | 1 | Automated search and product GET were unconfirmed. Both were replayed locally. |
| Juno | 2 | 1 | The shop is documented to challenge automated requests. A permitted route was unconfirmed. |
| Forced Exposure | 1 | 1 | The documented route meets an AWS WAF challenge or HTTP 403. A permitted route was unconfirmed. |
| Bleep | 1 | 1 | The corpus reads store HTML. A permitted automated route was unconfirmed. |
| Phonica | 2 | 1 | The site's recorded search refusal and the required POST prevent a permitted FlareSolverr search run. Direct GET access was unconfirmed. Both paths were checked locally. |
| Boomkat | 1 | 1 | The storefront route has a documented challenge. The synthetic direct fixture above exercised real FlareSolverr. |
| Norman Records | 0 | 1 | The direct storefront route has a documented challenge. A permitted route was unconfirmed. |
| Genius | 2 | 0 | The API requires a token and the adapter can additionally fetch song HTML. A permitted end-to-end route was unconfirmed. |
| AllMusic | 2 | 1 | The catalogue route has a documented challenge. A permitted route was unconfirmed. |
| Album of the Year | 2 | 1 | The catalogue route has a documented challenge. A permitted route was unconfirmed. |
| Press Reviews | 3 | 0 | The corpus lacks live earlier-pass review links. Pitchfork, The Quietus and The Wire passed separately with synthetic MusicBrainz seeds and local review pages. |
| Resident Advisor | 1 | 0 | The scenario requires the site's GraphQL POST. A permitted route was unconfirmed. The request contract was verified with mocks. |
| NTS | 1 | 0 | Permission for automated use of the website's API endpoint was unconfirmed. |
| WFMU | 1 | 0 | The scenario requires the playlist search form POST. A permitted live route was unconfirmed. |
| Rate Your Music | 1 | 1 | Automated use requires express permission. Both forms passed with controlled fixtures. |
| WhoSampled | 1 | 1 | The name form constructs a track URL because robots rules exclude site search. Permission for automated use of track and sample detail pages was unconfirmed. Both forms passed on recorded fixtures. |
| 1001Tracklists | 1 | 1 | Search requires an HTML POST and the site is documented to gate track and set pages. A permitted route was unconfirmed. |

The five pilot adapters accounted for 25 scenarios. Replaying all three
modes against fixtures returned 71 passes and four expected
`incompatible_request` results. Bandcamp autocomplete or mobile details
used mock httpx, and the HTML facts used the selected mock transport.
Hard Wax feed searches used mock httpx in all modes. Its product HTML
and Soundohm's search and release pages produced the expected sourced
facts, including through mock FlareSolverr in `remote-html`.
MusicBrainz fixture requests used httpx with zero FlareSolverr calls
in all three modes. Phonica's product GET passed all three modes.
Its two search POST scenarios passed in `native-http` and were rejected
before sending the POST in `server` and `remote-html`.

The 14 fixture-only cases were skipped in all three modes without an
outbound attempt. Replaying those cases in memory against mock native
and remote transports returned 28 passes including expected identity,
fact and provenance. This covered Beatport, Deezer's HTML fallback,
the three Press Reviews publishers, Rate Your Music, SoundCloud albums
and WhoSampled.

## Live public API results, 2026-12-12

The network run used the same Deadwax image and the matrix runner with
an outbound API allowlist. It disabled cache and retries, used a
descriptive User-Agent, and serialized requests across modes. The
request guard stopped network traffic on responses indicating refusal
or throttling, including MusicBrainz's HTTP 503. All the observed
public responses used httpx and all rows had zero FlareSolverr calls.
API modes ran without a FlareSolverr dependency.

| Corpus scenario | Mode | Fetch | Parse and fact | Evidence |
| --- | --- | --- | --- | --- |
| `musicbrainz-track-search` | `native-http` | Three HTTP 200 responses and one HTTP 503 on a secondary request | Expected alternative rock tag with MusicBrainz provenance passed before the stop | Live httpx |
| MusicBrainz remaining search and direct cases | All remaining mode combinations | Skipped after the first HTTP 503 | Unobserved | Request guard |
| `itunes-track-search` | All three | HTTP 200 in each mode | Identity, expected fact and provenance passed in each mode | Live httpx |
| `itunes-track-url` | All three | HTTP 200 in each mode | Identity, expected fact and provenance passed in each mode | Live httpx |
| `itunes-album-search` | All three | HTTP 200 in each mode | Identity, expected fact and provenance passed in each mode | Live httpx |
| `itunes-album-url` | All three | HTTP 200 in each mode | Identity, expected fact and provenance passed in each mode | Live httpx |
| `wikipedia-album-search` | All three | MediaWiki article API HTTP 200 | Expected review fact and attributed request passed | Live httpx |
| `wikipedia-track-search` | All three | Wikidata and MediaWiki HTTP 200 | Expected fact extracted. The corpus requires a Wikidata exchange for the fact and the matrix could not confirm that attribution | Live httpx, `transport_unconfirmed` |
| `wikipedia-artist-search` | `native-http` | Wikidata HTTP 200 | Parser failed on the returned data | Live httpx |
| `wikipedia-artist-search` | `server`, `remote-html` | Wikidata and MediaWiki HTTP 200 | Parsed, expected fact missing | Live httpx |
| `wikipedia-track-url`, `wikipedia-album-url` | All three | The Wikimedia allowlist withheld the required MusicBrainz seed. No target API response | Unobserved | Request guard |
| `wikipedia-artist-url`, `wikipedia-label-search`, `wikipedia-label-url` | All three | Wikidata and MediaWiki HTTP 200, MusicBrainz seed withheld | Expected fact extracted. Its attribution to the required Wikidata exchange remains unconfirmed | Live httpx, partial |
| `secondhandsongs-track-search` | All three | Four HTTP 200 responses in each mode | Identity, expected fact and provenance passed in each mode | Live httpx |

After the MusicBrainz stop the matrix reports held exchanges as
failures. The independent Wikimedia run's allowlist excluded the
MusicBrainz seed and the two Wikipedia cases that depended on it
reported `not_found`. The outbound counts and request traces establish
the skips. The rollout plan tracks the artist search and attribution
findings in a follow-up stage.

The read-only public routes followed the
[MusicBrainz API limits](https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting),
[Apple Search API limits](https://performance-partners.apple.com/search-api),
[MediaWiki API etiquette](https://www.mediawiki.org/wiki/API:Etiquette/en)
and [SecondHandSongs API guidance](https://secondhandsongs.com/page/API/access).

## Authenticated API results, 2026-12-13

The second run used operator settings to authenticate to the Spotify
and Discogs APIs. The same guard restricted the Spotify token request
and catalogue GETs to the published hosts and paths. It restricted
Discogs to catalogue GETs and kept requests at least 2.45 seconds apart.
[Spotify Client Credentials](https://developer.spotify.com/personal/documentation/web-api/concepts/client-credentials-flow) ·
[Discogs API terms](https://support.discogs.com/hc/en-us/articles/360009334593-API-Terms-of-Use).

| Corpus scenario | Mode | Fetch | Parse and fact | Evidence |
| --- | --- | --- | --- | --- |
| `spotify-track-search` | All three | Token and catalogue HTTP 200 | Identity, expected fact and provenance passed in each mode | Live httpx |
| `spotify-track-url` | All three | Token and catalogue HTTP 200 | Identity, expected fact and provenance passed in each mode | Live httpx |
| `spotify-album-search` | All three | Token and catalogue HTTP 200 | Identity, expected fact and provenance passed in each mode | Live httpx |
| `spotify-album-url` | All three | Token and catalogue HTTP 200 | Identity, expected fact and provenance passed in each mode | Live httpx |
| `discogs-track-search` | `native-http` | One challenge or block page, origin status unreported | Unobserved | Live httpx attempt, `blocked` |
| Discogs remaining search and direct cases | All remaining mode combinations | Skipped after the first block | Unobserved | Request guard |

Across both dates, the guard admitted 151 external requests. The matrix
recorded 31 passing public API rows with expected source provenance.
External FlareSolverr HTML access remains unconfirmed. The controlled
Compose cases are the real FlareSolverr evidence for this stage.
