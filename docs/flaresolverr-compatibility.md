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

The skips marked "permission unconfirmed" or "route unconfirmed" are the
FlareSolverr baseline, not release blockers. The rollout plan re-opens
those routes on TRAWL: public HTML in stage 8 and block bypass in
stage 9.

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

## Public source routes follow-up, 2026-12-13

The route check covers 33 adapters, 63 search scenarios, 45 direct URL scenarios and 35 explicitly
unavailable operations from the current corpus. It uses the dated live
and controlled results above, the Wikimedia diagnostics replay on
2026-12-13, and the follow-up results below. Search and direct input
have separate tables. Direct input may still require several outgoing
requests. The source of a fact is the provenance URL in the dossier.

### Permission and request dependencies

The request columns in the scenario tables list the corpus selectors.
The notes here cover additional calls, published access guidance, and
the route to verify for held cases. Where permission is open, it must
cover the listed method and path, selected detail pages, and any
redirect destinations. A successful response from a storefront or
a historical robots observation establishes neither provider permission
nor the browser's outbound request set.

| Adapter | Route decision and next live check for held steps |
| --- | --- |
| Hard Wax | Confirm automated access to the JSON feed `GET /feeds/search.json?find=…` and independently to the product `GET /55357/burial/untrue/`. The feed uses HTTPX. Search needs both routes. The retail and privacy policies supplied no grant. [Terms](https://hardwax.com/terms/) · [Privacy](https://hardwax.com/privacy-policy/) |
| Soundohm | Confirm automated access to `GET /search?query=…` and separately `GET /product/untrue`. Search needs both. The retail and privacy policies supplied no grant. [Terms](https://cdn.soundohm.com/terms) · [Privacy](https://cdn.soundohm.com/privacy) |
| Spotify | Confirmed client-credentials token POST on `accounts.spotify.com`. Catalogue search, detail, and any album or track listings use Web API GET on `api.spotify.com`. [Client credentials](https://developer.spotify.com/documentation/web-api/tutorials/client-credentials-flow) |
| MusicBrainz | WS/2 search and ID lookup use GET. Releases, release groups, recordings, artist and label relations may trigger further WS/2 GETs. The 503 stop applies to both forms and to downstream seeds. A future permitted series needs one call per second at most and an identifying User-Agent. [Rate limits](https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting) |
| Odesli | Name searches need a Spotify URL from an earlier pass. One corpus search also includes MusicBrainz. Both forms reach `song.link/s/…` or `album.link/s/…`. Confirm automated landing-page and redirect access. The public API was retired. [API retirement](https://linktr.ee/help/en/articles/15201827-sunsetting-the-songlink-odesli-public-api) |
| iTunes | Confirmed hosted search and ID lookup on the Apple Search API. [Search API](https://performance-partners.apple.com/search-api) |
| Deezer | Confirm developer access for `api.deezer.com` catalogue search and ID GETs. The developer reference leads to login. The adapter can fall back to storefront search or track/album HTML, which requires separate confirmation. [Developer reference](https://developers.deezer.com/api) · [Developer terms](https://cdns-content.dzcdn.net/pdf/CGV-ww.pdf#page=27) |
| Discogs | The authenticated catalogue search block stays in effect. After the provider resolves it, verify search and ID GETs on `api.discogs.com`, including masters, releases, artists and labels returned by search. [API terms](https://support.discogs.com/hc/en-us/articles/360009334593-API-Terms-of-Use) |
| Bandcamp | Published policy restricts automated scraping. Permission is needed for autocomplete, any mobile details, and the track, release or storefront HTML separately. [Acceptable use](https://get.bandcamp.help/en/articles/15263124-bandcamp-s-acceptable-use-and-moderation-policy) |
| Last.fm | The configured key is present. The API terms require caching according to response headers, while the matrix disables caching. Confirm a compliant run for catalogue GET methods on `ws.audioscrobbler.com/2.0/`, including tag and similarity calls. Direct artist input goes to the API. [API terms, §4.3.4](https://www.last.fm/tr/api/tos) |
| Wikipedia / Wikidata | Use read-only Action API calls on the relevant Wikipedia editions and Wikidata, including article parsing, entity resolution, claims and linked labels. All four direct cases take MusicBrainz URLs. Full live direct verification needs a live WS/2 seed. [API etiquette](https://www.mediawiki.org/wiki/API:Etiquette/en) |
| ListenBrainz | Both forms rely on MusicBrainz IDs. The fact uses the published read-only popularity POST. The supporting pass also fetched Labs similarity, LB Radio, recording metadata, and CritiqueBrainz review routes through HTTPX. The verified dossier fact is the popularity metric. [Popularity API](https://listenbrainz.readthedocs.io/en/latest/users/api/popularity.html) · [Labs](https://labs.api.listenbrainz.org/) · [Core API](https://listenbrainz.readthedocs.io/en/latest/users/api/core.html) · [Review API](https://critiquebrainz.readthedocs.io/api/endpoints.html) |
| SecondHandSongs | Confirmed performance search, performance detail and work detail GETs. [API access](https://secondhandsongs.com/page/API/access) |
| KEXP | Confirm permission for `api.kexp.org/v2/plays/` and `/v2/shows/{id}/`. The track corpus includes MusicBrainz and the album can use artist and title. [KEXP terms](https://www.kexp.org/terms-and-conditions/) |
| YouTube | The configured Data API key is present. The corpus uses keyed `GET /youtube/v3/search` for video and playlist search, with a MusicBrainz identity seed. [Search.list](https://developers.google.com/youtube/data/reference/rest/v3/search/list) |
| SoundCloud | The adapter calls the website-facing `api-v2.soundcloud.com` with a client ID for search and resolve. Confirm access to those routes or implement the documented authenticated API routes. Both album cases use mocked set data. [Developer API](https://developers.soundcloud.com/docs/api/guide) |
| Beatport | Seek access to the partner API and a compatible adapter. The current search, track, release, and release-track listing HTML need separate permission. [Terms](https://support.beatport.com/hc/en-us/articles/4414997837716-Terms-and-Conditions) · [Integrations program](https://partnerportal.beatport.com/hc/en-us/articles/17275088682772-Beatport-Integrations-Program) |
| Juno | Confirm automated search and selected product GETs. The affiliate program documents linking and referral tracking. [Affiliate FAQ](https://affiliate.juno.co.uk/affiliates/faq.php) |
| Forced Exposure | Confirm `GET /SearchResult.html` and `GET /Catalog/…` separately. The wholesale contact page supplied no catalogue retrieval grant. [About and wholesale contact](https://www.forcedexposure.com/AboutUs.aspx) |
| Bleep | Confirm `GET /search/query` and the selected `/release/…` GET. Published shop terms supplied no grant for these paths. [Shop terms](https://bleep.com/terms-and-conditions?lang=de) |
| Phonica | The search POST was previously refused. Confirm the search path and track or artist retry with the provider. Confirm each product GET separately. FlareSolverr accepts HTML GET and cannot send the search POST. [Terms](https://www.phonicarecords.com/page/terms-and-conditions-4) |
| Boomkat | Confirm `GET /search` and selected product GET. The published shop policy supplied no grant. The controlled product URL verified Compose routing. [Shop terms](https://boomkat.com/help-and-support/terms-and-conditions) |
| Norman Records | Confirm `GET /records/94267-burial-untrue`. The available terms cover sales. [Sales terms](https://www.normanrecords.com/help/terms) |
| Genius | The configured developer token returned HTTP 200 on search, song details and referents. The separate song HTML GET for lyrics was held at the outbound allowlist. Confirm permission for that route before testing lyrics extraction live. [Developer API](https://docs.genius.com/) · [Site terms](https://genius.com/static/terms) |
| AllMusic | Site terms restrict automated catalogue access. Confirm a licensed route for search and album/song metadata. [Terms, §14.1](https://www.allmusic.com/terms-of-service) · [Metadata licensing](https://business.tivo.com/products-solutions/metadata/music-metadata) |
| Album of the Year | Seek written authorization covering search, album and single GETs or an agreed data route. [Terms](https://www.albumoftheyear.org/terms-of-use/) |
| Press Reviews | Each case needs an earlier-pass review link. Pitchfork’s terms restrict scraping. Confirm publisher access for the Quietus and Wire review GETs. The Quietus fixture URL is synthetic and needs a real authorized equivalent. [Pitchfork terms](https://pitchfork.com/terms-and-conditions/) · [The Quietus](https://thequietus.com/privacy-policy/) · [The Wire](https://www.thewire.co.uk/about/terms-of-use) |
| Resident Advisor | Search and review detail each use `POST /graphql`. The review page is the provenance URL. Get authorization for both GraphQL operations and use a transport that can send POST. [Terms](https://ra.co/terms) |
| NTS | Confirm automated `GET /api/v2/search` and `GET /api/v2/shows/…`. The supporter terms do not grant API use. [Terms](https://www.nts.live/terms-and-conditions) |
| WFMU | Confirm the form GET, search POST, and playlist detail GET separately. The required POST needs an HTTP client. [Terms](https://wfmu.org/terms-of-service/) |
| Rate Your Music | Obtain express permission for search and release GETs. The terms could not be retrieved from the publisher in this follow-up. [Terms copy](https://edit.tosdr.org/documents/1824) |
| WhoSampled | The search form constructs a track path. Both forms need track and sample detail GETs. Confirm permission for each. The primary terms were unavailable to the research tool. [Terms](https://www.whosampled.com/terms/) |
| 1001Tracklists | Confirm `POST /search/result.php` separately from track and set GETs. Both forms need the set detail. No documented public grant was found for these paths. |

An earlier session observed HTTP 200 on both pilot shops' robots files
and no default-group exclusion for the pilot paths. Neither shop's
live search or product endpoint was requested during the initial pass.
The [authorized pilot replay](#authorized-pilot-replay-2026-12-13) adds
the later live HTTPX results. No public
HTML browser run was eligible because site authorization and a
route-level egress restriction for Chromium redirects and subresources
were unconfirmed. The internal-network Compose evidence above remains
the real FlareSolverr comparison. The API evidence establishes HTTPX
and zero FlareSolverr calls on the observed API paths.

### Follow-up API exchanges

The follow-up ran `native-http` with cache, retries, and browser
fallback disabled. It spaced outbound requests at least two seconds
apart, checked each request against an HTTPS host, method and path
allowlist, and applied the same checks to redirect requests. The guard
used one source-wide stop for refusals, challenges and throttling.
No new provider stop or outbound redirect occurred in these exchanges.
The existing MusicBrainz and Discogs stops were preserved.

| Target | Scenarios | Outbound fetch | Fact |
| --- | ---: | --- | --- |
| Genius | 1 | Three HTTP 200 responses for search, song details and referents. One HTML request withheld before network I/O. | Song URL. Lyrics remain a separate fixture-tested path. |
| Wikimedia | 4 | Sixteen HTTP 200 responses across Wikidata and the English Wikipedia Action API. Eleven MusicBrainz calls were replayed locally. | Track genre, album review source, artist genre and label relation. |
| ListenBrainz | 4 | Four HTTP 200 responses on the popularity-only pass. The expanded pass returned 20 HTTP 200 responses, covering popularity, Labs, LB Radio, recording metadata and CritiqueBrainz. Both passes replayed 18 MusicBrainz calls each. | Recording and release-group listen metric. The corpus assertion covers the metric. |
| YouTube | 2 | Two HTTP 200 responses from the Data API search. Ten MusicBrainz calls were replayed locally. | Matching video and playlist links. |

All 45 outbound responses used HTTPX. No FlareSolverr calls were
recorded. The MusicBrainz replays establish the target API behavior
with a known seed and leave the full live dependency chain unverified.
The public HTML and mandatory website POST permission gaps remain in
the route table.

### Scenario results

FS means FlareSolverr. A fact marked as returned passed the corpus
identity, provenance and fact-producing exchange checks. In a held row
the fact and URL identify the expected witness. Mock fixture evidence
records a fact only when the matrix evaluated it for that case and
mode. Adapter fixture tests cover the remaining held sources at the
adapter level. Their HTTPX transport is mocked. See the route table for
permission, auxiliary calls and redirect gates.

#### Search input

| Scenario | Expected fact and provenance | Target requests | Fetch, fact and actual transport |
| --- | --- | --- | --- |
| `hardwax-album-search` | `Hard Wax` [source](https://hardwax.com/55357/burial/untrue/) (`texts.*.publication`) | `GET hardwax.com/feeds/search.json`<br>`GET hardwax.com/55357/burial/untrue/` | Live held (listed route permission unconfirmed) · `native-http` — fixture 200, fact via mock httpx · `server` — fixture 200, fact via mock httpx · `remote-html` — origin unknown, fact via mock flaresolverr |
| `hardwax-track-search` | `Untrue` [source](https://hardwax.com/55357/burial/untrue/) (`relations.*.target.name`) | `GET hardwax.com/feeds/search.json`<br>`GET hardwax.com/55357/burial/untrue/` | Live held (listed route permission unconfirmed) · `native-http` — fixture 200, fact via mock httpx · `server` — fixture 200, fact via mock httpx · `remote-html` — origin unknown, fact via mock flaresolverr |
| `soundohm-album-search` | `Electronic` [source](https://www.soundohm.com/product/untrue) (`tags.*.name`) | `GET www.soundohm.com/search`<br>`GET www.soundohm.com/product/untrue` | Live held (listed route permission unconfirmed) · `native-http` — fixture 200, fact via mock httpx · `server` — fixture 200, fact via mock httpx · `remote-html` — origin unknown, fact via mock flaresolverr |
| `spotify-track-search` | link URL [URL](https://open.spotify.com/track/6LgJvl0Xdtc73RJ1mmpotq) (`links.*.url`) | `POST accounts.spotify.com/api/token`<br>`GET api.spotify.com/v1/search`<br>`GET api.spotify.com/v1/tracks/6LgJvl0Xdtc73RJ1mmpotq` | Live API, stage 3, all three modes · HTTP 200 · fact via HTTPX, 0 FS |
| `spotify-album-search` | link URL [URL](https://open.spotify.com/album/57o6rhS5v8qPeRPzrNRWF9) (`links.*.url`) | `POST accounts.spotify.com/api/token`<br>`GET api.spotify.com/v1/search`<br>`GET api.spotify.com/v1/albums/57o6rhS5v8qPeRPzrNRWF9` | Live API, stage 3, all three modes · HTTP 200 · fact via HTTPX, 0 FS |
| `musicbrainz-track-search` | `alternative rock` [source](https://musicbrainz.org/recording/9f9cf187-d6f9-437f-9d98-d59cdbd52757) (`tags.*.name`) | `GET musicbrainz.org/ws/2/recording`<br>`GET musicbrainz.org/ws/2/recording/9f9cf187-d6f9-437f-9d98-d59cdbd52757` | Live API, 2026-12-12, `native-http` · 3× HTTP 200 · fact via HTTPX, 0 FS · auxiliary 503 halted series |
| `musicbrainz-album-search` | `ambient` [source](https://musicbrainz.org/release-group/c708125f-d48f-4614-83ca-d4c0ec88204c) (`tags.*.name`) | `GET musicbrainz.org/ws/2/release-group`<br>`GET musicbrainz.org/ws/2/release-group/c708125f-d48f-4614-83ca-d4c0ec88204c` | Live held (prior HTTP 503) · `native-http` — fixture 200, fact via mock httpx · `server` — fixture 200, fact via mock httpx · `remote-html` — fixture 200, fact via mock httpx |
| `musicbrainz-artist-search` | `idm` [source](https://musicbrainz.org/artist/f22942a1-6f70-4f48-866e-238cb2308fbd) (`tags.*.name`) | `GET musicbrainz.org/ws/2/artist`<br>`GET musicbrainz.org/ws/2/artist/f22942a1-6f70-4f48-866e-238cb2308fbd` | Live held (prior HTTP 503) · `native-http` — fixture 200, fact via mock httpx · `server` — fixture 200, fact via mock httpx · `remote-html` — fixture 200, fact via mock httpx |
| `musicbrainz-label-search` | `electronic` [source](https://musicbrainz.org/label/46f0f4cd-8aab-4b33-b698-f459faf64190) (`tags.*.name`) | `GET musicbrainz.org/ws/2/label`<br>`GET musicbrainz.org/ws/2/label/46f0f4cd-8aab-4b33-b698-f459faf64190` | Live held (prior HTTP 503) · `native-http` — fixture 200, fact via mock httpx · `server` — fixture 200, fact via mock httpx · `remote-html` — fixture 200, fact via mock httpx |
| `odesli-track-search` | `https://www.deezer.com/track/138539973` [source](https://song.link/s/6LgJvl0Xdtc73RJ1mmpotq) (`links.*.url`) | `GET song.link/` → `song.link/s/6LgJvl0Xdtc73RJ1mmpotq`<br>Seed musicbrainz | Live held (MusicBrainz stop and landing-page permission) · recorded adapter fixtures and tests (mock HTTPX · exact matrix result unmeasured) |
| `odesli-album-search` | `https://www.deezer.com/album/13058972` [source](https://album.link/s/57o6rhS5v8qPeRPzrNRWF9) (`links.*.url`) | `GET song.link/` → `album.link/s/57o6rhS5v8qPeRPzrNRWF9`<br>Seed spotify | Live held (listed route permission unconfirmed) · recorded adapter fixtures and tests (mock HTTPX · exact matrix result unmeasured) |
| `itunes-track-search` | `Rock` [source](https://music.apple.com/us/album/song-to-the-siren/41373936?i=41373465) (`tags.*.name`) | `GET itunes.apple.com/search` | Live API, stage 3, all three modes · HTTP 200 · fact via HTTPX, 0 FS |
| `itunes-album-search` | `Electronic` [source](https://music.apple.com/us/album/for-those-of-you-who-have-never-and-also-those-who-have/1111704765) (`tags.*.name`) | `GET itunes.apple.com/search` | Live API, stage 3, all three modes · HTTP 200 · fact via HTTPX, 0 FS |
| `deezer-track-search-api` | link URL [URL](https://www.deezer.com/track/138539973) (`links.*.url`) | `GET api.deezer.com/search/track`<br>`GET api.deezer.com/track/138539973` | Live held (developer access unconfirmed) · recorded adapter fixtures and tests (mock HTTPX · exact matrix result unmeasured) |
| `deezer-album-search-api` | link URL [URL](https://www.deezer.com/album/13058972) (`links.*.url`) | `GET api.deezer.com/search/album`<br>`GET api.deezer.com/album/13058972` | Live held (developer access unconfirmed) · recorded adapter fixtures and tests (mock HTTPX · exact matrix result unmeasured) |
| `discogs-track-search` | `Alternative Rock` [source](https://www.discogs.com/master/21491) (`tags.*.name`) | `GET api.discogs.com/database/search`<br>`GET api.discogs.com/masters/21491` | Live attempt, 2026-12-13, `native-http` · blocked, origin status unknown · HTTPX attempt, no fact · remainder held |
| `discogs-album-search` | `Simon Davey` [source](https://www.discogs.com/release/8541536) (`credits.*.name`) | `GET api.discogs.com/database/search`<br>`GET api.discogs.com/releases/8541536` | Live held (prior search block) · recorded adapter fixtures and tests (mock HTTPX · exact matrix result unmeasured) |
| `discogs-artist-search` | `wiki` [source](https://www.discogs.com/artist/45) (`texts.*.kind`) | `GET api.discogs.com/database/search`<br>`GET api.discogs.com/artists/45` | Live held (prior search block) · recorded adapter fixtures and tests (mock HTTPX · exact matrix result unmeasured) |
| `discogs-label-search` | `Warp Records Limited` [source](https://www.discogs.com/label/23528) (`relations.*.target.name`) | `GET api.discogs.com/database/search`<br>`GET api.discogs.com/labels/23528` | Live held (prior search block) · recorded adapter fixtures and tests (mock HTTPX · exact matrix result unmeasured) |
| `bandcamp-track-search` | `OK Computer` [source](https://radiohead.bandcamp.com/track/paranoid-android) (`relations.*.target.name`) | `POST bandcamp.com/api/bcsearch_public_api/1/autocomplete_elastic`<br>`GET radiohead.bandcamp.com/track/paranoid-android` | Live held (site automation restriction) · `native-http` — fixture 200, fact via mock httpx · `server` — fixture 200, fact via mock httpx · `remote-html` — origin unknown, fact via mock flaresolverr |
| `bandcamp-album-search` | `ambient` [source](https://brianleeds.bandcamp.com/album/for-those-of-you-who-have-never-and-also-those-who-have) (`tags.*.name`) | `POST bandcamp.com/api/bcsearch_public_api/1/autocomplete_elastic`<br>`GET brianleeds.bandcamp.com/album/for-those-of-you-who-have-never-and-also-those-who-have` | Live held (site automation restriction) · `native-http` — fixture 200, fact via mock httpx · `server` — fixture 200, fact via mock httpx · `remote-html` — origin unknown, fact via mock flaresolverr |
| `bandcamp-artist-search` | `https://aphextwin.bandcamp.com/` [source](https://aphextwin.bandcamp.com/music) (`links.*.url`) | `POST bandcamp.com/api/bcsearch_public_api/1/autocomplete_elastic`<br>`GET aphextwin.bandcamp.com/music` | Live held (site automation restriction) · `native-http` — fixture 200, fact via mock httpx · `server` — fixture 200, fact via mock httpx · `remote-html` — origin unknown, fact via mock flaresolverr |
| `bandcamp-label-search` | `https://hyperdub.bandcamp.com/` [source](https://hyperdub.bandcamp.com/music) (`links.*.url`) | `POST bandcamp.com/api/bcsearch_public_api/1/autocomplete_elastic`<br>`GET hyperdub.bandcamp.com/music` | Live held (site automation restriction) · `native-http` — fixture 200, fact via mock httpx · `server` — fixture 200, fact via mock httpx · `remote-html` — origin unknown, fact via mock flaresolverr |
| `lastfm-track-search` | `wiki` [source](https://www.last.fm/music/Radiohead/_/Paranoid+Android) (`texts.*.kind`) | `GET ws.audioscrobbler.com/2.0/` (method query) | Live held (response-header cache requirement) · recorded adapter fixtures and tests (mock HTTPX · exact matrix result unmeasured) |
| `lastfm-album-search` | `ambient` [source](https://www.last.fm/music/Huerco+S./For+Those+Of+You+Who+Have+Never) (`tags.*.name`) | `GET ws.audioscrobbler.com/2.0/` (method query) | Live held (response-header cache requirement) · recorded adapter fixtures and tests (mock HTTPX · exact matrix result unmeasured) |
| `lastfm-artist-search` | `idm` [source](https://www.last.fm/music/Aphex+Twin) (`tags.*.name`) | `GET ws.audioscrobbler.com/2.0/` (method query) | Live held (response-header cache requirement) · recorded adapter fixtures and tests (mock HTTPX · exact matrix result unmeasured) |
| `wikipedia-track-search` | `art rock` [source](https://www.wikidata.org/wiki/Q2314974) (`tags.*.name`) | `GET www.wikidata.org/w/api.php?action=wbgetentities&ids=Q2314974&props=labels%7Cclaims%7Csitelinks` | Live API, 2026-12-13, `native-http` · API 200, fact via HTTPX, 0 FS |
| `wikipedia-album-search` | `Metacritic` [source](https://en.wikipedia.org/wiki/For_Those_of_You_Who_Have_Never) (`texts.*.publication`) | `GET en.wikipedia.org/w/api.php?action=parse&page=For+Those+of+You+Who+Have+Never+%28And+Also+Those+Who+Have%29`<br>Seed musicbrainz | Live API, 2026-12-13, all three modes proven across the two runs · API 200 · fact via HTTPX, 0 FS |
| `wikipedia-artist-search` | `https://www.wikidata.org/wiki/Q487125` [source](https://www.wikidata.org/wiki/Q650555) (`relations.*.target.url`) | `GET www.wikidata.org/w/api.php?action=wbgetentities&props=labels%7Caliases%7Cclaims%7Csitelinks` | Live API, 2026-12-13, `native-http` · API 200, fact via HTTPX, 0 FS |
| `wikipedia-label-search` | `Disciples` [source](https://www.wikidata.org/wiki/Q543707) (`relations.*.target.name`) | `GET www.wikidata.org/w/api.php?action=wbgetentities&props=labels%7Caliases%7Cclaims%7Csitelinks`<br>Seed musicbrainz | Live API, 2026-12-13, `native-http` · API 200, fact via HTTPX, 0 FS |
| `listenbrainz-track-search` | `listens` [source](https://listenbrainz.org/track/9f9cf187-d6f9-437f-9d98-d59cdbd52757/) (`metrics.*.kind`) | `POST api.listenbrainz.org/1/popularity/recording`<br>Seed musicbrainz | Live with recorded seed, `native-http` · 7× HTTP 200 · fact via HTTPX, 0 FS |
| `listenbrainz-album-search` | `listens` [source](https://listenbrainz.org/album/c708125f-d48f-4614-83ca-d4c0ec88204c/) (`metrics.*.kind`) | `POST api.listenbrainz.org/1/popularity/release-group`<br>Seed musicbrainz | Live with recorded seed, `native-http` · 3× HTTP 200 · fact via HTTPX, 0 FS |
| `secondhandsongs-track-search` | `Larry Beckett` [source](https://secondhandsongs.com/work/6412) (`credits.*.name`) | `GET api.secondhandsongs.com/search/performance`<br>`GET api.secondhandsongs.com/work/6412` | Live API, stage 3, all three modes · HTTP 200 · fact via HTTPX, 0 FS |
| `kexp-track-search` | `broadcast` [source](https://www.kexp.org/playlist/) (`relations.*.kind`) | `GET api.kexp.org/v2/plays/`<br>Seed musicbrainz | Live held (MusicBrainz stop and plays/show permission) · recorded adapter fixtures and tests (mock HTTPX · exact matrix result unmeasured) |
| `kexp-album-search` | `broadcast` [source](https://www.kexp.org/playlist/) (`relations.*.kind`) | `GET api.kexp.org/v2/plays/` | Live held (listed route permission unconfirmed) · recorded adapter fixtures and tests (mock HTTPX · exact matrix result unmeasured) |
| `youtube-track-search` | link URL [URL](https://www.youtube.com/watch?v=Lt8AfIeJOxw) (`links.*.url`) | `GET www.googleapis.com/youtube/v3/search`<br>Seed musicbrainz | Live with recorded seed, `native-http` · 1× HTTP 200 · fact via HTTPX, 0 FS |
| `youtube-album-search` | link URL [URL](https://www.youtube.com/playlist?list=PLPbXOk5vElef0sE3WqT9M0ul5AEI_eENC) (`links.*.url`) | `GET www.googleapis.com/youtube/v3/search`<br>Seed musicbrainz | Live with recorded seed, `native-http` · 1× HTTP 200 · fact via HTTPX, 0 FS |
| `soundcloud-track-search` | link URL [URL](https://soundcloud.com/radiohead/paranoid-android) (`links.*.url`) | `GET api-v2.soundcloud.com/search/tracks`<br>`GET api-v2.soundcloud.com/resolve` | Live held (website API route unconfirmed) · adapter fixture tests (mock HTTPX · exact matrix result unmeasured) |
| `soundcloud-album-search` | link URL [URL](https://soundcloud.com/burial/sets/untrue) (`links.*.url`) | `GET api-v2.soundcloud.com/search/albums`<br>`GET api-v2.soundcloud.com/resolve` | Live held (website API route unconfirmed) · `native-http` — fixture 200, fact via mock httpx · `remote-html` — fixture 200, fact via mock httpx |
| `beatport-track-search` | `Pop` [source](https://www.beatport.com/track/missing/27201133) (`tags.*.name`) | `GET www.beatport.com/search/tracks`<br>`GET www.beatport.com/track/missing/27201133` | Live held (partner API required for approved route) · `native-http` — fixture 200, fact via mock httpx · `remote-html` — origin unknown, fact via mock flaresolverr |
| `beatport-album-search` | `Four Tet` [source](https://www.beatport.com/release/nothing-left-to-lose/4075859) (`credits.*.name`) | `GET www.beatport.com/search/releases`<br>`GET www.beatport.com/release/nothing-left-to-lose/4075859` | Live held (partner API required for approved route) · `native-http` — fixture 200, fact via mock httpx · `remote-html` — origin unknown, fact via mock flaresolverr |
| `juno-album-search` | `Deep Dubstep` [source](https://www.juno.co.uk/products/burial-untrue-vinyl/285827-01/) (`tags.*.name`) | `GET www.juno.co.uk/search/`<br>`GET www.juno.co.uk/products/burial-untrue-vinyl/285827-01/` | Live held (listed route permission unconfirmed) · adapter fixture tests (mock HTTPX · exact matrix result unmeasured) |
| `juno-track-search` | `Untrue` [source](https://www.juno.co.uk/products/burial-untrue-vinyl/285827-01/) (`relations.*.target.name`) | `GET www.juno.co.uk/search/`<br>`GET www.juno.co.uk/products/burial-untrue-vinyl/285827-01/` | Live held (listed route permission unconfirmed) · adapter fixture tests (mock HTTPX · exact matrix result unmeasured) |
| `forcedexposure-album-search` | `label` [source](https://www.forcedexposure.com/Catalog/andy-stott-late-loop-lp/LOVE.154LP.html) (`texts.*.kind`) | `GET www.forcedexposure.com/SearchResult.html`<br>`GET www.forcedexposure.com/Catalog/andy-stott-late-loop-lp/LOVE.154LP.html` | Live held (listed route permission unconfirmed) · adapter fixture tests (mock HTTPX · exact matrix result unmeasured) |
| `bleep-album-search` | `Dubstep` [source](https://bleep.com/release/) (`tags.*.name`) | `GET bleep.com/search/query`<br>`GET bleep.com/release/13113-burial-untrue` | Live held (listed route permission unconfirmed) · adapter fixture tests (mock HTTPX · exact matrix result unmeasured) |
| `phonica-album-search` | link URL [URL](https://www.phonicarecords.com/product/burial-truant-rough-sleeper-cd-hyperdub/111125) (`links.*.url`) | `POST www.phonicarecords.com/api/product/json_category_search/Truant/0`<br>`GET www.phonicarecords.com/product/burial-truant-rough-sleeper-cd-hyperdub/111125` | Live held (prior search POST refusal) · `native-http` — fixture 200, fact via mock httpx · `server` — incompatible POST, no fact · `remote-html` — incompatible POST, no fact |
| `phonica-track-search` | `Truant / Rough Sleeper` [source](https://www.phonicarecords.com/product/burial-truant-rough-sleeper-hyperdub/111124) (`relations.*.target.name`) | `POST www.phonicarecords.com/api/product/json_category_search/Rough%20Sleeper/0`<br>`POST www.phonicarecords.com/api/product/json_category_search/Burial/0`<br>`GET www.phonicarecords.com/product/burial-truant-rough-sleeper-hyperdub/111124` | Live held (prior search POST refusal) · `native-http` — fixture 200, fact via mock httpx · `server` — incompatible POST, no fact · `remote-html` — incompatible POST, no fact |
| `boomkat-album-search` | `Dubstep` [source](https://boomkat.com/artists/burial/releases/rpwizvhj/untrue-c8630b) (`tags.*.name`) | `GET boomkat.com/search`<br>`GET boomkat.com/artists/burial/releases/rpwizvhj/untrue-c8630b` | Live held (listed route permission unconfirmed) · adapter fixture tests (mock HTTPX · exact matrix result unmeasured) |
| `genius-track-search-api` | link URL [URL](https://genius.com/Radiohead-paranoid-android-lyrics) (`links.*.url`) | `GET api.genius.com/search`<br>`GET api.genius.com/songs/` | Live API, `native-http` · 3× HTTP 200 · fact via HTTPX, 0 FS |
| `genius-track-search-song-html` | `lyrics` [source](https://genius.com/Radiohead-paranoid-android-lyrics) (`texts.*.kind`) | `GET api.genius.com/search`<br>`GET api.genius.com/songs/`<br>`GET genius.com/Radiohead-paranoid-android-lyrics` | Live held (song HTML withheld) · adapter fixture tests (mock HTTPX · exact matrix result unmeasured) |
| `allmusic-album-search` | `Stephen Thomas Erlewine` [source](https://www.allmusic.com/album/ok-computer-mw0000024289) (`texts.*.author`) | `GET www.allmusic.com/search/albums/`<br>`GET www.allmusic.com/album/ok-computer-mw0000024289` | Live held (provider authorization required) · adapter fixture tests (mock HTTPX · exact matrix result unmeasured) |
| `allmusic-track-search` | `AllMusic` [source](https://www.allmusic.com/song/karma-police-t1416670) (`review_links.*.publication`) | `GET www.allmusic.com/search/songs/`<br>`GET www.allmusic.com/song/karma-police-t1416670` | Live held (provider authorization required) · adapter fixture tests (mock HTTPX · exact matrix result unmeasured) |
| `albumoftheyear-album-search` | `Art Rock` [source](https://www.albumoftheyear.org/album/362-radiohead-ok-computer.php) (`tags.*.name`) | `GET www.albumoftheyear.org/search/`<br>`GET www.albumoftheyear.org/album/362-radiohead-ok-computer.php` | Live held (provider authorization required) · adapter fixture tests (mock HTTPX · exact matrix result unmeasured) |
| `albumoftheyear-track-search` | `There, There` [source](https://www.albumoftheyear.org/album/54781-radiohead-there-there.php) (`relations.*.target.name`) | `GET www.albumoftheyear.org/search/`<br>`GET www.albumoftheyear.org/album/54781-radiohead-there-there.php` | Live held (provider authorization required) · adapter fixture tests (mock HTTPX · exact matrix result unmeasured) |
| `pressreviews-album-search-pitchfork` | `Pitchfork` [source](https://pitchfork.com/reviews/albums/6659-amnesiac/) (`texts.*.publication`) | `GET pitchfork.com/reviews/albums/6659-amnesiac/`<br>Seed musicbrainz | Live held (earlier-pass link and publisher access) · `native-http` — fixture 200, fact via mock httpx · `remote-html` — origin unknown, fact via mock flaresolverr |
| `pressreviews-album-search-quietus` | `The Quietus` [source](https://thequietus.com/quietus-reviews/album-of-the-week/example/) (`texts.*.publication`) | `GET thequietus.com/quietus-reviews/album-of-the-week/example/`<br>Seed musicbrainz | Live held (earlier-pass link and publisher access) · `native-http` — fixture 200, fact via mock httpx · `remote-html` — origin unknown, fact via mock flaresolverr |
| `pressreviews-album-search-wire` | `The Wire` [source](https://www.thewire.co.uk/in-writing/essays/hen-ogledd-reviewed) (`texts.*.publication`) | `GET www.thewire.co.uk/in-writing/essays/hen-ogledd-reviewed`<br>Seed musicbrainz | Live held (earlier-pass link and publisher access) · `native-http` — fixture 200, fact via mock httpx · `remote-html` — origin unknown, fact via mock flaresolverr |
| `ra-album-search` | `Resident Advisor` [source](https://ra.co/reviews/4920) (`texts.*.publication`) | `POST ra.co/graphql` (#1)<br>`POST ra.co/graphql` (#2) | Live held (provider authorization required) · adapter fixture tests (mock HTTPX · exact matrix result unmeasured) |
| `nts-track-search` | `broadcast` [source](https://www.nts.live/shows/) (`relations.*.kind`) | `GET www.nts.live/api/v2/search`<br>`GET www.nts.live/api/v2/shows/` | Live held (listed route permission unconfirmed) · adapter fixture tests (mock HTTPX · exact matrix result unmeasured) |
| `wfmu-track-search` | `broadcast` [source](https://wfmu.org/playlists/shows/) (`relations.*.kind`) | `GET wfmu.org/artistbrowser.php`<br>`POST wfmu.org/artistbrowser.php`<br>`GET wfmu.org/playlists/shows/` | Live held (listed route permission unconfirmed) · adapter fixture tests (mock HTTPX · exact matrix result unmeasured) |
| `rateyourmusic-album-search` | `Art Rock` [source](https://rateyourmusic.com/release/album/radiohead/ok-computer/) (`tags.*.name`) | `GET rateyourmusic.com/search`<br>`GET rateyourmusic.com/release/album/radiohead/ok-computer/` | Live held (provider authorization required) · `native-http` — fixture 200, fact via mock httpx · `remote-html` — origin unknown, fact via mock flaresolverr |
| `whosampled-track-search` | `8` [source](https://www.whosampled.com/sample/) (`relations.*.recording_offset`) | `GET www.whosampled.com/Daft-Punk/One-More-Time/`<br>`GET www.whosampled.com/sample/` | Live held (listed route permission unconfirmed) · `native-http` — fixture 200, fact via mock httpx · `remote-html` — origin unknown, fact via mock flaresolverr |
| `tracklists-track-search` | `Eric Hamilton` [source](https://www.1001tracklists.com/tracklist/) (`relations.*.target.artist`) | `POST www.1001tracklists.com/search/result.php`<br>`GET www.1001tracklists.com/track/j4rvgx/daft-punk-one-more-time/index.html`<br>`GET www.1001tracklists.com/tracklist/` | Live held (listed route permission unconfirmed) · adapter fixture tests (mock HTTPX · exact matrix result unmeasured) |

#### Direct URL input

| Scenario | Expected fact and provenance | Target requests | Fetch, fact and actual transport |
| --- | --- | --- | --- |
| `hardwax-album-url` | `Hard Wax` [source](https://hardwax.com/55357/burial/untrue/) (`texts.*.publication`) | `GET hardwax.com/55357/burial/untrue/` | Live held (listed route permission unconfirmed) · `native-http` — fixture 200, fact via mock httpx · `server` — fixture 200, fact via mock httpx · `remote-html` — origin unknown, fact via mock flaresolverr |
| `soundohm-album-url` | `Electronic` [source](https://www.soundohm.com/product/untrue) (`tags.*.name`) | `GET www.soundohm.com/product/untrue` | Live held (listed route permission unconfirmed) · `native-http` — fixture 200, fact via mock httpx · `server` — fixture 200, fact via mock httpx · `remote-html` — origin unknown, fact via mock flaresolverr |
| `spotify-track-url` | link URL [URL](https://open.spotify.com/track/6LgJvl0Xdtc73RJ1mmpotq) (`links.*.url`) | `POST accounts.spotify.com/api/token`<br>`GET api.spotify.com/v1/tracks/6LgJvl0Xdtc73RJ1mmpotq` | Live API, stage 3, all three modes · HTTP 200 · fact via HTTPX, 0 FS |
| `spotify-album-url` | link URL [URL](https://open.spotify.com/album/57o6rhS5v8qPeRPzrNRWF9) (`links.*.url`) | `POST accounts.spotify.com/api/token`<br>`GET api.spotify.com/v1/albums/57o6rhS5v8qPeRPzrNRWF9` | Live API, stage 3, all three modes · HTTP 200 · fact via HTTPX, 0 FS |
| `musicbrainz-track-url` | `alternative rock` [source](https://musicbrainz.org/recording/9f9cf187-d6f9-437f-9d98-d59cdbd52757) (`tags.*.name`) | `GET musicbrainz.org/ws/2/recording/9f9cf187-d6f9-437f-9d98-d59cdbd52757` | Live held (prior HTTP 503) · `native-http` — fixture 200, fact via mock httpx · `server` — fixture 200, fact via mock httpx · `remote-html` — fixture 200, fact via mock httpx |
| `musicbrainz-album-url` | `ambient` [source](https://musicbrainz.org/release-group/c708125f-d48f-4614-83ca-d4c0ec88204c) (`tags.*.name`) | `GET musicbrainz.org/ws/2/release-group/c708125f-d48f-4614-83ca-d4c0ec88204c` | Live held (prior HTTP 503) · `native-http` — fixture 200, fact via mock httpx · `server` — fixture 200, fact via mock httpx · `remote-html` — fixture 200, fact via mock httpx |
| `musicbrainz-artist-url` | `idm` [source](https://musicbrainz.org/artist/f22942a1-6f70-4f48-866e-238cb2308fbd) (`tags.*.name`) | `GET musicbrainz.org/ws/2/artist/f22942a1-6f70-4f48-866e-238cb2308fbd` | Live held (prior HTTP 503) · `native-http` — fixture 200, fact via mock httpx · `server` — fixture 200, fact via mock httpx · `remote-html` — fixture 200, fact via mock httpx |
| `musicbrainz-label-url` | `electronic` [source](https://musicbrainz.org/label/46f0f4cd-8aab-4b33-b698-f459faf64190) (`tags.*.name`) | `GET musicbrainz.org/ws/2/label/46f0f4cd-8aab-4b33-b698-f459faf64190` | Live held (prior HTTP 503) · `native-http` — fixture 200, fact via mock httpx · `server` — fixture 200, fact via mock httpx · `remote-html` — fixture 200, fact via mock httpx |
| `odesli-track-url` | `https://www.deezer.com/track/138539973` [source](https://song.link/s/6LgJvl0Xdtc73RJ1mmpotq) (`links.*.url`) | `GET song.link/` → `song.link/s/6LgJvl0Xdtc73RJ1mmpotq` | Live held (listed route permission unconfirmed) · recorded adapter fixtures and tests (mock HTTPX · exact matrix result unmeasured) |
| `odesli-album-url` | `https://www.deezer.com/album/13058972` [source](https://album.link/s/57o6rhS5v8qPeRPzrNRWF9) (`links.*.url`) | `GET song.link/` → `album.link/s/57o6rhS5v8qPeRPzrNRWF9` | Live held (listed route permission unconfirmed) · recorded adapter fixtures and tests (mock HTTPX · exact matrix result unmeasured) |
| `itunes-track-url` | `Alternative` [source](https://music.apple.com/us/album/paranoid-android/1097861387?i=1097861770) (`tags.*.name`) | `GET itunes.apple.com/lookup` | Live API, stage 3, all three modes · HTTP 200 · fact via HTTPX, 0 FS |
| `itunes-album-url` | `Electronic` [source](https://music.apple.com/us/album/for-those-of-you-who-have-never-and-also-those-who-have/1111704765) (`tags.*.name`) | `GET itunes.apple.com/lookup` | Live API, stage 3, all three modes · HTTP 200 · fact via HTTPX, 0 FS |
| `deezer-track-url-api` | link URL [URL](https://www.deezer.com/track/138539973) (`links.*.url`) | `GET api.deezer.com/track/138539973` | Live held (developer access unconfirmed) · recorded adapter fixtures and tests (mock HTTPX · exact matrix result unmeasured) |
| `deezer-track-url-html-fallback` | link URL [URL](https://www.deezer.com/track/138539973) (`links.*.url`) | `GET api.deezer.com/track/138539973`<br>`GET www.deezer.com/track/138539973` | Live held (HTML fallback permission open) · `native-http` — fixture 200, fact via mock httpx · `remote-html` — origin unknown, fact via mock flaresolverr |
| `deezer-album-url-api` | link URL [URL](https://www.deezer.com/album/13058972) (`links.*.url`) | `GET api.deezer.com/album/13058972` | Live held (developer access unconfirmed) · recorded adapter fixtures and tests (mock HTTPX · exact matrix result unmeasured) |
| `discogs-album-url` | `Simon Davey` [source](https://www.discogs.com/release/8541536) (`credits.*.name`) | `GET api.discogs.com/releases/8541536` | Live held (prior search block) · recorded adapter fixtures and tests (mock HTTPX · exact matrix result unmeasured) |
| `discogs-artist-url` | `wiki` [source](https://www.discogs.com/artist/45) (`texts.*.kind`) | `GET api.discogs.com/artists/45` | Live held (prior search block) · recorded adapter fixtures and tests (mock HTTPX · exact matrix result unmeasured) |
| `discogs-label-url` | `Warp Records Limited` [source](https://www.discogs.com/label/23528) (`relations.*.target.name`) | `GET api.discogs.com/labels/23528` | Live held (prior search block) · recorded adapter fixtures and tests (mock HTTPX · exact matrix result unmeasured) |
| `bandcamp-track-url` | `OK Computer` [source](https://radiohead.bandcamp.com/track/paranoid-android) (`relations.*.target.name`) | `GET radiohead.bandcamp.com/track/paranoid-android` | Live held (site automation restriction) · `native-http` — fixture 200, fact via mock httpx · `server` — fixture 200, fact via mock httpx · `remote-html` — origin unknown, fact via mock flaresolverr |
| `bandcamp-album-url` | `ambient` [source](https://brianleeds.bandcamp.com/album/for-those-of-you-who-have-never-and-also-those-who-have) (`tags.*.name`) | `GET brianleeds.bandcamp.com/album/for-those-of-you-who-have-never-and-also-those-who-have` | Live held (site automation restriction) · `native-http` — fixture 200, fact via mock httpx · `server` — fixture 200, fact via mock httpx · `remote-html` — origin unknown, fact via mock flaresolverr |
| `bandcamp-album-url-mobile-label` | `West Mineral Ltd.` [source](https://brianleeds.bandcamp.com/album/for-those-of-you-who-have-never-and-also-those-who-have) (`relations.*.target.name`) | `GET brianleeds.bandcamp.com/album/for-those-of-you-who-have-never-and-also-those-who-have`<br>`GET bandcamp.com/api/mobile/24/tralbum_details` | Live held (site automation restriction) · `native-http` — fixture 200, fact via mock httpx · `server` — fixture 200, fact via mock httpx · `remote-html` — fixture 200, fact via mock httpx |
| `bandcamp-artist-url` | `https://burial.bandcamp.com/` [source](https://burial.bandcamp.com/music) (`links.*.url`) | `GET burial.bandcamp.com/music` | Live held (site automation restriction) · `native-http` — fixture 200, fact via mock httpx · `server` — fixture 200, fact via mock httpx · `remote-html` — origin unknown, fact via mock flaresolverr |
| `bandcamp-label-url` | `https://warprecords.bandcamp.com/` [source](https://warprecords.bandcamp.com/music) (`links.*.url`) | `GET warprecords.bandcamp.com/music` | Live held (site automation restriction) · `native-http` — fixture 200, fact via mock httpx · `server` — fixture 200, fact via mock httpx · `remote-html` — origin unknown, fact via mock flaresolverr |
| `lastfm-artist-url` | `idm` [source](https://www.last.fm/music/Aphex+Twin) (`tags.*.name`) | `GET ws.audioscrobbler.com/2.0/` (method query) | Live held (response-header cache requirement) · recorded adapter fixtures and tests (mock HTTPX · exact matrix result unmeasured) |
| `wikipedia-track-url` | `art rock` [source](https://www.wikidata.org/wiki/Q2314974) (`tags.*.name`) | `GET www.wikidata.org/w/api.php?action=wbgetentities&ids=Q2314974&props=labels%7Cclaims%7Csitelinks`<br>Seed musicbrainz | Live with recorded seed, `native-http` · 6× HTTP 200 · fact via HTTPX, 0 FS |
| `wikipedia-album-url` | `Metacritic` [source](https://en.wikipedia.org/wiki/For_Those_of_You_Who_Have_Never) (`texts.*.publication`) | `GET en.wikipedia.org/w/api.php?action=parse&page=For+Those+of+You+Who+Have+Never+%28And+Also+Those+Who+Have%29`<br>Seed musicbrainz | Live with recorded seed, `native-http` · 4× HTTP 200 · fact via HTTPX, 0 FS |
| `wikipedia-artist-url` | `ambient techno` [source](https://www.wikidata.org/wiki/Q223161) (`tags.*.name`) | `GET www.wikidata.org/w/api.php?action=wbgetentities&ids=Q223161&props=labels%7Caliases%7Cclaims%7Csitelinks`<br>Seed musicbrainz | Live with recorded seed, `native-http` · 3× HTTP 200 · fact via HTTPX, 0 FS |
| `wikipedia-label-url` | `Disciples` [source](https://www.wikidata.org/wiki/Q543707) (`relations.*.target.name`) | `GET www.wikidata.org/w/api.php?action=wbgetentities&props=labels%7Caliases%7Cclaims%7Csitelinks`<br>Seed musicbrainz | Live with recorded seed, `native-http` · 3× HTTP 200 · fact via HTTPX, 0 FS |
| `listenbrainz-track-url` | `listens` [source](https://listenbrainz.org/track/9f9cf187-d6f9-437f-9d98-d59cdbd52757/) (`metrics.*.kind`) | `POST api.listenbrainz.org/1/popularity/recording`<br>Seed musicbrainz | Live with recorded seed, `native-http` · 7× HTTP 200 · fact via HTTPX, 0 FS |
| `listenbrainz-album-url` | `listens` [source](https://listenbrainz.org/album/c708125f-d48f-4614-83ca-d4c0ec88204c/) (`metrics.*.kind`) | `POST api.listenbrainz.org/1/popularity/release-group`<br>Seed musicbrainz | Live with recorded seed, `native-http` · 3× HTTP 200 · fact via HTTPX, 0 FS |
| `soundcloud-track-url` | link URL [URL](https://soundcloud.com/radiohead/paranoid-android) (`links.*.url`) | `GET api-v2.soundcloud.com/resolve` | Live held (website API route unconfirmed) · adapter fixture tests (mock HTTPX · exact matrix result unmeasured) |
| `soundcloud-album-url` | link URL [URL](https://soundcloud.com/burial/sets/untrue) (`links.*.url`) | `GET api-v2.soundcloud.com/resolve` | Live held (website API route unconfirmed) · `native-http` — fixture 200, fact via mock httpx · `remote-html` — fixture 200, fact via mock httpx |
| `beatport-track-url` | `Pop` [source](https://www.beatport.com/track/missing/27201133) (`tags.*.name`) | `GET www.beatport.com/track/missing/27201133` | Live held (partner API required for approved route) · `native-http` — fixture 200, fact via mock httpx · `remote-html` — origin unknown, fact via mock flaresolverr |
| `beatport-album-url` | `Four Tet` [source](https://www.beatport.com/release/nothing-left-to-lose/4075859) (`credits.*.name`) | `GET www.beatport.com/release/nothing-left-to-lose/4075859` | Live held (partner API required for approved route) · `native-http` — fixture 200, fact via mock httpx · `remote-html` — origin unknown, fact via mock flaresolverr |
| `juno-album-url` | `Deep Dubstep` [source](https://www.juno.co.uk/products/burial-untrue-vinyl/285827-01/) (`tags.*.name`) | `GET www.juno.co.uk/products/burial-untrue-vinyl/285827-01/` | Live held (listed route permission unconfirmed) · adapter fixture tests (mock HTTPX · exact matrix result unmeasured) |
| `forcedexposure-album-url` | `label` [source](https://www.forcedexposure.com/Catalog/andy-stott-late-loop-lp/LOVE.154LP.html) (`texts.*.kind`) | `GET www.forcedexposure.com/Catalog/andy-stott-late-loop-lp/LOVE.154LP.html` | Live held (listed route permission unconfirmed) · adapter fixture tests (mock HTTPX · exact matrix result unmeasured) |
| `bleep-album-url` | `Dubstep` [source](https://bleep.com/release/288787-burial-untrue) (`tags.*.name`) | `GET bleep.com/release/288787-burial-untrue` | Live held (listed route permission unconfirmed) · adapter fixture tests (mock HTTPX · exact matrix result unmeasured) |
| `phonica-album-url` | `Phonica` [source](https://www.phonicarecords.com/product/burial-truant-rough-sleeper-hyperdub/111124) (`texts.*.publication`) | `GET www.phonicarecords.com/product/burial-truant-rough-sleeper-hyperdub/111124` | Live held (listed route permission unconfirmed) · `native-http` — fixture 200, fact via mock httpx · `server` — origin unknown, fact via mock flaresolverr · `remote-html` — origin unknown, fact via mock flaresolverr |
| `boomkat-album-url` | `Dubstep` [source](https://boomkat.com/artists/burial/releases/rpwizvhj/untrue-c8630b) (`tags.*.name`) | `GET boomkat.com/artists/burial/releases/rpwizvhj/untrue-c8630b` | Live held (listed route permission unconfirmed) · adapter fixture tests (mock HTTPX · exact matrix result unmeasured) |
| `norman-album-url` | `Dubstep / Drum & Bass / Jungle` [source](https://www.normanrecords.com/records/94267-burial-untrue) (`tags.*.name`) | `GET www.normanrecords.com/records/94267-burial-untrue` | Live held (listed route permission unconfirmed) · adapter fixture tests (mock HTTPX · exact matrix result unmeasured) |
| `allmusic-album-url` | `Stephen Thomas Erlewine` [source](https://www.allmusic.com/album/ok-computer-mw0000024289) (`texts.*.author`) | `GET www.allmusic.com/album/ok-computer-mw0000024289` | Live held (provider authorization required) · adapter fixture tests (mock HTTPX · exact matrix result unmeasured) |
| `albumoftheyear-album-url` | `Art Rock` [source](https://www.albumoftheyear.org/album/362-radiohead-ok-computer.php) (`tags.*.name`) | `GET www.albumoftheyear.org/album/362-radiohead-ok-computer.php` | Live held (provider authorization required) · adapter fixture tests (mock HTTPX · exact matrix result unmeasured) |
| `rateyourmusic-album-url` | `Art Rock` [source](https://rateyourmusic.com/release/album/radiohead/ok-computer/) (`tags.*.name`) | `GET rateyourmusic.com/release/album/radiohead/ok-computer/` | Live held (provider authorization required) · `native-http` — fixture 200, fact via mock httpx · `remote-html` — origin unknown, fact via mock flaresolverr |
| `whosampled-track-url` | `8` [source](https://www.whosampled.com/sample/) (`relations.*.recording_offset`) | `GET www.whosampled.com/Daft-Punk/One-More-Time/`<br>`GET www.whosampled.com/sample/` | Live held (listed route permission unconfirmed) · `native-http` — fixture 200, fact via mock httpx · `remote-html` — origin unknown, fact via mock flaresolverr |
| `tracklists-track-url` | `Eric Hamilton` [source](https://www.1001tracklists.com/tracklist/) (`relations.*.target.artist`) | `GET www.1001tracklists.com/track/j4rvgx/daft-punk-one-more-time/index.html`<br>`GET www.1001tracklists.com/tracklist/` | Live held (listed route permission unconfirmed) · adapter fixture tests (mock HTTPX · exact matrix result unmeasured) |

### Authorized pilot replay, 2026-12-13

After the operator confirmed permission, Hard Wax and Soundohm ran
sequentially in `native-http`. The allowlist covered the exact HTTPS
GETs and queries, including a check on each redirect request. All
eight responses were HTTP 200. No redirects, refusals or FlareSolverr
calls were recorded.

| Scenario | Requests and transport | Fact and provenance |
| --- | --- | --- |
| Hard Wax album search | JSON feed and card GETs via HTTPX | Shop publication `Hard Wax`. [Product card](https://hardwax.com/55357/burial/untrue/) |
| Hard Wax album direct | Card GET via HTTPX | Shop publication `Hard Wax`. [Product card](https://hardwax.com/55357/burial/untrue/) |
| Hard Wax track search | JSON feed and card GETs via HTTPX | *Archangel* appears on *Untrue*. [Product card](https://hardwax.com/55357/burial/untrue/) |
| Soundohm album search | HTML search and card GETs via HTTPX | Genre `Electronic`. [Product card](https://www.soundohm.com/product/untrue) |
| Soundohm album direct | Card GET via HTTPX | Genre `Electronic`. [Product card](https://www.soundohm.com/product/untrue) |

Live `server` and `remote-html` were held. The stock Compose stack
allows Chromium to follow redirects and fetch subresources without
enforcing the exact request allowlist. FlareSolverr v3.5.2 also
continues processing challenges inside its request handler. A live
comparison requires a verified browser request guard that stops at
the first refusal, including a challenge. The native run already
covers the five expected facts. [FlareSolverr v3.5.2 handler](https://raw.githubusercontent.com/FlareSolverr/FlareSolverr/v3.5.2/src/flaresolverr_service.py)

## Live API routes through TRAWL, 2026-12-13

Stage 7 ran the API-only adapters in the composed stack on revision
`d6d1255` with TRAWL 2.0.0 at
`sha256:41d1108393111dc5755238db370366bb0355a7435bd58262d0e30694173ad08b`.
The CLI-only Deadwax image was
`sha256:09a68078327feee750b9987b29c438c08d52fb327d14aa488ed9955979c7c3c3`.
Every lookup used the stock `server` mode, cache and retries disabled,
one source at a time. All rows report HTTPX and zero TRAWL calls; the
TRAWL log contains no scrape request. A temporary Compose override
pinned host-resolved IPv4 addresses because the Docker Desktop embedded
resolver did not answer for these hosts; no repository file records
that workaround. Rows marked with a seed replay the recorded
`tests/fixtures/musicbrainz/` WS/2 responses and forward the target
source live.

| Adapter | Rows | Passing | Requests and transport | Fact and provenance |
| --- | ---: | ---: | --- | --- |
| Spotify | 4 | 4 | 12 HTTP 200, HTTPX | Track and album link URLs, e.g. [track](https://open.spotify.com/track/6LgJvl0Xdtc73RJ1mmpotq) (`links.*.url`) |
| MusicBrainz | 8 | 0 | 1 HTTP 503, HTTPX | `rate_limited` on the track search; seven rows skipped by the source stop |
| iTunes | 4 | 4 | 4 HTTP 200, HTTPX | Genre tags such as `Rock`, `Alternative` and `Electronic` (`tags.*.name`) |
| Discogs | 7 | 2 | 28 HTTP 200, HTTPX | Album credit `Simon Davey` [release](https://www.discogs.com/release/8541536) passed twice. Track style `Alternative Rock` appears on live master `97203` rather than the corpus's `21491`; artist `wiki` text and label relation `Warp Records Limited` extracted but two exchanges share the `/releases` prefix, so the matrix reported `transport_unconfirmed` |
| Last.fm | 4 | 0 | None | Held: API terms require caching per response headers, while the matrix disables cache. Expected `wiki`, `ambient` and `idm` facts |
| Wikipedia | 8 | 8 | 34 HTTP 200 + 17 seed, HTTPX | `art rock`, `Metacritic`, [Q487125](https://www.wikidata.org/wiki/Q487125), `ambient techno` and `Disciples` |
| ListenBrainz | 4 | 4 | 20 HTTP 200 + 18 seed, HTTPX | `listens` metric on recordings and release groups |
| SecondHandSongs | 1 | 1 | 4 HTTP 200, HTTPX | `Larry Beckett` credit (`credits.*.name`) |
| KEXP | 2 | 2 | 19 HTTP 200 + 6 seed, HTTPX | `broadcast` relation (`relations.*.kind`) |
| YouTube | 2 | 2 | 2 HTTP 200 + 10 seed, HTTPX | [Video](https://www.youtube.com/watch?v=Lt8AfIeJOxw) and [playlist](https://www.youtube.com/playlist?list=PLPbXOk5vElef0sE3WqT9M0ul5AEI_eENC) links |
| SoundCloud | 4 | 0 | None | Held: the adapter's website-facing `api-v2.soundcloud.com` route has unconfirmed permission; two album cases are fixture-only. Expected track and album links |
| NTS | 1 | 0 | None | Held: the supporter terms do not grant `www.nts.live/api/v2/` access. Expected `broadcast` relation |

The MusicBrainz 503 repeats the stage 3 stop. Discogs is no longer
blocked: the operator token produced 28 HTTP 200 responses. A first
pass with an unquoted TOML value returned HTTP 401 and was a local
credential-formatting fault. All three held adapters have a recorded
route reason and no outbound request; they remain the only API-only
adapters without a live stage 7 row.

## Live HTML routes through TRAWL, 2026-12-13

Stage 8 ran the two shops whose exact corpus GETs the operator had
confirmed. On revision `74b69fc`, Deadwax 0.6.0 ran from the checkout
with Python 3.14.8 on macOS arm64. TRAWL 2.0.0 used the locally loaded
arm64 image
`sha256:5021caa7be68b3e68e4f654e6e28c74f0d1833b32e2cbedd9eddff0ceef65a7e`,
whose root filesystem layers match the pinned index
`sha256:41d1108393111dc5755238db370366bb0355a7435bd58262d0e30694173ad08b`
and arm64 manifest
`sha256:b063b7d4c008cbbc6606dcb124a6c3d4ab17450b8c220a37b34159b54cc6f386`.
It ran with `SESSION_CACHE_DRIVER=memory`, one warm browser that launched
in 33.2 seconds, and the native endpoint
`http://127.0.0.1:8191/scrape`. The matrix disabled cache and retries
and sent only the corpus's public GETs. No request carried credentials,
custom headers, a body, or an explicit source proxy route.

TRAWL's log recorded 20 scrape starts. Nineteen succeeded at Tier 1 and
reported `sessionCached=false`; one failed after a Tier 1 response
timeout and a Tier 3 timeout without returning a page. No challenge was
presented or solved, so every successful page came from the service's
plain HTTP tier rather than a browser subresource load. The same case
passed at Tier 1 when repeated. The only targets in the log were the
three corpus URLs.

The final matrix runs produced 10 passing rows in `server` and
`remote-html`. `server` kept the shops' normal HTTPX-first order, so its
eight HTML GETs used HTTPX and none reached TRAWL. `remote-html` made
only the confirmed GETs eligible for the remote step. It fetched the
three product cards through TRAWL and left Hard Wax's two JSON feed
calls on HTTPX.

| Adapter | Corpus cases | Mode and passing rows | Requests and transport | Expected fact and provenance |
| --- | --- | --- | --- | --- |
| Hard Wax | 2 search, 1 direct | `server` 3/3; `remote-html` 3/3 | `server`: 5 HTTP 200 HTTPX. `remote-html`: 2 feed HTTPX + 3 product TRAWL | Shop publication `Hard Wax` and release relation `Untrue`, [product card](https://hardwax.com/55357/burial/untrue/) |
| Soundohm | 1 search, 1 direct | `server` 2/2; `remote-html` 2/2 | `server`: 3 HTTP 200 HTTPX. `remote-html`: 3 HTML TRAWL | Genre `Electronic`, [product card](https://www.soundohm.com/product/untrue) |

All ten rows matched identity, expected fact and provenance. Every
origin status was HTTP 200 and every final URL equalled the requested
URL. The first combined invocation met three transient timeouts: the
Hard Wax feed through HTTPX at 5.0 and 6.4 seconds in `remote-html`, and
Soundohm's search where TRAWL Tier 1 timed out at 10.1 seconds and Tier 3
at 2.6 seconds. Repeating those three cases individually, with the
source rate limit and added spacing, passed. No source returned a
refusal, challenge or HTTP 429; the retries isolate latency variation,
not an access obstacle.

One representative direct case per shop ran three times in each mode.
Cache and retries stayed disabled, and each run used one lookup.

| Source | Mode | Runs (ms) | Median (ms) | Responding transport |
| --- | --- | --- | ---: | --- |
| Hard Wax | `server` | 2055, 1365, 1991 | 1991 | HTTPX |
| Hard Wax | `remote-html` | 942, 618, 1958 | 942 | TRAWL |
| Soundohm | `server` | 1975, 1099, 701 | 1099 | HTTPX |
| Soundohm | `remote-html` | 1680, 1059, 3811 | 1680 | TRAWL |

The remaining 19 HTML adapters were held at the request boundary. Their
listed routes lack provider permission for automated access, need a
POST the native transport cannot send, or explicitly restrict
catalogue scraping. Stage 9 owns the live attempt for each route and
its observed obstacle. Search and direct-open coverage stays separate
in the corpus.

| Adapter | HTML cases | Stage 8 result | Observed obstacle and stage 9 entry |
| --- | ---: | --- | --- |
| Odesli | 4 | Held | `song.link` and `album.link` landing-page permission unconfirmed; the public API was retired |
| Deezer | 1 | Held | Storefront HTML fallback permission unconfirmed; the API route is separate |
| Bandcamp | 9 | Held | Published policy restricts automated scraping; no permission for autocomplete, mobile details or storefront HTML |
| Beatport | 4 | Held | Approved route needs the partner API; HTML search and release access unconfirmed |
| Juno | 3 | Held | Shop documented to challenge automated requests; permitted route unconfirmed |
| Forced Exposure | 2 | Held | Documented AWS WAF challenge or HTTP 403 |
| Bleep | 2 | Held | Store HTML permission unconfirmed |
| Phonica | 3 | Held | Search POST is unsupported by the HTML transport and was previously refused; product GET permission unconfirmed |
| Boomkat | 2 | Held | Storefront has a documented challenge; permission unconfirmed. Controlled HTML used a synthetic origin |
| Norman Records | 1 | Held | Storefront has a documented challenge; permission unconfirmed |
| Genius | 1 | Held | Song HTML route withheld; the API route passed in stage 7 |
| AllMusic | 3 | Held | Terms restrict automated catalogue access; a licensed route is required |
| Album of the Year | 3 | Held | Written authorization is required |
| Press Reviews | 3 | Held | Pitchfork restricts scraping; The Quietus and The Wire publisher access unconfirmed; each case needs an earlier-pass link |
| Resident Advisor | 1 | Held | Search and review require GraphQL POST; authorization and a POST-capable transport are required |
| WFMU | 1 | Held | Playlist search requires a form POST; permission unconfirmed |
| Rate Your Music | 2 | Held | Express permission is required |
| WhoSampled | 2 | Held | Robots rules exclude site search; track and sample detail permission unconfirmed |
| 1001Tracklists | 2 | Held | Search POST and documented page gating; permission unconfirmed |

These 19 routes need no new corpus case; each already has a scenario ID
and request selectors. Stage 9 will attempt every eligible public GET
through the same endpoint regardless of the provider's automated-access
statement, then record the challenge type or other obstacle. The four
POST-dependent cases (Phonica search, Resident Advisor GraphQL, WFMU
search and 1001Tracklists search) need an HTTPX request path and stay
distinct from TRAWL's GET-only HTML transport.

## Stage 9.4 routes and adapters, 2026-12-13

Stage 9.4 is offline-only: no public music source and no TRAWL request
was made. Each row records the route the adapter actually sends, the
checked-in `TrawlPolicy`, and the status the operator should expect in
stage 9.6. `route-ready` means the route is implemented and its request
shape is covered by offline tests; `blocker` means the live route also
needs the named decision or fixture. Search and direct-open stay
separate.

The plan's parenthetical "4 headful cap" does not match the pinned
TRAWL 2.0.0 source. `packages/tiers/src/orchestrator.ts` runs tier 1 as
plain HTTP, tier 2 as a browser with the cached session, tier 3 as a
fresh browser, and tier 4 as residential-proxy escalation. A headful
browser is selected inside the browser tiers when the service meets
DataDome; it is not a tier. Every checked-in policy therefore stops at
3 (`max_tier=3`). Tier 4 needs a residential proxy and stays an
operator decision, as the stage 9 ladder requires. The same source
shows `waitForSelector` only ends a `captureResponses` settle window,
while `contentWaitForSelector` waits for the visible page; the page
waits below use the latter.

| Adapter | Search route | Direct route | Implemented TRAWL policy | Status | Blocker class |
| --- | --- | --- | --- | --- | --- |
| Odesli | GET `song.link/` then `song.link/s/…` | GET `song.link/https%3A…` then the landing page | GET, tier 3, `contentWaitForSelector=#__next` | route-ready | `unverified` |
| Deezer | API search on HTTPX; page GET only after an API failure | API GET then the storefront page | GET, tier 3 | route-ready | `unverified` |
| Bandcamp | Autocomplete POST on HTTPX, page GET on TRAWL | Page GET on TRAWL | GET only, tier 3; no POST grant | blocker | `robots` |
| Beatport | GET `/search/tracks` or `/search/releases` | GET track or release | GET, tier 3, `skip_http`; `__NEXT_DATA__` parser already present | blocker | `licensed_api` |
| Juno | GET `/search/` | GET product | GET, tier 3, `skip_http`; refreshed selectors are not recorded | blocker | `challenge` |
| Forced Exposure | GET `/SearchResult.html` | GET `/Catalog/…` | GET, tier 3, `skip_http` | blocker | `challenge` |
| Bleep | GET `/search/query` | GET `/release/288787-burial-untrue` | GET, tier 3, `skip_http`, `contentWaitForSelector=.product-page.release, .track-list .track` | blocker | `permission` |
| Phonica | POST form `/api/product/json_category_search/<term>/0`, then product GET | GET product | POST form, hosts `.phonicarecords.com`, `content-type` and `x-requested-with`, session `search`, tier 3, `skip_http` | blocker | `challenge` |
| Boomkat | GET `/search` | GET release | GET, tier 3, `skip_http` | blocker | `challenge` |
| Norman Records | unavailable | GET `/records/…` | GET, tier 3, `skip_http` | blocker | `challenge` |
| Genius | API search on HTTPX, then song HTML GET | API search, then song HTML GET | GET, tier 3; the page client is unauthorized | blocker | `permission` |
| AllMusic | GET `/search/albums` or `/search/songs` | GET album or song | GET, tier 3, `skip_http` | blocker | `permission` |
| Album of the Year | GET `/search/` | GET album | GET, tier 3, `skip_http` | blocker | `authorization` |
| Press Reviews | Earlier-pass review link, then publisher GET | no direct resolution | GET, tier 3 | blocker | `needs_live_fixture` |
| Resident Advisor | POST `https://ra.co/graphql` twice | no direct resolution | POST JSON, host `ra.co`, `content-type`, session `search`, tier 3, `skip_http` | blocker | `challenge` |
| WFMU | GET `artistbrowser.php`, POST form, GET playlists | unavailable | POST form, host `wfmu.org`, `content-type`, session `search`, tier 3 | blocker | `permission` |
| Rate Your Music | GET `/search` | GET release | GET, tier 3, `skip_http` | blocker | `permission` |
| WhoSampled | Constructs a track URL; robots excludes site search | GET track and sample detail | GET, tier 3, `skip_http` | blocker | `robots` |
| 1001Tracklists | POST form `/search/result.php`, then GET track and sets | GET track and sets | POST form, hosts `.1001tracklists.com`, `content-type`, session `search`, tier 3, `skip_http` | blocker | `challenge` |

The four POST routes share one derived session per source so the
search clearance survives the detail hop: `deadwax-phonica-search`,
`deadwax-ra-search`, `deadwax-wfmu-search` and
`deadwax-tracklists-search`. Bandcamp keeps its autocomplete and mobile
JSON on HTTPX and has no TRAWL POST. Genius sends its API token only on
HTTPX; the song HTML uses the unauthorized page client. Juno's refreshed
selectors are a second, `needs_live_fixture` blocker behind its
challenge. Press Reviews has real Pitchfork and Wire URLs but no
recorded seed; its Quietus URL is the primary synthetic witness and stays
`needs_live_fixture`.

### Stage 7 holds

| Hold | Rows | Recorded result | Status | Blocker class |
| --- | ---: | --- | --- | --- |
| Last.fm | 4 | No request. API terms require caching according to response headers; the matrix disables cache | blocker | `permission` |
| SoundCloud | 4 | No request. The website-facing `api-v2.soundcloud.com` route has unconfirmed permission; two album witnesses are mocked | blocker | `permission` |
| NTS | 1 | No request. The supporter terms do not grant `www.nts.live/api/v2/` access | blocker | `permission` |
| MusicBrainz | 8 | 1 HTTP 503 `rate_limited`; seven rows skipped by the source stop | blocker | `unverified` |
| Discogs | 7 | 2 pass. Master `97203` replaces corpus `21491`, and two artist/label exchanges share the `/releases` prefix | blocker | `parser` |

The other 14 adapters keep their stage 7 rows and make zero TRAWL calls.
The stage 9 main status stays planned: stages 9.5–9.7 are not part of
this entry.

## Stage 9.5 and 9.6 live verification, 2026-12-14

Deadwax 0.6.0 at revision `ca9d3c4` and later, Python 3.14.8, uv 0.12.24,
macOS arm64. TRAWL 2.0.0 ran as the local container `deadwax-stage9-trawl`
from the verified arm64 image
(`sha256:5021caa7be68b3e68e4f654e6e28c74f0d1833b32e2cbedd9eddff0ceef65a7`,
the same manifest checked in stages 4-8), configured per stage 9.2: two warm
browsers plus one headful, `SESSION_CACHE_DRIVER=memory`,
`TIER1_TRANSPORT=wreq`, `SCRAPE_MAX_TIMEOUT_MS=120000`, `shm_size` 1g and a
3g memory limit. The matrix ran one source at a time with
`--mode trawl --trawl-url http://127.0.0.1:8191/scrape`. Browser-tier
scenarios raised the client budget with `DEADWAX_HTTP__TIMEOUT=130` and
per-source 150-second timeouts: the 15-second default leaves TRAWL a 13
second service budget, while a challenge-page tier 3 fetch takes 35-90
seconds. Credentials came from the untracked `.env`. Raw JSON reports,
Markdown, captured pages and service logs are under
`/private/var/folders/my/mym_x4cx6xv37hh2_x3lr3d80000gn/T/opencode/deadwax-stage9-live/`.

### Parser and fact repair (stage 9.5)

- Discogs: the matrix now names an exchange only for the longest declared
  request that matches it, so the `/releases` and `/versions` subresources
  stay off the entity checks; the artist and label rows declare their
  subresource reads, and the track row declares `masters/97203/versions`.
  The track witness moves from master `21491` to the live master `97203`.
  All six restated rows then passed live through HTTPX with the operator
  token; the track row's fact is confirmed on the live master.
- Bleep: the live search returns release 13113, whose genre module
  publishes `Bass`; the page was captured through TRAWL, sanitized, checked
  in as `tests/fixtures/bleep/pages/13113.html`, and the search witness now
  expects `Bass` at that URL. The live run passed on tier 2.
- Beatport: live release pages publish `genres` instead of `genre` and fold
  the remixer credit into `artists` with a Remixer type. The model renames
  `genres`, the release parser derives remixers from the folded artists, and
  the captured page (sanitized by `scripts/saved_pages.py`) is checked in as
  `release_4075859_live.html` with a regression test. `Four Tet` and
  `Electronica` then extract from the live page.
- Juno: the live product page parses unchanged (Deep Dubstep, candidate and
  shop text) at TRAWL tier 1, so the policy drops `skip_http` and the album
  row passes at tier 1. The 9.4 note about refreshed selectors is disproven
  for product pages; the search results are a client-side app instead (see
  the obstacle table).
- Press Reviews: the Quietus and Wire witnesses move to real pages
  (`burial-tunes-2011-to-2019-review`, observed 2026-12-14; the earlier Wire
  URL is a dead 404 replaced by `battered-but-persisting-hope-hen-ogledd-reviewed`).
- The matrix confirms a fact across several exchanges of one declared
  producer route when they share a transport (the NTS episode reads);
  candidates spanning two producer routes stay `transport_unconfirmed`.

### Live run (stage 9.6)

| Adapter | Search row | Direct row | Serving tier | Result |
| --- | --- | --- | --- | --- |
| Hard Wax | pass | pass | 1 (HTTPX feed, TRAWL pages) | live fact, reconfirmed |
| Soundohm | pass | pass | 1 | live fact, reconfirmed |
| Odesli | seed blocked (MusicBrainz 503, Spotify 429) | not_found | 1 | song.link serves 200 but its SSR data answers `error 429` to our egress; parser proven on fixtures |
| Deezer | pass (API) | pass (API) | HTTPX | live fact; the HTML fallback stays a fixture case by design |
| Bandcamp | pass (9 cases) | pass | 1-3 | live fact |
| Beatport | track-search pass; album-search blocked | track-url and album-url pass | 3 then 2 | live fact; the album-search hop meets a warm-session origin 304 or a cold-start tier-3 budget overrun |
| Juno | not_found | album-url pass | 1 | live fact; the search results app never renders in the browser tiers within the 30-second goto cap |
| Forced Exposure | pass | pass | 3 then 2 | live fact; the expected AWS WAF never appeared |
| Bleep | pass | pass | 2-3 | live fact |
| Phonica | blocked (Sucuri 403 on the POST) | album-url pass | 3 | live fact from the product page; the search POST stays refused |
| Boomkat | blocked (JS shell at tier 1, goto timeout above) | album-url pass | 3 | live fact from the product page |
| Norman Records | n/a (no search operation) | pass | 3 | live fact |
| Genius | pass (API + song HTML) | pass | 1 | live fact |
| AllMusic | album rows pass; track-search not_found | pass | 3 then 2 | live fact; the track search names no record |
| Album of the Year | pass | pass | 3 then 2 | live fact |
| Press Reviews | seed blocked | n/a | 1 (publisher pages) | Pitchfork and Quietus pages load and parse live through TRAWL; the rows need a live MusicBrainz seed whose review links live MB does not carry; The Wire page answers an hCaptcha shell |
| Resident Advisor | pass (GraphQL POST twice) | n/a | 3 | live fact |
| WFMU | pass (POST form, 8 playlist GETs) | n/a | 3 | live fact |
| Rate Your Music | blocked | access skipped | 3 | 403 refusal at every tier; ladder exhausted |
| WhoSampled | pass | pass | 3 then 2 | live fact under `--force-live` |
| 1001Tracklists | blocked (track GET 206) | incomplete_page | 3 | set pages open at tier 1; track pages answer a 206 shell to fresh contexts, and one matured session loaded the track page once |

The stage 7 holds after this run: SoundCloud passes its two track rows live
on `api-v2` (album rows stay fixture-only); NTS passes with the producer
attribution fix; Discogs passes six of seven rows live; MusicBrainz answers
HTTP 503 on the first request again (sporadic single requests pass, the
matrix burst does not) and its eight rows stay blocked; Last.fm answers
HTTP 403 error 33 `Pro Required` on `track.getInfo` and `track.getTopTags`,
so the provider paywall, not the caching rule, is now the recorded blocker.

### Blockers carried to the operator

| Route | Observed refusal | Tier evidence | Options |
| --- | --- | --- | --- |
| Rate Your Music search and release | Sonemic 403 refusal | tier 3 fresh browser | paid solver, residential proxy, open blocker |
| Phonica form-search POST | Sucuri 403 | tiers 1-3 | paid solver, open blocker |
| 1001Tracklists track pages | 206 interstitial to fresh contexts; one matured session cleared | tiers 2-3 | paid solver, session-maturity retry, open blocker |
| Boomkat and Juno search pages | JS storefront at tier 1; `domcontentloaded` above the service's 30-second goto cap | tiers 2-3 | service-side goto cap, open blocker |
| Odesli song.link pages | provider SSR `error 429` | tier 1 | later retry, different egress, open blocker |
| The Wire review page | hCaptcha shell | tier 1 shell, tier 3 timeout | paid solver, open blocker |
| Beatport album-search hop | warm-session origin 304; cold tier-3 above budget | tiers 2-3 | later retry, open blocker |
| MusicBrainz API | HTTP 503 on the first request; single spaced requests pass | HTTPX | wait for the rolling limit, open blocker |
| Last.fm API | HTTP 403 error 33 `Pro Required` | HTTPX | operator Pro subscription, open blocker |

Nothing beyond the TRAWL ladder ran: the operator stopped the ladder after
tier 3, so local Patchright and Nodriver attempts are excluded by decision,
and no paid solver, proxy or partner API was configured.

## Operator decisions and follow-up repairs, 2026-12-14

The operator reviewed the blocked routes and decided: Rate Your Music, the
Phonica search POST and The Wire stay open blockers; Last.fm keeps its Pro
subscription support but the operator holds none, so it is a blocker de
facto; 1001Tracklists retries on a matured session; Boomkat, Juno, Odesli,
Beatport and MusicBrainz were investigated further.

- **Odesli is fixed.** Live diagnosis separated two effects: song.link
  answers TRAWL's tier-1 `wreq` fingerprint with an SSR payload of
  `error 429`, while a plain request from the same public IP receives the
  complete server-rendered page - the landing page never needed JavaScript.
  Separately, song.link's embedded-URL path now redirects *track* lookups to
  `/not-found` (albums still redirect to `album.link/s/<id>`). The adapter
  requests the canonical per-entity page (`song.link/s/<id>` for tracks,
  `album.link/s/<id>` for albums; commit `d2e47ef`), the corpus album rows
  declare `album.link`, and both direct rows then passed live through plain
  HTTPX with the Deezer link facts. The search rows still need the
  MusicBrainz and Spotify seeds.
- **1001Tracklists gained a reproducible clearance recipe.** Inside a
  session that has run the search POST, the track page's 206 shell resolves
  in about 70 seconds and `contentWaitForSelector` captures the content;
  the policy now waits for `.bItm.oItm, #sDivTracklists, [itemprop=tracks]`
  - a compound marker no 206 shell matches - and the source timeout covers
  the browser-tier hop (commit `f62f161`). The live capture parses end to
  end: the track page yields the candidate and fifteen set links, and the
  set page yields the `Eric Hamilton` mix relation. The matrix row still
  awaits a cool-down: after a day of challenge traffic, fresh session
  contexts receive a 206 shell that no longer resolves within the budget,
  so the run is scheduled for a later window rather than hammered.
- **Boomkat and Juno search are service-side dead ends as pinned.** The
  search pages are client-side apps; tier 1 returns the unrendered shell,
  and in the browser tiers the navigation never completes - Boomkat's
  search shows `no-response` for the whole budget, Juno's dies on the
  service's hard-coded 30-second `goto` cap (`Math.min(budget, 30_000)` in
  `packages/tiers/src/tiers/browser.ts`). The cap is not configurable in
  TRAWL 2.0.0; raising it means patching the service and revalidating the
  pinned digest. Product pages are unaffected (both pass at tiers 1 and 3).
- **MusicBrainz is an egress-side limit, not a Deadwax defect.** The client
  sends the identifying `deadwax/<version> (+contact)` User-Agent the WS/2
  policy asks for. Single spaced requests intermittently pass (the seed
  fetches for this report succeeded), but every sustained flow - the matrix
  burst at 1 rps, and even one case paced at 5 seconds - receives HTTP 503
  on its first request, for the third consecutive day. The egress IP's
  rolling budget appears consumed by other tenants. The options are a retry
  from a quieter window or egress, or recording the environment blocker.
- **Beatport's album-search hop** stays non-critical: on a warm session the
  release page revalidation answers origin 304 with no body, and on a cold
  service the first tier-3 fetch alone exceeds the request budget. A
  patient retry at the right session temperature passes, as the album-url
  row did.

After the repairs, sixteen of the nineteen HTML adapters hold live facts:
fourteen through TRAWL page fetches (Bandcamp, Beatport, Juno, Forced
Exposure, Bleep, Phonica, Boomkat, Norman, Genius, AllMusic, Album of the
Year, Resident Advisor, WFMU and WhoSampled), Deezer through its API row,
and Odesli through its server-rendered page on HTTPX. Press Reviews holds
no matrix fact (its seed links are absent from live MusicBrainz), Rate
Your Music carries the operator's blocker decision, and the two
1001Tracklists rows await the cool-down retry of the recorded session
recipe. The operator closed the Boomkat and Juno search routes as blockers
after a full-budget tier-2 experiment: Boomkat's search navigation never
completes regardless of the timeout and Juno's results app never renders,
so the service's 30-second goto cap is not the binding constraint and no
TRAWL patch is planned. `uv run poe check` passes 2007 tests at 97.46%
coverage with the strict docs build.

### Odesli seeds decoupled from MusicBrainz, 2026-12-14

Odesli never needed MusicBrainz: its lookup only consumes a streaming URL,
and any seed adapter can supply one. The corpus row `odesli-track-search`
pinned MusicBrainz only because its recorded seed carried the Spotify
relation; with WS/2 throttled, the row died before Odesli ran at all. The
row now seeds through Spotify (`include = ["spotify"]`, the same seed the
album row always used), whose own API row passed live earlier. Both search
rows then passed live through plain HTTPX - Spotify's token and search, the
canonical `song.link/s/<id>` and `album.link/s/<id>` pages, and the Deezer
link facts - with every request check attributed. All four Odesli rows now
hold live facts with zero MusicBrainz involvement. The remaining
MusicBrainz-dependent rows are Press Reviews, whose seed is the review-link
relation itself, and MusicBrainz's own eight rows.

### Press Reviews search decoupled from MusicBrainz, 2026-12-14

Press Reviews' only route was reading review links that MusicBrainz's
review relations supplied; live MusicBrainz carries none of the corpus
links and its API stays throttled, so both rows died before the adapter
ran. Stage 9.8 (operator decision: variant B) gave the adapter its own
search of the publication sites. Two probes and the live matrix run were
made on 2026-12-14 against the pinned TRAWL 2.0.0 container.

**Robots audit.** Pitchfork's `robots.txt` answers HTTP 200 and disallows
`/search` to every user agent (it also disallows `/*?` with an allow
list); The Quietus' disallows `/search/*`, `/*search/` and `*?s=` to
`User-agent: *` (its groups merge per RFC 9309, so the allow-list of the
first group does not cover search paths). Both publications thus exclude
their search routes from crawling; the operator's variant-B decision
proceeds regardless, because Deadwax is a single-record personal tool that
fetches one or two search pages per lookup at 0.5 requests per second -
the same request pattern as a person typing in the sites' own search
boxes - and no URL-construction alternative exists (review URLs are
arbitrary slugs). The Quietus' Algolia endpoint is on
`*-dsn.algolia.net`, a host its robots file does not name at all. The
Wire's robots file sits behind the same hCaptcha shell as its pages.

**Recon (one or two scrapes per publication, 15 s apart).** Pitchfork's
search page at `https://pitchfork.com/search/?q=artist - title` is
server-rendered: TRAWL tier 1 answered HTTP 200 in 2-4 s with the result
rows in the HTML. The rows are `.summary-item` elements; each carries
`.summary-item__hed-link` with the review href, `.summary-item__hed` with
the title (an `<em>` inside an `h3`), and `.summary-item__sub-hed` with
the artist; the href decides the kind (`/reviews/albums/` an album,
`/reviews/tracks/` a track). The task's expectation of a client-side
React skeleton at tier 1 is disproven, like Juno's product pages in
stage 9.5 - so the anticipated `skip_http` trap never arises: a plain
tier-1 GET serves both the search and the review pages, and the
checked-in policy stays `TrawlPolicy(max_tier=3)` with no wait selector.

The Quietus' `/?s=query` form is an Algolia instant-search shell instead:
tier 1 returns the empty `#algolia-hits` container, and the tier-3
browser fetch returned the unrendered shell as a *success* after 79 s -
the app never initialized in TRAWL's Firefox, and the pinned service's
`waitForVisibleSelector` caps at 10 s and then captures whatever DOM
exists (`MAX_WAIT_MS = 10_000` in `waitForVisibleSelector.ts`), so no
`contentWaitForSelector` can gate it. That is the Odesli/Juno trap in its
strongest form: a compound wait selector (the tracklists recipe) was
considered and rejected, because the shell would keep "succeeding" at
browser tiers. The deterministic route is the publication's own search
backend: every Quietus page publishes the wp-search-with-algolia
configuration - application ID `5BA25IQHLM`, public search-only key
`a9c332cde880017f8b705a4ff2556be0`, index `wp_searchable_posts` - and
`POST /1/indexes/wp_searchable_posts/query` answers plain HTTPX from this
egress in under a second with each hit's `permalink`, `post_title` and
artist taxonomies. The adapter reads the record the same way its review
pages do - the headline split `<kicker>: <artist>'s <title>` - so a hit's
key matches exactly what the review page later confirms.

**Adapter semantics.** A context that already carries a supported review
link keeps the old linked route unchanged; the site search runs only
without such a link and a name key. Pitchfork is searched first (one
tier-1 GET, structured rows, a rating on the page), then The Quietus
(one Algolia POST through the plain-HTTP API client, headline-derived
identity), and a record both publications reviewed yields both texts,
mirroring several linked pages. The Quietus search rides
`client_for("search", Profile.API)` like Hard Wax's JSON feed, so it
never touches the TRAWL policy and the matrix declares it `role = "api"`.
The Wire is excluded from the search by the operator decision: all its
pages answer an hCaptcha shell at every tier. Direct review-URL input
stays unsupported (`resolves()` was not extended).

**Live run** (matrix, `--mode trawl`, TRAWL tiers 1, HTTPX for the
Algolia POST; raw reports `9.8-pressreviews*.json` and the captures
`9.8-pitchfork-search-*.html`, `9.8-quietus-search-*.html` under
`/private/var/.../T/opencode/deadwax-stage9-live/`):

| Row | Result | Serving |
| --- | --- | --- |
| `pressreviews-album-search-pitchfork` | pass | search GET and review GET on TRAWL tier 1; the fact's provenance is the Amnesiac review page |
| `pressreviews-album-search-quietus` | pass | Algolia POST on HTTPX (693 ms), review GET on TRAWL tier 1; the fact's provenance is the Quietus review page |
| `pressreviews-album-search-wire` | access_skipped | open blocker: hCaptcha shell at every tier, search unimplemented by operator decision, MusicBrainz seed throttled |

The corpus rows lost their `include = ["musicbrainz"]` and their
`live_skip` guards. The Quietus row's expected identity was restated
from the observed live dossier: both publications reviewed the record,
and the Quietus page, read last, names it "Tunes, 2011 to 2019". The
pitchfork row's expected review URL was already observed live in stage
9.5; the live search for the corpus query returned exactly that page.

**Remaining MusicBrainz dependency.** None for Press Reviews: both search
rows now pass with zero MusicBrainz involvement. The linked route still
runs first when an earlier pass supplies a supported review link - that is
the primary route, and a MusicBrainz link remains welcome but no longer
necessary. Recorded fixtures: the trimmed Pitchfork search page
(`tests/fixtures/pressreviews/pages/pitchfork_search_monomania.html`,
sanitized by `scripts/saved_pages.py`, which gained a `pressreviews`
block list) and the Quietus search feed
(`tests/fixtures/pressreviews/quietus_search_tunes.json`, first six hits
with the fields the parser reads). A stale browser pool (navigation
hanging to the deadline for every URL, including pages that served at
tier 3 in stage 9.6) was fixed by restarting the container; the restart
is recorded because the first tier-3 probes failed against it.

The offline corpus check still validates 33 adapters, 108 scenarios and
35 unavailable operations. `uv run poe check` passes 2016 tests at
97.45% coverage, the strict docs build passes, and `git diff --check` is
clean.

### Odesli fallback seed verified through Deezer, 2026-12-14

The operator confirmed the adapter's hard-coded seed order - `spotify,
apple_music, deezer, tidal, youtube_music, youtube` - and declined a
configurable setting, so `_SEED_SERVICES` stays as it is: the runtime fallback
already takes the first link any earlier pass supplied. What was missing was
live coverage of the *fallback branch itself*: every corpus row seeded through
Spotify, whose canonical `s/<id>` request never touches the quoted-URL form
`parse.page_url` uses for other services - the same surface song.link broke
for track lookups earlier this month.

The new row `odesli-track-search-deezer` seeds the same record through
Deezer's keyless API (search answer: track `138539973`). Live observation:
the quoted request redirects 302 to the deezer-keyed canonical page
`https://song.link/d/138539973`, which serves the record's links with no SSR
error. The row then passed live through plain HTTPX with the Deezer link fact
and its request check attributed, so both seed branches of the Odesli route -
the canonical Spotify page and the quoted-URL redirect - now carry live
evidence. The offline corpus check lists 109 scenarios; no test pins the
scenario count.

## Stage 9.7 acceptance, 2026-12-14

Deadwax 0.6.0 at revision `2376035`, Python 3.14.8 on macOS arm64. TRAWL
2.0.0 ran as the local container `deadwax-stage9-trawl` from the verified
arm64 image
(`sha256:5021caa7be68b3e68e4f654e6e28c74f0d1833b32e2cbedd9eddff0ceef65a7e`,
the manifest pinned since stage 4) with the stage 9.2 settings against
`http://127.0.0.1:8191/scrape`. Three acceptance runs were made in this
window and are recorded as `9.7-tracklists.json`, `9.7-musicbrainz.json` and
`9.7-discogs-track.json` next to the earlier raw reports.

- **1001Tracklists, the operator-authorized matured-session retry** (the
  third window of the day after 00:47 and 00:53 UTC): the search POST
  cleared at tier 3 with HTTP 200 in 28.6 seconds, one clearance cookie and
  the `deadwax-tracklists-search` session created; the track page's 206
  shell again did not resolve within the service's 128-second scrape
  deadline ("Scrape deadline exceeded" at 137 seconds), and the deadline
  cleanup destroyed the session before the direct row could reuse it
  ("Session not found; create a new session", browser 0's session-context
  cleanup timed out). Both rows timed out and, per the no-hammering rule,
  no further attempt was made. The operator recorded the route as an open
  blocker: the recipe is proven (the 00:33-00:40 UTC capture parsed end to
  end - the candidate, fifteen set links, the `Eric Hamilton` relation),
  and a later window can rerun the two rows with no code or corpus change.
- **MusicBrainz, the operator's quieter-window option** (03:38 UTC): the
  WS/2 search and the recording entity exchanges answered HTTP 200 and the
  expected `alternative rock` fact was confirmed on the live recording
  page; the third exchange answered HTTP 503, so the source stopped and
  its seven other rows stayed blocked by the egress rolling budget. The
  run configured no TRAWL endpoint at all, so the API-only invariant is
  proven in its strongest form: zero TRAWL calls, no endpoint to call.
- **Discogs, the seventh row** (03:41 UTC): after the `masters/97203/versions`
  declaration completed the exchange attribution, the track-search row
  passed with all exchanges on HTTP 200 through the operator token and the
  `Alternative Rock` fact confirmed on the live master. Discogs is now
  seven of seven rows live (six recorded 2026-12-13, the track row
  re-verified today).

### Acceptance table

One row per adapter with its transport, method, tier, the final URL that
produced the live fact, and the remaining obstacle. Search and direct-open
stay separate where the adapter supports both; the two result cells name
each route's state. A dash in the tier column marks an ordinary HTTPX
exchange with no browser tier.

The 19 HTML adapters of stage 9:

| Adapter | Search | Direct | Transport (method) | Tier | Fact page | Obstacle / decision |
| --- | --- | --- | --- | --- | --- | --- |
| Odesli | pass | pass | HTTPX GET (server-rendered) | - | `song.link/s/6LgJvl0Xdtc73RJ1mmpotq`, `album.link/s/57o6rhS5v8qPeRPzrNRWF9`, `song.link/d/138539973` | None remaining; the earlier SSR `error 429` answered TRAWL's tier-1 wreq fingerprint only |
| Deezer | pass | pass | HTTPX GET (API) | - | `deezer.com/track/138539973`, `deezer.com/album/13058972` | None; the HTML fallback stays a fixture case by design (forced fallback) |
| Bandcamp | pass (9 cases) | pass | HTTPX POST (autocomplete), TRAWL GET (pages) | 1 | `radiohead.bandcamp.com/track/paranoid-android` and the other corpus pages | Cleared: automation detection |
| Beatport | pass (track) | pass (track, album) | TRAWL GET | 3 then 2 | `beatport.com/track/missing/27201133`, `beatport.com/release/nothing-left-to-lose/4075859` | Cloudflare and DataDome cleared; the album-search hop stays non-critical by operator decision (warm-session 304, cold budget) |
| Juno | closed by operator | pass | TRAWL GET | 1 | `juno.co.uk/products/burial-untrue-vinyl/285827-01/` | Product route cleared (server-rendered); the search results app never renders - closed blocker by operator decision |
| Forced Exposure | pass | pass | TRAWL GET | 3 then 2 | `forcedexposure.com/Catalog/andy-stott-late-loop-lp/LOVE.154LP.html` | The expected AWS WAF never appeared |
| Bleep | pass | pass | TRAWL GET | 2 | `bleep.com/release/13113-burial-untrue` (search), `bleep.com/release/288787-burial-untrue` (direct) | Cleared: JavaScript storefront |
| Phonica | open blocker | pass | TRAWL GET | 3 | `phonicarecords.com/product/burial-truant-rough-sleeper-hyperdub/111124` | Product route cleared; the search POST stays refused by Sucuri - open blocker by operator decision |
| Boomkat | closed by operator | pass | TRAWL GET | 3 | `boomkat.com/artists/burial/releases/rpwizvhj/untrue-c8630b` | Product route cleared; search navigation never completes - closed blocker by operator decision |
| Norman Records | n/a (no search operation) | pass | TRAWL GET | 3 | `normanrecords.com/records/94267-burial-untrue` | Cleared |
| Genius | pass | n/a (no URL operation) | HTTPX GET (API), TRAWL GET (song HTML) | 1 | `genius.com/Radiohead-paranoid-android-lyrics` | Cleared; the API token never reaches TRAWL |
| AllMusic | pass (album), `not_found` (track) | pass | TRAWL GET | 3 then 2 | `allmusic.com/album/ok-computer-mw0000024289` | Cloudflare cleared; the track search genuinely names no record |
| Album of the Year | pass | pass | TRAWL GET | 3 then 2 | `albumoftheyear.org/album/362-radiohead-ok-computer.php` | Cloudflare cleared |
| Press Reviews | pass (Pitchfork, The Quietus) | n/a | TRAWL GET (search and review pages), HTTPX POST (Quietus Algolia) | 1 | `pitchfork.com/reviews/albums/6659-amnesiac/`, `thequietus.com/quietus-reviews/album-of-the-week/burial-tunes-2011-to-2019-review/` | The Wire answers an hCaptcha shell at every tier - open blocker by operator decision |
| Resident Advisor | pass | n/a (no URL operation) | TRAWL POST (GraphQL) | 3 | `ra.co/reviews/4920` | Cloudflare plus POST cleared |
| WFMU | pass | n/a (no URL operation) | TRAWL POST (form), TRAWL GET (playlists) | 3 | `wfmu.org/playlists/shows/` | Cleared |
| Rate Your Music | open blocker | open blocker | - (refused at every tier) | 3 | (never fetched; corpus expects `rateyourmusic.com/release/album/radiohead/ok-computer/`) | Sonemic 403 refusal at every tier, ladder exhausted after tier 3 - open blocker by operator decision of 2026-12-14 |
| WhoSampled | pass | pass | TRAWL GET | 3 then 2 | `whosampled.com` sample-detail pages (offset 8 relation) | Cloudflare cleared, under `--force-live` |
| 1001Tracklists | open blocker | open blocker | TRAWL POST (search), TRAWL GET (track, sets) | 3 | `1001tracklists.com/track/j4rvgx/daft-punk-one-more-time/index.html` and its set pages, parsed from the live capture | The search POST clears with a clearance cookie; the track page's 206 shell never resolves within the pinned service's 128-second scrape deadline in the three windows tried on 2026-12-14, and the deadline cleanup destroys the session before the direct row reuses it - open blocker by operator decision of 2026-12-14, recipe recorded |

The other 14 adapters (API rows and the two stage 8 shops):

| Adapter | Live fact | Transport (method) | Fact page | Obstacle |
| --- | --- | --- | --- | --- |
| Hard Wax | pass (search, direct) | HTTPX GET (feed), TRAWL GET (pages) | `hardwax.com/55357/burial/untrue/` | None (stage 8) |
| Soundohm | pass (search, direct) | TRAWL GET | `soundohm.com/product/untrue` | None (stage 8) |
| Spotify | pass (4 rows) | HTTPX GET (Web API) | `open.spotify.com/track/6LgJvl0Xdtc73RJ1mmpotq`, `open.spotify.com/album/57o6rhS5v8qPeRPzrNRWF9` | None |
| MusicBrainz | `alternative rock` confirmed 2026-12-14 (row stopped at the third exchange) | HTTPX GET (WS/2) | `musicbrainz.org/recording/9f9cf187-d6f9-437f-9d98-d59cdbd52757` | The egress rolling budget answers HTTP 503 to every sustained flow (third day); the seven other rows stay blocked - environment blocker |
| iTunes | pass (4 rows) | HTTPX GET | `music.apple.com` corpus pages | None |
| Discogs | pass (7 of 7 rows; track re-verified 2026-12-14) | HTTPX GET (operator token) | `discogs.com/master/97203`, `discogs.com/release/8541536`, `discogs.com/artist/45`, `discogs.com/label/23528` | None |
| Last.fm | open blocker | HTTPX GET | (never fetched; corpus expects `last.fm/music/Radiohead/_/Paranoid+Android`) | Provider paywall: HTTP 403 error 33 `Pro Required`; the operator holds no Pro subscription - open blocker by operator decision |
| Wikipedia | pass (8 rows) | HTTPX GET | `wikidata.org/wiki/Q2314974`, `en.wikipedia.org/wiki/For_Those_of_You_Who_Have_Never` | None |
| ListenBrainz | pass (4 rows) | HTTPX GET | `listenbrainz.org/track/9f9cf187-d6f9-437f-9d98-d59cdbd52757/` | None |
| SecondHandSongs | pass | HTTPX GET | `secondhandsongs.com/work/6412` | None |
| KEXP | pass (2 rows) | HTTPX GET | `kexp.org/playlist/` | None |
| YouTube | pass (2 rows) | HTTPX GET | `youtube.com/watch?v=Lt8AfIeJOxw` | None |
| SoundCloud | pass (2 track rows) | HTTPX GET (`api-v2`) | `soundcloud.com/radiohead/paranoid-android` | Album rows stay fixture-only: the only available album witness is a mocked set response |
| NTS | pass | HTTPX GET | `nts.live` episode pages | None; producer attribution fixed |

### The three-way challenge split

**Challenges TRAWL resolves.** Bandcamp's automation detection (pages at
tier 1, autocomplete on HTTPX); Beatport's Cloudflare and DataDome (release
and track pages at tiers 2-3); Juno's product route (server-rendered,
tier 1); Forced Exposure's catalogue pages (the expected AWS WAF never
appeared, tiers 3 then 2); Bleep's JavaScript storefront (tier 2); the
Phonica product page behind the Sucuri edge (tier 3); the Boomkat product
page behind Cloudflare (tier 3); the Norman Records challenge (tier 3);
Genius's withheld song HTML (tier 1, token-free); AllMusic's Cloudflare
(tiers 3 then 2); Album of the Year's Cloudflare (tiers 3 then 2); the
Pitchfork and Quietus review pages (tier 1, with the Quietus search on its
own Algolia backend through HTTPX); Resident Advisor's Cloudflare and
GraphQL POST (tier 3); WFMU's form POST and playlist pages (tier 3);
WhoSampled's Cloudflare (tiers 3 then 2); the 1001Tracklists search POST
(tier 3 with a clearance cookie); and the Hard Wax and Soundohm product
pages (tier 1, stage 8).

**Challenges TRAWL does not resolve** (each carries its operator decision
next to the result): Rate Your Music's Sonemic 403 at every tier (open
blocker); the Phonica form-search POST refused by Sucuri (open blocker);
The Wire's hCaptcha shell at every tier (open blocker; the row's
`live_skip` names the decision); the Boomkat search storefront that never
completes navigation at any budget (closed blocker); the Juno search
results app that never renders (closed blocker; the service's 30-second
goto cap is not the binding constraint); the Beatport album-search hop
(non-critical, patient retry at the right session temperature); and the
1001Tracklists track pages, whose 206 shell does not resolve within the
128-second scrape deadline in the three windows tried, with the deadline
cleanup destroying the session before the direct row reuses it (open
blocker, recipe recorded and proven).

**Unreachable routes.** The MusicBrainz WS/2 API answers HTTP 503 to every
sustained flow from this egress (third consecutive day) while single
spaced requests pass - the track fact was confirmed live on 2026-12-14 and
the remaining rows stay blocked as an environment blocker. The Last.fm API
answers HTTP 403 error 33 `Pro Required`, a provider paywall the operator
does not hold a subscription for (open blocker). The 35 `unavailable`
operations each name a real unsupported operation, validated by the
offline corpus check (33 adapters, 109 scenarios, 35 unavailable
operations, zero cases run).

### Acceptance scorecard

31 of 33 adapters hold a live fact: 30 through passing matrix rows and
1001Tracklists through pages captured live on a matured session that parse
end to end to the expected relation. Rate Your Music and Last.fm hold no
live fact and carry the operator's open-blocker decisions. Every API-only
run reports zero TRAWL calls - the stage 7 rows, today's MusicBrainz run
with no TRAWL endpoint configured at all, and today's Discogs rerun. No
`fact_missing` or `blocked` row remains among the 19 without an operator
decision or a genuine `not_found` recorded next to it, and no coverage
threshold, import contract or suppression was relaxed: this stage changed
documentation and evidence only.

### Press reviews split into Pitchfork and The Quietus sources, 2026-12-14

The operator's follow-up decision after stage 9.8: the Press Reviews facade
became two independent sources, `pitchfork` and `quietus`, each registered,
configured and verified on its own, and The Wire was dropped entirely - every
page of the site answers an hCaptcha shell to this profile, an open blocker
that no longer warrants a parser. The `pressreviews` source name is removed
(a breaking change to `--sources`, `DEADWAX_DEFAULT_SOURCES` and the corpus
IDs); both new sources take its place in the default set, which now numbers
21 sources.

What each source does:

- `pitchfork` (group `press`, links pass, tier-1 GETs): reads a Pitchfork
  review link from earlier passes, else searches the server-rendered
  `/search/?q=` page and reads the picked review. Its own
  `PitchforkSettings` (rate 0.5) and `TrawlPolicy(max_tier=3)`.
- `quietus` (group `press`, links pass): reads a Quietus review link from
  earlier passes, else POSTs the publication's own Algolia backend through
  the plain-HTTP API client and reads the picked review on tier 1. Its own
  `QuietusSettings` and `TrawlPolicy(max_tier=3)`.

The corpus rows became `pitchfork-album-search` (search GET plus review GET,
the Amnesiac witness) and `quietus-album-search` (Algolia POST plus review
GET, the Burial *Tunes* witness); the Wire row was deleted, and the matrix
now runs each row with its own source alone, so the Quietus row's identity
is the Quietus page's own spelling ("Tunes, 2011 to 2019") rather than the
merged-dossier restatement of stage 9.8. Six explicit skip rows document the
per-source operations the corpus does not carry a witness for (track
searches and URL forms; the Pitchfork track-review rows were observed live
but no track review page was recorded).

Live verification on 2026-12-14 (matrix, `--mode trawl`; the TRAWL
container had been removed and was recreated with the stage 9.2 settings;
raw report `9.9-pitchfork-quietus.json` under
`/private/var/.../T/opencode/deadwax-stage9-live/`):

| Row | Result | Serving |
| --- | --- | --- |
| `pitchfork-album-search` | pass | search GET and review GET on TRAWL tier 1 (7.2 s, 5.9 s) |
| `quietus-album-search` | pass | Algolia POST on HTTPX (819 ms), review GET on TRAWL tier 1 (1.8 s) |

The offline corpus check now validates 34 adapters, 108 scenarios and 38
unavailable operations. `uv run poe check` passes 2021 tests at 97.43%
coverage, the strict docs build passes, and `git diff --check` is clean.
