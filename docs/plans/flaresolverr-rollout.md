# Deadwax and TRAWL rollout

## Goal

Publish a versioned `ghcr.io/rwrotson/deadwax` image for `linux/amd64` and
`linux/arm64`, with Compose installation that works without a GHCR login
and instructions for updating and rolling back. Keep local Patchright and
Nodriver available as separate installation options.

Replace the FlareSolverr service in Compose with TRAWL through `/v1`,
then switch to TRAWL's native `/scrape` API after verifying both routes.
Use the Compose stack to test the entire source registry. Record the actual
transport, page fetch result, fact extraction result and failure reason
for each scenario in a dated matrix. Record which blocks TRAWL clears
and which routes stay unreachable regardless of transport.
Measure service startup, browser startup and repeated requests
independently in a reproducible benchmark. Use the measurements to decide
whether to optimize browser reuse. Group the work so every stage carries
a single refusal-risk label and can be assigned as a whole.

## Working through the plan

1. Read `AGENTS.md`, the architecture and relevant layer guides. Check
   `git status --short --branch` and recent commits. Work on the first
   incomplete stage only. Append dated evidence with versions, commands,
   outcomes and reasons for skips, then stop at the stage boundary and
   provide the Conventional Commit message.
2. Stages 1–3 and the completed follow-ups document the FlareSolverr
   baseline. Start new rollout work at stage 4. Each stage carries one
   refusal-risk label and is assigned as a whole. Keep release tags and
   commits with the owner. Publish after verifying the image, matrix
   and benchmark.

## Stage 1. Docker image and Compose

Status: complete.

- Add a multi-stage Dockerfile and a `.dockerignore`. Build a wheel from
  the checkout and install it with the `cli` dependencies locked in
  `uv.lock` into Python 3.14. Include system certificates. Run the CLI as
  a non-root user and label the image with the source repository, version
  and revision.
- Exclude `.env`, the virtual environment, logs, local state and
  temporary artifacts from the build context. Create `/state` writable
  by the runtime user. Store the SQLite cache and run journal under
  `/state` via `DEADWAX_CACHE__PATH` and `DEADWAX_RUNS__DIR`.
- Check `deadwax --version`, `deadwax sources --format json`, the
  effective UID and the absence of `curl_cffi`, Patchright and Nodriver.
  Compare the CLI and wheel versions with the OCI version label.
- Add `compose.yaml` with an on-demand Deadwax service that pulls
  `ghcr.io/rwrotson/deadwax:${DEADWAX_IMAGE_TAG}`. Require the tag and
  run the CLI with `docker compose run --rm deadwax …`. Add
  `compose.dev.yaml` to build the same Dockerfile from the checkout.
- Pin FlareSolverr v3.5.2 by its verified image digest. Give the two
  services a dedicated Compose network with egress to the source hosts.
  Keep port 8191 inside the Compose network. Set
  `DEADWAX_HTTP__BROWSER_BACKEND=flaresolverr` and
  `DEADWAX_HTTP__FLARESOLVERR_URL=http://flaresolverr:8191/v1`. Mount the
  operator's TOML read-only in Deadwax only. Keep keys and configuration
  with the operator.
  [Compose networks](https://docs.docker.com/reference/compose-file/networks/),
  [FlareSolverr deployment](https://github.com/FlareSolverr/FlareSolverr/tree/v3.5.2).
- Check `GET /health` for `status=ok` every five seconds with a
  90-second start period. Make Deadwax depend on `service_healthy`.
  Exercise page loading separately through `/v1`. Keep HTML logging
  disabled.
  [FlareSolverr routes](https://github.com/FlareSolverr/FlareSolverr/blob/v3.5.2/src/flaresolverr.py),
  [Compose startup order](https://docs.docker.com/compose/how-tos/startup-order/).

Acceptance requires successful `docker compose config` with the base
file and dev override. Start the local candidate and use its client to
check controlled HTML, a redirect, an origin 404 whose status is unknown
to Deadwax, and a confirmed block. Stop FlareSolverr, verify the failure
diagnostic, restart it and repeat a successful request. Verify cache and
journal persistence after the CLI exits. Run `uv run poe check`,
`uv run --group docs properdocs build --strict` and `git diff --check`.

Commit message is `feat(deploy): add Docker image and Compose for FlareSolverr`.

## Stage 2. Scenario corpus and verification tool

Status: complete.

Get the complete registry from `describe_sources()` on each run.
Include opt-in and unconfigured adapters. An offline check must flag any
adapter without a scenario or an explicit reason for inapplicability.
The current registry has 33 adapters.
[Registry](../../src/deadwax/sources/registry.py#L39).

| Group | Adapters | Verification |
| --- | --- | --- |
| API only, 12 | Spotify, MusicBrainz, iTunes, Discogs, Last.fm, Wikipedia, ListenBrainz, SecondHandSongs, KEXP, YouTube, SoundCloud, NTS | Exercise supported scenarios in server mode. Use events to confirm httpx and zero FlareSolverr calls. |
| API plus browser profile, 4 | Deezer, Bandcamp, Hard Wax, Genius | Exercise both branches and attribute each fact to its transport. Check Hard Wax API search and product HTML separately, and Genius API facts and song HTML separately. |
| Browser profile, 17 | Odesli, Beatport, Soundohm, Juno, Forced Exposure, Bleep, Phonica, Boomkat, Norman Records, AllMusic, Album of the Year, Press Reviews, Resident Advisor, WFMU, Rate Your Music, WhoSampled, 1001Tracklists | Run all applicable scenarios in server mode. For public GETs also exercise FlareSolverr as the sole HTML transport. Record the actual reason for POST and other incompatible requests. |

- Add a TOML corpus under `tests/fixtures/` with stable scenario IDs,
  adapter, entity kind, query form, expected identity and at least one
  expected fact with provenance. Cover search by name and direct URL
  for each supported kind where the adapter offers those operations.
  Start with track and release, then add artist and label according to
  `kinds`. Record why unavailable operations cannot be exercised.
- Odesli receives a streaming URL. Press Reviews receives a URL from a
  previous pass. Check Pitchfork, The Quietus and The Wire separately.
  Use a direct URL for Norman Records and a public record URL for
  WhoSampled. Separate HTML GET and required POST steps for Phonica,
  1001Tracklists and WFMU. For Resident Advisor, verify the actual
  GraphQL POST. For multi-adapter scenarios, verify fact provenance
  so another source's result cannot satisfy the case. [Source guide](../sources.md).
- Add `--flaresolverr-url` and JSON output to
  `scripts/probe_access.py matrix`. Make local browser imports optional
  for `httpx,flaresolverr`. Add a `lookup-matrix` command using
  `Deadwax.lookup()` and existing HTTP events for transport attribution.
  [Existing probe](../../scripts/probe_access.py#L306), [run journal](../runs.md#events).
- Define `native-http` with plain httpx, `server` with standard server
  behavior and `remote-html` with FlareSolverr as the sole HTML transport
  while retaining ordinary API branches. Disable the cache in all
  three modes. Run local browsers as a separate comparison when needed
  to distinguish a transport failure from a parser failure.
- Output JSON for reanalysis and a Markdown summary. Record scenario
  ID, mode, attempts, responding transport, timings and fact check.
  Distinguish blocks, incomplete pages, timeouts, service failures,
  incompatible requests, record mismatches, `not_found`, missing keys,
  quotas and access-related skips. Use `null` for unknown origin status.
  Sanitize URLs and metadata and load credentials from ordinary settings.

Acceptance requires corpus coverage for the whole registry and
`lookup-matrix` working with `deadwax[cli]`. Verify classification,
fact extraction and transport attribution with mocks and controlled
pages. Make live runs explicitly opt-in.

Commit message is `test(sources): add FlareSolverr coverage matrix`.

## Stage 3. Full source run

Status: complete.

Access-related skips in this stage are baseline evidence, not release
blockers; stages 8 and 9 re-open those routes.

1. Start with Bandcamp for a mixed route, Hard Wax for API search and
   HTML, Soundohm for HTML search and release fetch, MusicBrainz for
   API without FlareSolverr, and Phonica for separate GET and POST results.
2. Run the corpus sequentially in all three modes. Honor source rate
   limits and timeouts. Stop the series for a source on a 429 or explicit
   refusal and record the reason. Attempt the live route for every
   source, including challenge-protected ones such as Rate Your Music and
   Beatport. Verify local fixtures where a live scenario cannot run and
   record why.
3. Record fetch, correct fact extraction and actual transport
   independently. For a FlareSolverr success, require the expected fact
   with the target source's provenance and a confirmed FlareSolverr
   request that produced it.
4. Add a dated result table to the docs with image versions and digests,
   platform, mode, scenario, result and evidence type. If the run finds
   a transport or parser defect, track it in a separate stage and repeat
   affected scenarios after fixing it.

Acceptance requires a result or specific skip reason for all 33 adapters.
Show search and direct open separately. The table must identify verified
routes without a local browser, routes that use ordinary APIs or another
transport, and scenarios where access remains unconfirmed.

Commit message is `docs(sources): record FlareSolverr compatibility results`.

## Stage 4. TRAWL through `/v1` in Compose

Status: complete.

- Replace the `flaresolverr` service with `trawl`, using
  `ghcr.io/germondai/trawl:2.0.0` and manifest digest
  `sha256:41d1108393111dc5755238db370366bb0355a7435bd58262d0e30694173ad08b`.
  Run one instance with `SESSION_CACHE_DRIVER=memory`. Keep port 8191
  on the existing Compose network. Check `GET /health` with the
  image's `curl -sf` probe and make Deadwax depend on `service_healthy`.
  [Image manifest](https://github.com/germondai/trawl/pkgs/container/trawl/1726380347?tag=2.0.0),
  [minimal Compose configuration](https://github.com/germondai/trawl/blob/v2.0.0/docker-compose.minimal.yml).
- Keep `DEADWAX_HTTP__BROWSER_BACKEND=flaresolverr` as the protocol
  selector and set `DEADWAX_HTTP__FLARESOLVERR_URL=http://trawl:8191/v1`.
  Use the existing HTTP client and ladder. Document rollback to the
  previous Compose revision with the same `/state` volume.
  [Compatible API](https://github.com/germondai/trawl/blob/v2.0.0/apps/docs/integrations/prowlarr.md).
- Validate `docker compose config` for the base file and dev override.
  Against a synthetic origin on the Compose network, check controlled
  HTML, the final URL after a redirect, an origin 404 and a refusal that
  yield no fact, service failure and recovery, and cache and journal
  persistence. Verify that an API-only lookup makes zero calls to TRAWL.
  Record smoke results for both platforms before release.

Acceptance requires the controlled smoke to pass on the pinned digest.
This stage contacts no third-party source; live scenarios are stages 7
and 8.

Commit message is `feat(deploy): run TRAWL through the compatible API`.

## Stage 5. Native TRAWL transport through `/scrape`

Status: complete.

- Add `browser_backend=trawl`, the `trawl` HTML transport,
  `http.trawl_url` (`DEADWAX_HTTP__TRAWL_URL` in the CLI), and
  `--trawl-url` in the lookup matrix. Keep the compatible client and its
  configuration available. Select `/scrape` explicitly during validation.
- Apply the existing eligibility rules for public HTML GETs, response
  size limits, timeout budget, and cache policy to `POST /scrape`.
  Read HTML and the final URL. Record the origin status only when the
  reply identifies it reliably. Attribute service failures and origin
  refusals separately where the reply supports the distinction. Record
  the reported tier, timings and session reuse as diagnostics. Keep
  response bodies and cookies out of these diagnostics.
  [Native API](https://github.com/germondai/trawl/blob/dev/apps/docs/api-reference/native-api.md).
- Test response parsing and failure classification against fixtures from
  the pinned service. Include malformed and oversized replies, timeouts,
  origin errors and API-only scenarios.
- Repeat the controlled smoke against `/v1` and `/scrape` on the same
  image digest. Compare expected facts, provenance, final URLs, errors
  and timings on controlled pages only.
- Switch the default Compose service configuration to
  `DEADWAX_HTTP__BROWSER_BACKEND=trawl` and
  `DEADWAX_HTTP__TRAWL_URL=http://trawl:8191/scrape` after `/scrape`
  passes every controlled `/v1` check and reports the actual fetch
  method. Keep the `/v1` Compose configuration active if a regression
  remains. Document rollback to the two settings from stage 4.

Acceptance requires the transport tests and the controlled parity check
to pass. Live sources are outside this stage.

Commit message is `feat(sources): add the native TRAWL HTML transport`.

## Stage 6. Controlled latency and repeat-request cost

Status: complete.

- On the same pinned TRAWL image, measure container start to `/health`,
  then service readiness to the first successful response on each
  endpoint. Measure browser startup separately where it can be observed.
  Record platform, CPU and memory limits, image digest and endpoint.
- Run two series of 30 sequential requests per endpoint on controlled
  pages. Compare the first request after a clean service start with
  repeated requests, and test concurrency of two separately. Record
  median, p95, errors, CPU time and peak memory. Include the fetch method
  and observed session reuse where available.
- Confirm that an API-only lookup makes zero calls to TRAWL and record
  its timings separately.

Use the results to decide whether explicit session reuse warrants a
separate implementation stage. Live per-source repetition belongs to
stage 8.

Acceptance requires reproducible numbers for both endpoints on both
platforms, with no third-party source contacted.

Commit message is `perf(sources): benchmark TRAWL fetch latency`.

## Stage 7. Live API routes

Status: complete with three holds.

- Run the API-only adapters through the composed stack using their
  documented public APIs and the operator's credentials from ordinary
  settings. Keep the existing rate limits, timeouts and stop rules.
- Confirm from the run events that every API-only lookup makes zero
  calls to TRAWL. Record the expected fact, provenance, request count
  and responding transport.
- Cover Spotify, MusicBrainz, iTunes, Discogs, Last.fm, Wikipedia,
  ListenBrainz, SecondHandSongs, KEXP, YouTube, SoundCloud and NTS.
  Repeat the MusicBrainz 503 and Discogs block checks; a throttled or
  refused API stays open until the provider responds.
- Reuse the corpus and `lookup-matrix`. This stage makes no HTML
  fetches.

Acceptance requires a row for each API-only adapter with a verified
fact and zero browser transport calls, or the observed API error.

Commit message is `test(sources): verify live API routes through the TRAWL stack`.

## Stage 8. Live HTML routes

Status: complete.

- Run the HTML scenarios from the corpus and the route inventory
  through the stage 5 default endpoint, starting with Hard Wax and
  Soundohm. Cover Bandcamp's mixed route and the shop and database
  pages that load without a challenge.
- Run remote HTML only where the service can enforce the request
  boundaries and stop rules. Record the expected fact, provenance,
  final URL, origin status, responding transport, endpoint and image
  digest.
- Repeat one representative case per verified source up to three times
  in `server` and `remote-html` modes for the live latency comparison.
- Record the observed obstacle for every route that does not yield its
  fact. Do not attempt to defeat a challenge in this stage; pass those
  routes to stage 9.

Acceptance requires search and direct-open results separately, with
every HTML adapter either verified or listed in stage 9 with its
observed obstacle.

Commit message is `test(sources): verify live HTML routes through TRAWL`.

## Stage 9. Block bypass across the source registry

Status: complete. The operator's decisions of 2026-12-13/14 close the
blocked routes: Rate Your Music, the Phonica search POST, The Wire, the
Boomkat and Juno search apps, Last.fm's Pro paywall and the 1001Tracklists
track pages stay open blockers, and the MusicBrainz egress budget is an
environment blocker. 31 of 33 adapters hold a live fact.

The stage succeeds when every adapter has at least one live fact, and
all 19 HTML routes produce their fact through TRAWL. Three decisions
shape the work and were taken on 2026-12-13:

- TRAWL carries HTML routes only, GET and POST through an explicit
  per-source policy. API routes stay on HTTPX, because a browser around a
  JSON API breaks transport attribution and slows every lookup.
- The ladder is TRAWL Tier 1, TRAWL headless, TRAWL headful, local
  Patchright, local Nodriver, then a POST path for POST-only routes. When
  a source exhausts it, work stops on that source and the operator
  receives the observed challenge or refusal, each tier's result, and the
  choice between a paid solver, a residential proxy, a partner API
  and an open blocker. Nothing beyond the ladder runs without
  that decision, the choice is recorded in the evidence, and the rest of
  the registry continues meanwhile.
- The corpus may change here: remove the `live_skip` entries that only
  guard the live run, replace synthetic or stale witnesses, and restate
  an expected fact only from content observed on the page.

### 9.1. Transport contract

`TrawlFetcher` in `src/deadwax/sources/_http/trawl.py` sends only `url`,
`maxTimeout` and `solveEmbeddedCaptchas`, and `Ladder._remote_skip` in
`src/deadwax/sources/_http/ladder.py` refuses any request that is not a
bare public GET. Extend both behind an explicit per-source policy:

- `Request` in `src/deadwax/sources/_http/messages.py` carries the
  method, the body and its encoding, and the service call sends `method`,
  `postData`, `headers`, `maxTier`, `skipHttp`, `waitForSelector`,
  `contentWaitForSelector` and `sessionId`. The reply's `tier`,
  `sessionCached`, `statusCode`, `blockedEvidence` and `redirectChain`
  reach the trace and the matrix row.
- A `sources.<name>.trawl` policy in `src/deadwax/sources/config.py`
  names the method, the exact body encoding, the allowed headers
  (`content-type`, `x-requested-with`, `accept-language`, `origin`,
  `referer`), an optional session name and a tier cap. Nothing is global,
  so a new POST route cannot inherit another source's grant.
- `_remote_skip` moves from "GET only, no headers, no body" to "GET or
  the policy's exact method, no credentials, no fragment, host in the
  policy's allowlist, headers a subset of the policy's set". `cookie`,
  `authorization` and `proxy-authorization` stay forbidden, as do URL
  userinfo and non-HTTP schemes.
- One TRAWL session per source is reused between search and the detail
  hop so a clearance cookie survives. The session ID is derived, not
  random, and appears in the trace event.
- A blocked or challenged reply is classified rather than raised as an
  ordinary transport error, so the ladder records the tier, the challenge
  type and whether a later step changed the answer.
- Tests cover a POST with body and headers, header rejection, credential
  rejection, malformed and oversized replies, a timeout, session reuse
  and the tier cap, and they keep the invariant that an API adapter never
  selects TRAWL.

### 9.2. Service deployment

The deployed service keeps the stage 5–8 digest and adds environment
settings only:

- `BROWSER_POOL_SIZE=2`, `BROWSER_HEADFUL_POOL_SIZE=1`,
  `BROWSER_VIRTUAL_DISPLAY=true` for the shops that reject headless,
  `BROWSER_LAUNCH_TIMEOUT_MS=180000`, `SCRAPE_MAX_TIMEOUT_MS=120000`,
  `BROWSER_RECYCLE_AFTER_CONTEXTS` and `SESSION_CACHE_DRIVER=memory`.
- `TIER1_TRANSPORT=wreq` for TLS impersonation, `shm_size: 1g` and 2–3 GB
  of memory.
- The built-in CAPTCHA solvers stay enabled. A third-party solver is
  configured through the environment only when the operator supplies a
  key.

Compose keeps the native `/scrape` endpoint and the `deadwax` command
unchanged; the settings live in the Compose file or an untracked
override.

### 9.3. Matrix runner

`scripts/lookup_matrix.py` gains `MatrixMode.TRAWL`, which sends every
HTML request through TRAWL and every API request through HTTPX, and
`configure_mode` wires it through `HttpSettings.browser_backend` and
`trawl_url`. Rows report the method, tier, session reuse, final URL,
origin status, challenge and responding transport. Cache and retries
stay disabled, the source stop rules stay in force, and `--force-live`
lets Rate Your Music, WhoSampled, Beatport and Press Reviews run at all.
One source runs at a time, with at least two seconds between requests and
a cooldown after a refusal.

### 9.4. Routes and adapter work

Every row ends with a live fact through TRAWL or a recorded blocker and
its class. Search and direct-open stay separate.

| Adapter | Live route | Expected fact | Main obstacle | Work |
| --- | --- | --- | --- | --- |
| Odesli | GET `song.link`, `album.link` | Deezer link | Landing page needs JavaScript | `waitForSelector`, seeded from the stage 7 Spotify row |
| Deezer | GET `www.deezer.com/track/…` | Track link | HTML is only the API fallback | Forced-fallback scenario; the API row is unchanged |
| Bandcamp | Autocomplete POST on HTTPX, page GET on TRAWL | `ambient`, links | Automation detection | Pages through TRAWL, search through the API |
| Beatport | GET search, track, release | `Pop`, `Four Tet` | Cloudflare, DataDome | Headful, `__NEXT_DATA__` parser, partner API as the fallback |
| Juno | GET search, product | `Deep Dubstep` | Challenge | Browser tier, refreshed selectors |
| Forced Exposure | GET search, catalogue | Label | AWS WAF, HTTP 403 | WAF solver, then Patchright |
| Bleep | GET search, release | `Dubstep` | JavaScript storefront | Browser tier with `waitForSelector`, real witness URL |
| Phonica | POST form search, GET product | `Phonica`, `Truant` | Sucuri 403 on the POST | TRAWL POST, then a Patchright form submit, then GET search |
| Boomkat | GET search, release | `Dubstep` | Cloudflare | Headful |
| Norman Records | GET record | Tags | Challenge | Hidden, then headful |
| Genius | API, then GET song HTML | Lyrics | Song HTML withheld | TRAWL GET; the token never reaches TRAWL |
| AllMusic | GET search, album, song | `Stephen Thomas Erlewine` | Cloudflare | Headful; an alternative route if refused |
| Album of the Year | GET search, album | `Art Rock` | Cloudflare, authorization | Headful; operator authorization |
| Press Reviews | GET the real Pitchfork, Quietus and Wire pages | Publication | Synthetic links | Real review links first, then TRAWL |
| Resident Advisor | POST GraphQL | `Resident Advisor` | Cloudflare plus POST | TRAWL POST with a session, else a browser `fetch` |
| WFMU | GET, POST, GET playlists | `broadcast` | Form POST | TRAWL POST |
| Rate Your Music | GET search, release | `Art Rock` | Sonemic challenge | Headful; the highest risk |
| WhoSampled | GET track, sample | Offset `8` | Cloudflare | Headful |
| 1001Tracklists | POST search, GET track and set | `Eric Hamilton` | Cloudflare plus POST | TRAWL POST, headful |

The other 14 adapters keep their stage 7 rows, and an API-only adapter
must show zero TRAWL calls. The stage 7 holds that are still open
(Last.fm, SoundCloud, NTS, the MusicBrainz 503 and part of Discogs) are
closed here too, or recorded with a blocker, so "every adapter" stays
literal.

### 9.5. Parser and fact repair

Each source that returns HTML without its fact needs a live fixture
captured without cookies or secrets, then repaired selectors, JSON-LD,
`__NEXT_DATA__` or fallback markup, unit tests against that fixture, and
a rerun until the fact appears or the blocker is recorded. Provenance
stays on the original page.

### 9.6. Live run and escalation

The order per source is TRAWL Tier 1, TRAWL headless, TRAWL headful,
local Patchright, local Nodriver, and for a POST-only route TRAWL POST
then a Patchright form submit. Rules: one source at a time, two seconds
between requests, stop after the first 403, 429 or challenge, no retry
hammering, and every attempt written to JSONL with the adapter, scenario,
method, sanitized URL, tier, session, status, challenge, duration and
fact.

A source that exhausts the ladder stops and is reported to the operator
with the evidence before anything beyond the ladder runs. The report
names the challenge or refusal as observed, each tier's result and the
four options, and the operator decides per source.

### 9.7. Acceptance

Acceptance requires a live fact through TRAWL for all 19 HTML adapters
and a live fact for the other 14, with zero TRAWL calls from the
API-only ones. Specifically:

- Search and direct-open rows stay separate where the adapter supports
  both.
- No `fact_missing` or `blocked` row remains among the 19; any remaining
  `unavailable` names a real unsupported operation.
- A source that exhausted the ladder carries the operator's decision next
  to its result.
- The compatibility report has one row per adapter with its transport,
  method, tier, final URL and obstacle, and splits the challenges TRAWL
  resolves, the challenges it does not resolve and the unreachable
  routes.
- `uv run poe check`, the strict ProperDocs build and `git diff --check`
  pass. Coverage thresholds, import contracts and suppressions are not
  relaxed, and tests stay offline except `tests/integration/` under
  `--live`.

Commit message is `test(sources): verify TRAWL block bypass for every source`.

## Stage 10. Public release and maintenance

Status: complete. The release published `ghcr.io/rwrotson/deadwax:v0.7.0`
for both platforms after one latent pydantic-floor fix that the release run
itself surfaced; both images were then pulled anonymously through Compose
and a controlled lookup ran without a local browser on each platform.

- Extend the existing release workflow after CI and wheel build.
  Build with the wheel from the same release and the verified Dockerfile.
  Build for `linux/amd64` and `linux/arm64` and verify the CLI on both.
  Publish `ghcr.io/rwrotson/deadwax:vX.Y.Z` for tags that pass existing
  project version validation. Use manual workflow runs for build
  verification. Record the published manifest digest, revision and
  version.
  [Release workflow](../../.github/workflows/release.yml),
  [multi-platform builds](https://docs.docker.com/build/ci/github-actions/multi-platform/).
- Grant `GITHUB_TOKEN` permission `packages: write` only in the
  publishing job. Preserve SHA-pin conventions for Actions. Confirm
  that the package is public and linked to the repository with the
  owner on first release. Verify anonymous pull with a clean Docker
  configuration before announcing installation.
  [GitHub package visibility](https://docs.github.com/en/packages/learn-github-packages/configuring-a-packages-access-control-and-visibility).
- With the pulled image, run `docker compose pull`, wait for service
  readiness, and run a controlled GET through TRAWL. Reuse the live
  facts recorded in stages 7–9 and the matrix for the per-source rows;
  do not repeat third-party requests during release verification. Match
  the CLI version and digest to the release.
- Document install, readiness, journal access, shutdown, upgrade and
  rollback by changing the Deadwax version and retaining the volume.
  For a TRAWL upgrade, rerun controlled contract tests and reuse one
  recorded live result before changing the pin. Keep normal CI on local
  tests and controlled smoke. Run the external matrix and benchmark
  separately.

Final acceptance requires pulling both images through Compose without a
GHCR login and running a lookup without a local browser. Provide
verifiable results, access limitations and actual routes for every
adapter. Include `uv run poe check`, strict docs, smoke, benchmark,
unverified operations and platforms, and the versions and digests of
both images in the final report.

Commit message is `ci(release): publish public Deadwax container images`.

## Follow-up stage. Matrix diagnostics

Status: complete.

- Carry the request-boundary stop into the report so a scenario stopped
  before network I/O has an explicit skip reason. Honor provider-specific
  throttling signals such as MusicBrainz's HTTP 503 and stop the whole
  series at the first refusal.
- Investigate the Wikidata artist search parse failure and why the
  matrix could not attribute extracted Wikipedia and Wikidata facts
  to the expected API exchanges. Distinguish an unavailable seed from
  a definitive record miss.
- Recheck the affected cases against fixtures, then repeat allowed routes
  before treating those cases as verified for release.

## Route inventory

This table is not a stage. It records the route for each source and
feeds stages 7–9: a documented API part belongs to stage 7, a public
HTML part to stage 8, and a blocked route to stage 9.

The [compatibility report](../flaresolverr-compatibility.md) records
the stage 3 matrix. The matrix diagnostics evidence below adds the
Wikimedia search replay. The observed facts establish individual
results and provenance. Real FlareSolverr evidence covers controlled
HTML and redirects. Public music-source HTML through FlareSolverr
remains unconfirmed. Stage 8 later verified the two pilot shops
through TRAWL's native API; the other HTML routes stay for
stage 9.

| Source | Live evidence | Route and remaining work |
| --- | --- | --- |
| Spotify | Track and album links from search and direct open. | Use the Web API with application client credentials. |
| iTunes | Genre tags for matched tracks and albums from search and direct open. | Use the Apple Search and Lookup API without a key. |
| MusicBrainz | Alternative rock tag for *Paranoid Android*. Later requests stopped at HTTP 503. | Use WS/2 with an identifying User-Agent and at most one call per second. Repeat outstanding cases within the rate-limit window and stop on throttling. |
| Wikipedia / Wikidata | Track genre, album review publication, artist membership and label relation from four search scenarios. | Use the Wikimedia APIs. Repeat the four direct URL scenarios when the MusicBrainz seed is available. |
| SecondHandSongs | Writer credit for Larry Beckett on *Song to the Siren*. | Use public JSON performance search with source rate limits. |

| Sources with outstanding results | Data still to verify in this rollout | Route to pursue |
| --- | --- | --- |
| Discogs | Genres, credits, catalogue numbers and versions. Authenticated search was blocked. | Retry the blocked search through TRAWL. Then verify documented API search with a token and direct ID lookups separately. |
| Last.fm, YouTube, ListenBrainz | Tags, listening metrics, videos and similar recordings. | Use Last.fm and YouTube credentials. Verify the MusicBrainz seed for the YouTube and ListenBrainz corpus cases. |
| Genius, Deezer, SoundCloud, Odesli | Song metadata, lyrics and additional listening links. | Separate Genius's authenticated API from song HTML. Verify Deezer's API and HTML fallback separately. Confirm SoundCloud application credentials. For Odesli, confirm Songlink landing pages or collect equivalent links from platform APIs where available. |
| Hard Wax, Soundohm | Shop copy, genres and catalogue numbers. Search and direct release cases passed on fixtures. | Confirm the Hard Wax JSON feed and product GET, and Soundohm search and product GET. Verify each route separately. |
| Bandcamp, Beatport, Rate Your Music, WhoSampled | Release notes, credits, track metadata, ratings and sample relations. | Try the Bandcamp, Beatport, Rate Your Music and WhoSampled HTML routes through TRAWL. Beatport also offers a partner API route that needs an adapter. Confirm WhoSampled track and sample detail pages. |
| Phonica, Resident Advisor, WFMU, 1001Tracklists | Shop results, reviews, broadcasts and tracklists. | Verify GET and POST steps separately. Use the HTML transport for GET and required POST requests and record the method each source needs. |
| Juno, Forced Exposure, Bleep, Boomkat, Norman Records, AllMusic, Album of the Year | Shop copy, editorial reviews, ratings and genres. | Identify an API, feed or HTML GET for each source. Verify direct open first, then search where supported. |
| KEXP, NTS | Broadcasts, presenter comments and track neighbours. | Confirm use of the respective API endpoints. Verify the MusicBrainz seed for the selected KEXP track case. |
| Press Reviews | Review content from Pitchfork, The Quietus and The Wire. | Obtain a review link from an earlier source and verify the publisher GET, record match and publisher provenance. |

Start with Hard Wax and Soundohm. Run one search and one direct release
case through `native-http`, then compare eligible HTML GETs in `server`
and `remote-html`. Keep the Hard Wax feed on ordinary HTTPX. Use the
existing stop rules for a refusal or rate limit and record fetch,
expected fact, provenance and responding transport independently.
Include only confirmed HTML routes in stage 8's live repetition. The
controlled benchmark in stage 6 can proceed if neither source has a
working route.

## Evidence

Historical FlareSolverr entries refer to the original stage numbers.
Their stage 4 covered latency and stage 5 covered the public release.
The plan was later regrouped by refusal risk; evidence keeps the
numbering in force when it was written.

### 2026-12-12. Transport checkpoint

- Starting revision `3ec49b2`, project version `0.6.0`.
- Preserved the existing transport work in `0f004e8`
  (`feat: add optional FlareSolverr HTML transport`). Checked the staged
  diff for whitespace errors before committing.
- The earlier 1,901-test checkpoint and controlled FlareSolverr v3.5.2
  checks are historical evidence from the rollout brief. Live music
  sources are scheduled for stage 3.

### 2026-12-12. Stage 1 verification

- On macOS arm64 with Python 3.14.8 and uv 0.12.24,
  `UV_CACHE_DIR=.cache/uv uv run poe check` passed formatting, lint,
  all 16 import contracts, type checking and all 1,901 tests with
  97.54% coverage.
- `UV_CACHE_DIR=.cache/uv uv run --group docs properdocs build --strict`
  passed.
- `docker buildx imagetools inspect flaresolverr/flaresolverr:v3.5.2`
  verified OCI index digest
  `sha256:c80ae007ce2ccdcd217a12426e4f039ef763ff90738c808d38810c3e59323767`.
  The index contains both `linux/amd64` and `linux/arm64` manifests.
- With Docker Engine 29.4.3 and Compose v5.1.3, the base configuration
  resolved to `ghcr.io/rwrotson/deadwax:v0.6.0` for the supplied tag.
  `docker compose config --quiet` passed for the base and override.
  It rejected the base configuration with `DEADWAX_IMAGE_TAG` unset.
  The dev configuration resolved to `deadwax:local`.
- On the native `linux/arm64` Docker Desktop engine, the following
  commands built from checkout and then printed `deadwax 0.6.0` and
  valid source JSON with 33 entries, with the default empty TOML mount.
  The test project used a disposable state volume.

  ```sh
  export DEADWAX_IMAGE_TAG=local
  export VERSION="$(uv version --short)" REVISION="$(git rev-parse HEAD)"
  docker compose --env-file /dev/null -f compose.yaml -f compose.dev.yaml build deadwax
  docker compose --env-file /dev/null -f compose.yaml -f compose.dev.yaml run --rm --no-deps deadwax --version
  docker compose --env-file /dev/null -f compose.yaml -f compose.dev.yaml run --rm --no-deps deadwax sources --format json
  ```

  Omit `--no-deps` for normal runs so Compose checks FlareSolverr
  readiness. Set
  `DEADWAX_OPERATOR_CONFIG` to an operator TOML file readable by the
  container user (UID 10001) to supply settings. Compose mounts the file
  read-only in Deadwax.
- `docker image inspect deadwax:local` reported a native arm64 image
  with OCI source `https://github.com/rwrotson/deadwax`, version `0.6.0`
  and source revision `0f004e826fb317c0f26ba212709692eca9c8a01f`.
  A Python probe inside the image reported Python 3.14.11, installed
  Deadwax wheel version `0.6.0` and effective UID 10001, matching the
  owner of writable `/state`. The system CA store loaded successfully.
  `find_spec` returned no modules for `curl_cffi`, `patchright` or
  `nodriver`.
- `docker build --platform linux/amd64 --build-arg VERSION=0.6.0
  --build-arg REVISION=0f004e826fb317c0f26ba212709692eca9c8a01f
  -t deadwax:rollout-stage-1-amd64 .` built the second architecture.
  `docker run --rm --platform linux/amd64` ran `--version` and
  `sources --format json` through Docker Desktop emulation, reporting
  `deadwax 0.6.0` and 33 sources. The controlled FlareSolverr
  smoke ran on native arm64.
- The Compose smoke used the checked-in base and dev files with a
  temporary override that added a synthetic Boomkat origin on the
  shared network and disabled that network's egress. The
  `deadwax:local` image ID was
  `sha256:48047f0a1d0ce111331e5499d0f3c8627784eb386ffe172dfb36e31743873fa9`.
  FlareSolverr v3.5.2 used Chromium 152.0.7977.82. The operator TOML
  was mounted read-only in Deadwax and the FlareSolverr container had
  no published host port.
- `docker compose up -d --wait flaresolverr smoke-origin` and an
  in-network GET to `/health` returned a healthy service with
  `status=ok`. Separate `docker compose run --rm deadwax <fixture-url>
  --sources boomkat --format json` calls exercised the actual `/v1`
  endpoint. HTML (`6e009e`) and redirect (`924543`) yielded the
  expected album and text with Boomkat provenance. The synthetic
  origin returned 404 (`f2f4ac`) and Deadwax recorded `status: null`
  and the parser error for the missing release. The synthetic 403
  (`074c50`) was classified as a block.
- After `docker compose stop flaresolverr smoke-origin`, a one-shot
  lookup with `--no-deps` reported
  `FlareSolverr request failed (ConnectError)` (`a95821`). Starting
  both services again with `up -d --wait` restored the same HTML
  lookup (`7e82f6`).
- A controlled HTTP 200 primed SQLite with the `httpx` transport
  (`7ae75a`). A new CLI container with both services stopped hit
  that cache (`1e8a33`) without a network attempt. The SQLite file was
  12,288 bytes with a `responses` table. FlareSolverr responses with
  unknown origin status are intentionally ineligible for that cache.
  Fresh invocations of `deadwax runs --format json` and
  `deadwax runs <id> --format json` read the saved run summaries
  and request events from the named state volume.
- The smoke harness and log are available locally as
  `/private/tmp/deadwax-stage1-smoke-v4yo0te8/run-final.sh` and
  `/private/tmp/deadwax-stage1-smoke-v4yo0te8/final.log`. The harness
  verified five real `POST /v1` requests and removed only its disposable
  containers, network and state volume.
- Live music source tests, the external matrix and the benchmark were
  deferred to their planned stages. Public GHCR pull and publication
  are stage 5 work.
- `git diff --check` and `git diff --cached --check` passed before the
  deployment commit.

### 2026-12-12. Stage 2 verification

- Starting revision `2e46c2a`, project version `0.6.0`, Python 3.14.8
  and uv 0.12.24 on macOS arm64.
- `uv run python scripts/probe_access.py lookup-matrix --check --format
  json` found 33 adapters and validated all 138 supported
  adapter/kind/operation combinations. It listed 108 scenarios,
  including 14 with explicit live skips, and 35 unavailable operations
  with reasons. The offline run executed zero cases. Scenarios for the
  same combination can exercise distinct request paths or publications.
- `uv run pytest -n 0 tests/test_lookup_matrix.py
  tests/test_matrix_corpus.py tests/test_probe_access.py` passed 20
  focused tests. The mocks covered the three press publications seeded
  by a MusicBrainz pass, provenance rejection for a seed's unrelated
  fact, MusicBrainz HTTPX routing, Resident Advisor search and review
  GraphQL POST attribution, Phonica POST incompatibility, unknown
  origin status, FlareSolverr timeout and service error, blocking,
  stopping after refusal or 429 and report sanitization.
- On Docker Engine 29.4.3 and Compose v5.1.3, the CLI-only Deadwax
  0.6.0 image ran the offline report and the lookup matrix against an
  isolated local Boomkat fixture. The command inside the image was
  `python /workspace/scripts/probe_access.py lookup-matrix --live
  --mode remote-html --case controlled-boomkat-html
  --case controlled-boomkat-redirect --case controlled-boomkat-missing
  --case controlled-boomkat-blocked --format json`. The stage 1
  FlareSolverr v3.5.2 digest served the real `/v1` endpoint. HTML and
  redirect each yielded the expected sourced text, one FlareSolverr
  call and a `null` origin status. The next two calls timed out before
  reaching the controlled origin. After restarting FlareSolverr and
  rerunning those two cases, the origin 404 produced `fetch=pass`,
  `parse=parse_failed` and `origin_status=null`. The synthetic refusal
  produced `blocked` with no extracted fact. The cause of the two
  initial timeouts was not established.
- The CLI-only image also ran `matrix --live --sources beatport
  --transports httpx,flaresolverr --format json` on the isolated
  network. It skipped both rows with the access reason and zero
  requests. The two transports were exercised with mocks and the
  lookup smoke. Local artifacts are under
  `/private/tmp/deadwax-stage2-smoke-fHBtXS/`.
- `UV_CACHE_DIR=.cache/uv uv run poe check` passed all formatting,
  lint, import, type and test checks with 1,921 tests and 97.57%
  coverage. `UV_CACHE_DIR=.cache/uv uv run --group docs properdocs
  build --strict` and `git diff --check` passed.
- The live music-source matrix is stage 3. No public music sources,
  benchmark or release workflow ran during this stage.

### 2026-12-12 to 2026-12-13. Stage 3 verification

- Starting revision `2bbbd99`, Deadwax 0.6.0. The dated
  [compatibility results](../flaresolverr-compatibility.md) cover all
  33 adapters and give search and direct counts, evidence type,
  observed transports and specific live skip reasons. The cached
  `linux/arm64` CLI-only wheel image had unchanged build inputs. The
  report records both image digests and the pinned arm64 manifest.
- `UV_CACHE_DIR=.cache/uv uv run --offline --locked python
  scripts/probe_access.py lookup-matrix --check` validated 108 cases
  and 35 unavailable operations. The 267 focused tests passed.
  The mock replay covered the five pilot sources first with 71 passes
  and four expected Phonica POST incompatibilities across the three
  modes. The 14 fixture-only cases were skipped without requests in all
  modes and all 28 mock native and remote rows passed on replay.
- The controlled Compose harness ran `lookup-matrix --live --mode
  MODE` for four local Boomkat cases per mode on an internal network.
  Six rows passed with the expected product and provenance. Service logs
  confirmed eight requests to the real FlareSolverr v3.5.2 endpoint.
  The fixture report distinguishes 404 and refusal behavior by mode.
- The outbound runs exercised MusicBrainz, iTunes, Wikimedia,
  SecondHandSongs, Spotify and Discogs sequentially through Compose.
  Their matrix runners used the stock mode and fact checks with a
  guarded HTTPX transport, disabled cache and retries, and reported
  151 external requests and 31 passing rows. The guard stopped
  MusicBrainz after HTTP 503 and Discogs after a block. All live requests
  used ordinary APIs. Public FlareSolverr HTML, dependent cases, and
  sources without a confirmed route have skip reasons.
- Local reports and runner commands are under
  `/private/tmp/deadwax-stage3-live-fcM3Qf/` for public API evidence,
  `/private/tmp/deadwax-stage3-smoke-RUNl9OQo/` for isolated Compose
  evidence and `/private/tmp/deadwax-stage3-fixtures.acTIyF/` for mocked
  evidence. The two disposable Compose projects were removed.
- `UV_CACHE_DIR=.cache/uv uv run --offline --locked poe check`
  passed formatting, lint, imports, types and all 1,921 tests with
  97.57% coverage. `UV_CACHE_DIR=.cache/uv uv run --offline --locked
  --group docs properdocs build --strict` and `git diff --check` passed.
  The broad live test suite was skipped because the guarded routes were
  the live scope. The latency benchmark, release work and
  platform repetition are later stages.

### 2026-12-13. Matrix diagnostics

- Starting revision `cfd63f1`. Playback separates HTTP 200 API errors
  from malformed response data. The stage 3 artist-search response body
  was unavailable, so its original failure could not be reproduced.
  All eight Wikimedia cases passed against recorded responses with
  their exact fact-producing API selectors. Negative selectors left
  attribution unconfirmed. The Kino case identifies Viktor Tsoi's
  member relation by Wikidata URL to allow for display-language changes.
- The diagnostic guard stops a source at the request boundary on a
  detected refusal, challenge or throttle. Tests exercised an HTTP 403,
  HTTP 429 and MusicBrainz HTTP 503 after an initial successful request,
  including an otherwise planned next request and a later mode.
  Withheld requests and unavailable seeds have explicit diagnostics.
- The `native-http` replay made 23 public API requests. The first
  MusicBrainz request returned HTTP 503 and was its only request across
  the two invocations. Wikimedia made 22 successful API requests. Its
  track and artist searches passed with exact attribution on the first
  invocation. The track direct case reported `seed_unavailable`, and
  five cases were held at preflight. The follow-up held the MusicBrainz
  seed at the allowlist and confirmed the album and label searches on
  their independent Wikimedia routes. All four Wikimedia direct URL
  scenarios still require a usable seed for live verification.
- Both invocations used the same request and fact evaluation through
  `run_lookup_matrix`, with retries and cache disabled. The runner
  admitted only the public HTTPS GET endpoints of Wikimedia and
  MusicBrainz and spaced requests by at least 1.25 seconds per source.
  The two reports are available locally as `repeat.json` and
  `fallback.json` under `/private/tmp/deadwax-matrix-diagnostics-fGA0j2/`.
  The refusal regression tests exercise the stop behavior seen in
  stage 3. Discogs's blocked route was excluded from this replay.
- The offline corpus check found 33 adapters, 108 scenarios and
  35 unavailable operations. The targeted live replay used only
  `native-http` for these API paths. The controlled and mock matrix
  checks cover the distinction between the browser transport modes.
- `UV_CACHE_DIR=/private/tmp/deadwax-diagnostics-uv uv run --offline
  --no-sync poe check` passed formatting, lint, all 16 import contracts,
  type checking, and all 1,939 tests with 97.58% coverage. The strict
  documentation build and `git diff --check` passed. The broad live
  suite was skipped in favor of the two allowed-route invocations.

### 2026-12-13. Public source routes

- The [public route report](../flaresolverr-compatibility.md#public-source-routes-follow-up-2026-12-13)
  covers 63 search and 45 direct URL scenarios across 33 adapters.
  It records the methods, expected facts, provenance and observed
  transports, with route-specific reasons for held calls. The
  35 unavailable operations are enumerated by the corpus check.
  Hard Wax and Soundohm were reviewed first.
- On macOS arm64, Deadwax 0.6.0 and Python 3.14.8 ran from the working
  tree based on `cfd63f1`, including the existing Wikimedia diagnostics
  changes. The follow-up runners and sanitized JSON reports are in
  `/private/tmp/deadwax-public-routes-20261213/`. The stage 3 report
  records Docker Engine 29.4.3, Compose 5.1.3, the Deadwax image digest
  and FlareSolverr v3.5.2 digests for the controlled Linux arm64 evidence.
- `UV_CACHE_DIR=/private/tmp/deadwax-public-uv uv run --offline --no-sync
  python scripts/probe_access.py lookup-matrix --check` passed. With
  `PYTHONPATH="$PWD"`, `.venv/bin/python` ran the retained `pilots.py`
  and `run.py` fixture harnesses from the evidence directory. The pilot
  matrix produced 71 passes and four expected Phonica POST
  incompatibilities. The fixture-only replay produced 28 passes in
  native and remote modes. Its live gate held all 42 mode/case rows.
- With `PYTHONPATH="$PWD"`, `.venv/bin/python` ran
  `/private/tmp/deadwax-public-routes-20261213/api.py SOURCE CASE_ID …`
  sequentially for Genius API, Wikimedia direct input, ListenBrainz
  popularity, and YouTube search. A second ListenBrainz invocation added
  `--supporting` for its auxiliary routes. The matrix used Deadwax
  settings, no cache or retries, and an HTTPS route allowlist with
  two-second spacing and source-wide stops. Eleven distinct scenario
  facts passed on 45 HTTP 200 exchanges. Ten cases replayed the
  MusicBrainz seed locally. Every outbound response used HTTPX, with
  zero FlareSolverr calls. No new refusal or rate-limit signal occurred.
- The previous MusicBrainz 503 and Discogs block remained in effect.
  The Genius song-page GET was withheld. Last.fm requires caching
  according to response headers, which the matrix does not implement.
  Public HTML browser comparisons were held because Chromium
  route-level egress was unconfirmed. The internal-network
  Compose result is the available real FlareSolverr evidence. The broad
  live suite was skipped in favor of the gated API checks.
- No new transport or parser defect was isolated in the admitted runs.
  `UV_CACHE_DIR=/private/tmp/deadwax-public-uv uv run --offline --no-sync
  poe check` passed with all 16 import contracts, 1,939 tests and 97.58%
  coverage. Strict docs with ProperDocs 1.6.7 and `git diff --check`
  passed. The latency benchmark and release were outside this follow-up.

### 2026-12-13. Hard Wax and Soundohm replay

- The
  [pilot replay](../flaresolverr-compatibility.md#authorized-pilot-replay-2026-12-13)
  ran Hard Wax followed by Soundohm with Deadwax 0.6.0 and Python
  3.14.8 on macOS arm64. Five corpus cases passed on eight HTTP 200
  responses via HTTPX. No redirects, outbound holds, refusals or
  FlareSolverr calls occurred.
- With `PYTHONPATH="$PWD"`, `.venv/bin/python` ran
  `/private/tmp/deadwax-public-routes-20261213/public-pilots.py
  SOURCE CASE_ID …` in `native-http`. The reports
  `hardwax-live.json` and `soundohm-live.json` were saved alongside
  the runner. The allowlist covered the exact HTTPS GETs and queries
  in the five corpus cases. It applied to redirects and used at
  least two seconds between requests, with retries and cache disabled.
- The stock Compose stack does not enforce a method-and-path allowlist
  for Chromium or a stop at its first challenge. The `server` and
  `remote-html` live comparisons were held. The API-only results and
  existing source stops were carried forward.

### 2026-12-13. TRAWL plan revision

- Verified the TRAWL 2.0.0 image manifest for `linux/amd64` and
  `linux/arm64` and the upstream `/v1` deployment configuration.
- `uv run --offline --no-sync --group docs properdocs build --strict`
  passed using the existing environment and a temporary UV cache.
  `git diff --check` passed. Compose smoke and live checks are scheduled
  for the implementation stages.

### 2026-12-13. Stage 4 verification

- Starting revision `b0ff5fd`, Deadwax 0.6.0, Docker Engine 29.4.3
  and Compose 5.1.3. Built the checkout with `docker build --platform`
  for native Linux arm64 and emulated Linux amd64 on Docker Desktop.
- Verified the TRAWL 2.0.0 index digest
  `sha256:41d1108393111dc5755238db370366bb0355a7435bd58262d0e30694173ad08b`.
  The arm64 manifest was
  `sha256:b063b7d4c008cbbc6606dcb124a6c3d4ab17450b8c220a37b34159b54cc6f386`
  and the amd64 manifest was
  `sha256:b8e63a34a6c726866c76a0475c66b8c3ee0e78286195f9af83054c2f8ad7d3e9`.
  Docker pulls timed out against GHCR. The smoke projects used local
  image references after downloading and verifying the SHA-256 of both
  platform manifests, their config objects and every layer in them.
  The loaded images' root filesystem layer IDs matched those configs.
- `docker compose config --quiet` passed for the base file and with
  `-f compose.yaml -f compose.dev.yaml`. The resolved TRAWL service has
  no host port mapping. Deadwax waits for `service_healthy` and uses
  `http://trawl:8191/v1` through the FlareSolverr protocol.
- The smoke projects ran `docker compose up -d --wait trawl smoke-origin`
  and one-shot `docker compose run --rm deadwax` lookups on a disposable
  internal network. The browser's startup GeoIP discovery requires
  outbound DNS and HTTPS, so the smoke override supplied an IP present
  in TRAWL's local GeoIP database via `BROWSER_GEOIP_IP`. Traffic stayed
  on the internal network. The shorter initial health probe marked
  amd64 unhealthy during warm-up. The final configuration uses TRAWL's
  upstream 30-second interval, 10-second timeout and three retries.

| Controlled check | Linux arm64 | Linux amd64 |
| --- | --- | --- |
| Readiness | `/health` returned `status=ok` and the memory cache was connected | Same under Docker Desktop emulation |
| Boomkat HTML and redirect | Both yielded the expected album and text with Boomkat provenance through `/v1`. The redirect's final URL was `http://smoke.boomkat.com:8080/products/html` | Same |
| Origin 404 | Origin logged 404. Deadwax recorded `status=null` and the missing-release parser error with no fact | Same |
| Origin refusal | Origin logged 403. The compatibility client reported `FlareSolverr could not retrieve the page` with no fact | Same |
| API-only iTunes | The synthetic API yielded the expected track via one HTTPX GET and zero TRAWL calls, both with TRAWL ready and stopped | Same |
| Service failure and recovery | A lookup with TRAWL stopped recorded `ConnectError`. After restart the same transport returned the expected synthetic fact | Same |
| Cache and journal | A new CLI container hit SQLite with zero requests while both services were stopped. The previous Compose revision read the same journal from the project volume | Same |

- `UV_CACHE_DIR=<temporary directory> uv run --offline --no-sync poe check`
  passed formatting, lint, all 16 import contracts, type checking and
  1,939 tests with 97.58% coverage. The strict ProperDocs build and the
  staged whitespace check passed. Live source tests are scheduled
  for stages 7 and 8. The benchmark and release checks belong to later
  stages.
- The smoke runner, fixture and logs are under
  `/private/tmp/deadwax-stage4-smoke.ZKfKf1/`. The disposable Compose
  projects were removed after verification.

### 2026-12-13. Stage 5 verification

- Starting revision `41c4545`, Deadwax 0.6.0, Docker Engine 29.4.3 and
  Compose 5.1.3. Reused the CLI-only stage 4 images with the stage 5 Python
  source mounted read-only. Verified the local TRAWL 2.0.0 images against
  the stage 4 platform manifests and root filesystem layer IDs for index
  `sha256:41d1108393111dc5755238db370366bb0355a7435bd58262d0e30694173ad08b`.
- Captured both endpoints on an internal Compose network with a synthetic
  origin. The native transport tests replay the recorded redirect, 404
  and refusal fields. Additional mocks cover invalid JSON, an oversized
  envelope and page, ambiguous browser status, a deadline, an HTTP
  transport timeout, credential and method eligibility, and service
  failure. The matrix tests verify native fact attribution and HTTPX-only
  routing for API cases. No public music sources were contacted.
- The first emulated amd64 startup exceeded TRAWL's 90-second browser
  deadline. The retry allowed 180 seconds in the smoke override.
  The checked-in health configuration uses the existing interval,
  timeout and retry count.

- The final arm64 smoke used a 45-second HTTP budget after a concurrent
  run timed out during the refusal. The successful amd64 smoke used the
  15-second HTTP default. Both ran `/v1` and `/scrape` against the same
  TRAWL instance on each platform.
- Both endpoints returned the synthetic Boomkat album and text with
  Boomkat provenance. The redirect resolved to
  `http://smoke.boomkat.com:8080/products/html`. The 404 and 403 yielded
  no facts. With `/v1`, Deadwax recorded unknown origin statuses and
  reported a missing release or request failure. With `/scrape`, it
  recorded 404 as `not_found` and reported the 403 as a block. Successful
  native replies reported tier 1 HTTP and no session reuse.
- The synthetic iTunes API returned its sourced track with one HTTPX
  GET and zero remote calls, with TRAWL ready and stopped. A fresh CLI
  container read the prior journal and served both the HTTPX and native
  TRAWL cache entries with zero attempts while TRAWL was stopped.
  With the cache disabled, both remote clients reported `ConnectError`.
  After restart both returned the expected synthetic fact again.

| Platform | Endpoint | HTML (ms) | Redirect (ms) | 404 (ms) | 403 (ms) |
| --- | --- | ---: | ---: | ---: | ---: |
| Linux arm64 | `/v1` | 1537 | 254 | 259 | 5674 |
| Linux arm64 | `/scrape` | 187 | 500 | 193 | 20624 |
| Linux amd64 | `/v1` | 2545 | 1563 | 2685 | 15687 |
| Linux amd64 | `/scrape` | 1903 | 805 | 581 | 12354 |

- These are individual Deadwax request durations. The native journal
  also records the service's reported total and per-tier timings.
  The runners `fast.sh` and `fast.py`, service logs and JSONL results
  are in `/private/tmp/deadwax-stage5/`. The smoke projects and their
  disposable state volumes were removed.
- `docker compose config --quiet` passed for the base file and with
  `compose.dev.yaml`. The base uses `trawl` and
  `http://trawl:8191/scrape`. The Sources guide documents the two
  stage 4 settings for rollback with the same project state.
- With a temporary uv cache, `uv run --offline --no-sync poe check`
  passed formatting, lint, all 16 import contracts, type checking and
  1,952 tests with 97.57% coverage. The strict ProperDocs build,
  staged whitespace check and
  `lookup-matrix --check --trawl-url http://trawl:8191/scrape` passed.
  The offline corpus lists 33 adapters, 108 scenarios and 35
  unavailable operations. Live source checks and benchmarking belong
  to later stages.

### 2026-12-13. Stage 6 verification

- Starting revision `0da67c6`, Deadwax 0.6.0, Docker Engine 29.4.3,
  Docker Desktop on macOS arm64, Linux cgroup v2, 10 VM CPUs and
  7.75 GiB of VM memory. TRAWL used 4 CPUs, 2 GiB of RAM and no swap,
  with the in-memory session cache, one warm browser and a 180-second
  browser launch deadline. The probe and synthetic origin ran natively
  on arm64 with Python 3.14.11 for both targets. Linux amd64 TRAWL ran
  under Docker Desktop emulation.
- Both loaded TRAWL 2.0.0 images matched the verified root filesystem
  layer IDs of their manifests in the pinned index
  `sha256:41d1108393111dc5755238db370366bb0355a7435bd58262d0e30694173ad08b`.
  The arm64 manifest was
  `sha256:b063b7d4c008cbbc6606dcb124a6c3d4ab17450b8c220a37b34159b54cc6f386`.
  The amd64 manifest was
  `sha256:b8e63a34a6c726866c76a0475c66b8c3ee0e78286195f9af83054c2f8ad7d3e9`.
  The runner used preloaded images and an internal Docker network with
  zero published ports. The fixed GeoIP input used the local database.
  The origin accepted only the fixed HTML and iTunes fixture routes.
- Run the benchmark from the checkout with the pinned local TRAWL images
  and a locally built Deadwax CLI image. Each run creates a fresh TRAWL
  container for each endpoint and removes its containers and network.
  The output directory must be new.

  ```bash
  scripts/benchmark_trawl.sh arm64 deadwax-stage4-trawl:arm64 deadwax:stage4-smoke-arm64 /tmp/trawl-arm64
  scripts/benchmark_trawl.sh amd64 deadwax-stage4-trawl:amd64 deadwax:stage4-smoke-arm64 /tmp/trawl-amd64
  ```

- The client polled `/health` every 250 ms and sent the first HTML POST
  immediately after `status=ok`. Container start comes from Docker's
  `StartedAt`. Browser launch comes from TRAWL's `launchMs` log and falls
  within the start-to-health interval. The first-response column includes
  client setup and validation of the origin status, final URL and body.

| Platform | Endpoint | Start to health (ms) | Browser launch (ms) | Health to first response (ms) | First request (ms) | CPU through first response (s) | Peak (MiB) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Linux arm64 | `/v1` | 11107 | 8207 | 406 | 359 | 20.320 | 492.9 |
| Linux arm64 | `/scrape` | 8505 | 6408 | 802 | 781 | 15.708 | 494.4 |
| Linux amd64 | `/v1` | 22804 | 17806 | 1368 | 1335 | 41.616 | 928.4 |
| Linux amd64 | `/scrape` | 20195 | 15458 | 737 | 690 | 36.139 | 827.4 |

- Each endpoint then served two sequential series of 30 requests and
  a separate series of 30 requests in pairs. Median and nearest-rank
  p95 use successful client-side samples. Series wall time includes
  all requests. CPU measures deltas of TRAWL's cgroup `usage_usec`.
  Peak memory is the cgroup's lifetime high-water mark at the end of
  each phase, so later rows include earlier phases on that container.

| Platform | Endpoint | Series | Median (ms) | p95 (ms) | Wall (s) | CPU (s) | Peak (MiB) | Errors |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Linux arm64 | `/v1` | Sequential 1 | 4.7 | 8.2 | 0.26 | 0.308 | 492.9 | 0/30 |
| Linux arm64 | `/v1` | Sequential 2 | 3.9 | 20.2 | 0.49 | 0.405 | 492.9 | 0/30 |
| Linux arm64 | `/v1` | Concurrency 2 | 3.1 | 36.6 | 0.14 | 0.151 | 492.9 | 0/30 |
| Linux arm64 | `/scrape` | Sequential 1 | 4.4 | 9.0 | 0.24 | 0.356 | 494.4 | 0/30 |
| Linux arm64 | `/scrape` | Sequential 2 | 4.8 | 17.4 | 0.32 | 0.257 | 494.4 | 0/30 |
| Linux arm64 | `/scrape` | Concurrency 2 | 3.6 | 44.0 | 0.18 | 0.167 | 494.4 | 0/30 |
| Linux amd64 | `/v1` | Sequential 1 | 8.3 | 344.5 | 1.23 | 2.878 | 978.0 | 0/30 |
| Linux amd64 | `/v1` | Sequential 2 | 4.0 | 56.1 | 0.38 | 1.201 | 980.0 | 0/30 |
| Linux amd64 | `/v1` | Concurrency 2 | 4.7 | 52.3 | 0.19 | 0.330 | 980.4 | 0/30 |
| Linux amd64 | `/scrape` | Sequential 1 | 6.8 | 32.7 | 0.39 | 2.367 | 827.4 | 0/30 |
| Linux amd64 | `/scrape` | Sequential 2 | 5.8 | 46.8 | 0.33 | 0.463 | 827.4 | 0/30 |
| Linux amd64 | `/scrape` | Concurrency 2 | 5.5 | 55.0 | 0.21 | 0.435 | 827.4 | 0/30 |

- All 91 fetches per endpoint and platform used tier 1 HTTP with
  `sessionCached=false`, confirmed by TRAWL request logs for both APIs
  and by response metadata for `/scrape`. Each platform's origin logs
  counted 182 HTML GETs. The synthetic iTunes search by Apple ID
  produced its sourced track with one HTTPX GET per backend setting
  and zero TRAWL request starts, with caching and retries disabled.

| Platform | Backend endpoint | Lookup (ms) | HTTPX request (ms) | TRAWL calls |
| --- | --- | ---: | ---: | ---: |
| Linux arm64 | `/v1` | 226.4 | 59 | 0 |
| Linux arm64 | `/scrape` | 261.4 | 71 | 0 |
| Linux amd64 | `/v1` | 327.6 | 68 | 0 |
| Linux amd64 | `/scrape` | 329.4 | 164 | 0 |

- The warm browser cost appears in service startup. The HTML runs
  exercised the HTTP tier and recorded no browser session use. These
  measurements give no basis for a separate session reuse implementation
  stage. Live per-source comparisons remain in stage 8.
- Raw request samples, cgroup snapshots, startup and request logs,
  and API lookup events are in
  `/private/tmp/deadwax-stage6-final-arm64/` and
  `/private/tmp/deadwax-stage6-final-amd64/`. Live tests were skipped
  because stage 6 uses only controlled local traffic.
- With uv 0.12.24 and a temporary cache, `uv run --offline --no-sync
  poe check` passed formatting, lint, all 16 import contracts, type
  checking and 1,952 tests with 97.57% coverage. The strict ProperDocs
  build, `bash -n scripts/benchmark_trawl.sh` and staged whitespace
  check passed.

### 2026-12-13. Stage 7 verification

- Starting revision `d6d1255`, Deadwax 0.6.0. The `deadwax:local`
  image
  (`sha256:09a68078327feee750b9987b29c438c08d52fb327d14aa488ed9955979c7c3c3`)
  built from this checkout ran as a CLI-only container with Python
  3.14.11 as UID 10001 and without curl_cffi, Patchright or Nodriver.
  TRAWL was `ghcr.io/germondai/trawl:2.0.0` at
  `sha256:41d1108393111dc5755238db370366bb0355a7435bd58262d0e30694173ad08b`
  (revision `310df19`), healthy with one warm browser. The stock
  `server` mode selected `DEADWAX_HTTP__BROWSER_BACKEND=trawl` and
  `DEADWAX_HTTP__TRAWL_URL=http://trawl:8191/scrape`.
- Each source ran alone through `lookup-matrix --live --mode server
  --source SOURCE --format json` with the adapter stop rules, cache and
  retries disabled. Credentials came from a private operator TOML
  mounted through `DEADWAX_OPERATOR_CONFIG` at the ordinary settings
  path; no value is in the repository or this evidence.
- The Docker Desktop embedded resolver returned no answer for API
  hosts, so a temporary Compose override pinned the host-resolved IPv4
  addresses in `extra_hosts`. With that override the container reached
  the APIs; no repository file records the workaround. Direct requests
  to `www.wikidata.org` and `en.wikipedia.org` then returned HTTP 200.
- The MusicBrainz-dependent cases (six Wikipedia forms, all
  ListenBrainz cases, KEXP and YouTube) replayed the recorded WS/2
  fixtures from `tests/fixtures/musicbrainz/` inside the container and
  forwarded every other request live. The local route allowed only the
  target source's HTTPS method and path allowlist, spaced requests by
  at least two seconds per source, and stopped at the first refusal,
  challenge or throttle. These rows say "with recorded seed" below;
  their target API responses and facts are live.

| Adapter | Rows | Passing | Requests | Result |
| --- | ---: | ---: | --- | --- |
| Spotify | 4 | 4 | 12 HTTP 200 | Pass; track and album link URLs |
| MusicBrainz | 8 | 0 | 1 HTTP 503 | `rate_limited`; seven rows skipped |
| iTunes | 4 | 4 | 4 HTTP 200 | Pass; genre tags |
| Discogs | 7 | 2 | 28 HTTP 200 | Album rows pass; five attribution or corpus drifts |
| Last.fm | 4 | 0 | None | Held; caching requirement |
| Wikipedia | 8 | 8 | 34 HTTP 200 + 17 seed | Pass; genre, review and relation facts |
| ListenBrainz | 4 | 4 | 20 HTTP 200 + 18 seed | Pass; listen metrics |
| SecondHandSongs | 1 | 1 | 4 HTTP 200 | Pass; `Larry Beckett` credit |
| KEXP | 2 | 2 | 19 HTTP 200 + 6 seed | Pass; broadcast relations |
| YouTube | 2 | 2 | 2 HTTP 200 + 10 seed | Pass; video and playlist links |
| SoundCloud | 4 | 0 | None | Held; website API route unconfirmed |
| NTS | 1 | 0 | None | Held; API route unconfirmed |

- The run covers 40 rows and 27 passes with 124 live requests and 51
  recorded-seed exchanges. No row used a browser transport: all 175
  attempts report HTTPX, `trawl_calls` is 0 and `flaresolverr_calls` is
  0. The TRAWL container log contains no scrape request. All observed
  origins were API hosts; the run made no HTML fetch.
- MusicBrainz again returned HTTP 503 `rate_limited` on the first
  search; the source stopped and the other seven rows were
  `access_skipped`. Discogs, previously blocked, returned HTTP 200 on
  all 28 requests once the operator token was supplied. A first pass
  with an unquoted TOML value returned HTTP 401; quoting the value
  restored the credential, so the 401 was local formatting, not a
  provider refusal.
- The Discogs track row found `Alternative Rock` on master `97203`
  instead of the corpus's `21491`, so its provenance check reported
  `provenance_mismatch`; the live master does publish the expected
  style. The artist and label rows extracted their `wiki` text and
  `Warp Records Limited` relation through HTTP 200, but the matrix
  reported `transport_unconfirmed` because the adapter also fetches
  the `/releases` subresource under the same URL prefix, leaving two
  candidate exchanges for one website provenance URL. The album rows
  passed with the expected `Simon Davey` credit.
- Last.fm (4 rows) was held because its API requires caching according
  to response headers and the matrix disables cache.
  SoundCloud (4 rows, two of them fixture-only album cases) uses the
  website-facing `api-v2.soundcloud.com` route. NTS (1 row) exposes
  `www.nts.live/api/v2/`. No request was sent for these
  routes; their route-level reasons stay in the compatibility report.
- Raw rows, exchange events and stderr are under
  `/private/tmp/deadwax-stage7-live/`; the operator TOML there is mode
  600 and lies outside the repository.
- Repository checks: `uv run poe check`, the strict ProperDocs build
  and `git diff --check` passed. Live tests outside these routes were
  skipped; HTML routes belong to stage 8 and bypass to stage 9.

### 2026-12-13. Stage 8 verification

- Starting revision `74b69fc`, Deadwax 0.6.0 from the checkout, Python
  3.14.8 on macOS arm64, Docker Engine 29.4.3. TRAWL 2.0.0 ran as a
  local container from the verified arm64 image
  `sha256:5021caa7be68b3e68e4f654e6e28c74f0d1833b32e2cbedd9eddff0ceef65a7e`.
  Its root filesystem layers match the pinned index
  `sha256:41d1108393111dc5755238db370366bb0355a7435bd58262d0e30694173ad08b`
  and arm64 manifest
  `sha256:b063b7d4c008cbbc6606dcb124a6c3d4ab17450b8c220a37b34159b54cc6f386`.
  `SESSION_CACHE_DRIVER=memory` and one warm browser launched in 33.2
  seconds. The endpoint was `http://127.0.0.1:8191/scrape`, the native
  path selected by the stage 5 Compose default.
- Only Hard Wax and Soundohm ran. The commands were:

  ```bash
  uv run python scripts/probe_access.py lookup-matrix --live \
    --trawl-url http://127.0.0.1:8191/scrape \
    --source hardwax --mode server --mode remote-html --format json \
    --json /private/tmp/deadwax-stage8-live/hardwax-final.json
  uv run python scripts/probe_access.py lookup-matrix --live \
    --trawl-url http://127.0.0.1:8191/scrape \
    --source soundohm --mode server --mode remote-html --format json \
    --json /private/tmp/deadwax-stage8-live/soundohm-final.json
  ```

  The matrix disabled cache and retries, sent the corpus's public GETs
  without credentials, custom headers, bodies or source proxy routes,
  and kept its source stop rules. No refusal, challenge or throttle
  occurred. Every successful `/scrape` reply came from Tier 1 with
  `sessionCached=false`; no browser subresource load or challenge solve
  took place.
- The final runs produced 10 passing rows. `server` made eight HTML GETs
  through HTTPX and zero TRAWL calls. `remote-html` made three product
  GETs through TRAWL and left Hard Wax's two feed calls on HTTPX.

  | Adapter | Search rows (two modes) | Direct rows (two modes) | Expected fact | Provenance |
  | --- | ---: | ---: | --- | --- |
  | Hard Wax | 4 | 2 | Shop publication `Hard Wax`; release relation `Untrue` | [Product card](https://hardwax.com/55357/burial/untrue/) |
  | Soundohm | 2 | 2 | Genre `Electronic` | [Product card](https://www.soundohm.com/product/untrue) |

  All rows matched identity, fact and provenance, with origin HTTP 200
  and the requested final URL. Search and direct cases report the same
  totals per mode in the compatibility report.
- TRAWL logged 20 scrape starts across the session: 19 Tier 1 successes
  and one failure. The first combined invocation met three transient
  timeouts. Hard Wax's feed stayed on HTTPX and took 5.0 then 6.4
  seconds in `remote-html`; Soundohm's search timed out at TRAWL Tier 1
  after 10.1 seconds, then at Tier 3 after 2.6 seconds with no page.
  Repeating the three cases individually after the source rate limit
  passed all of them at Tier 1. No source returned a refusal, challenge
  or HTTP 429, so the retries record latency variation rather than an
  access obstacle. TRAWL's targets were only the three corpus URLs.
- One direct case per shop ran three times in each mode with cache and
  retries disabled.

  | Source | Mode | Runs (ms) | Median (ms) |
  | --- | --- | --- | ---: |
  | Hard Wax | `server` | 2055, 1365, 1991 | 1991 |
  | Hard Wax | `remote-html` | 942, 618, 1958 | 942 |
  | Soundohm | `server` | 1975, 1099, 701 | 1099 |
  | Soundohm | `remote-html` | 1680, 1059, 3811 | 1680 |

- The other 19 HTML adapters were held without an outbound request.
  Their corpus routes need a POST that the native transport cannot
  send, or stay held for stage 9. The
  [compatibility report](../flaresolverr-compatibility.md#live-html-routes-through-trawl-2026-12-13)
  lists each adapter's obstacle and its stage 9 entry. Bandcamp's nine
  cases stay held for stage 9. Phonica
  search, Resident Advisor GraphQL, WFMU search and 1001Tracklists
  search need an HTTPX POST path; the remaining routes are public GETs
  for stage 9.
- Raw matrix JSON, Markdown summaries, per-run latency files and stderr
  are under `/private/tmp/deadwax-stage8-live/`. The local TRAWL
  container was removed after the run.
- `uv run poe check`, the strict ProperDocs build and `git diff --check`
  passed. Live tests outside the two confirmed shops were skipped;
  block bypass belongs to stage 9.

### 2026-12-13. Stage 9 plan revision

- Expanded stage 9 from a single live-attempt pass into a transport,
  deployment, matrix and parser programme. The operator confirmed three
  decisions: TRAWL carries HTML only while API routes stay on HTTPX; the
  ladder ends at the local browsers, with a per-source report to the
  operator before any paid solver, proxy or partner API is used; and
  the corpus may change inside the stage by removing `live_skip` guards,
  replacing synthetic witnesses and restating expected facts from
  observed pages.
- Added the per-source TRAWL POST policy, shared sessions and challenge
  classification, the service settings for challenge-heavy shops,
  `MatrixMode.TRAWL`, the 19-row route table, the parser-repair path and
  the literal acceptance of 19/19 HTML adapters through TRAWL and 33/33
  adapters with a live fact.
- `uv run --offline --no-sync --group docs properdocs build --strict`
  and `git diff --check` passed. No code changed, so the test suite was
  not rerun.

### 2026-12-13. Stage 9.1 verification

- Added the native transport contract without a live TRAWL request:
  `Request` carries `body_encoding`, and `TrawlFetcher` sends the
  request method, body, allowed headers, tier cap, `skipHttp`, both
  selectors and the derived session. The service call now requests
  `blockedEvidence` and `redirectChain`, and the reply's `tier`,
  `sessionCached`, `statusCode`, `blockedEvidence` and `redirectChain`
  reach `http.trawl` and `http.request.remote`.
- The native 2.0.0 field is `body` with `bodyEncoding: "base64"`, not
  the plan's `postData`: `postData` belongs to the
  FlareSolverr-compatible `/v1` adapter, which maps it to `body`
  ([request types](https://github.com/germondai/trawl/blob/v2.0.0/packages/types/src/api.ts),
  [native validation](https://github.com/germondai/trawl/blob/v2.0.0/apps/api/src/validation.ts)).
  Deadwax sends the native names; this plan's field list is corrected
  by this entry.
- A policy session is created once with `POST /sessions` and its derived
  ID `deadwax-<source>-<policy session>`; an existing ID (HTTP 409) is a
  reuse, and an expired or replaced session (HTTP 404 or 410) is
  recreated once ([browser sessions](https://github.com/germondai/trawl/blob/v2.0.0/packages/tiers/src/browserSessions.ts),
  [session use](https://github.com/germondai/trawl/blob/v2.0.0/packages/tiers/src/orchestrator.ts)).
  Native sessions always use a browser and require `max_tier` 3 or 4,
  which the policy validator enforces.
- `Ladder._remote_skip` now checks each remote step separately: bare
  public GETs still pass for both remote services, while TRAWL additionally
  accepts the policy's exact method with a body, a host in its allowlist,
  a `content-type` header for that body, a matching body encoding, and
  request headers within its allowlist. Cookies, authorization, URL
  userinfo, secret query parameters, fragments, non-HTTP schemes and a
  source proxy route are still refused. FlareSolverr keeps the bare-GET
  contract.
- A blocked or challenged reply now returns a classified `Response`
  with the TRAWL reason mapped to Deadwax's challenge names, so the
  ladder records the tier, challenge and whether a later step changed
  the answer. A challenge wall is no longer flattened into an ordinary
  transport failure.
- `scripts/lookup_matrix.py` carries the remote diagnostics into every
  `Attempt`: tier, served session and reuse, challenge, blocked-evidence
  flag and sanitized redirect origins. A blocked native reply reports
  the known origin status from `blockedEvidence.statusCode`.
- Tests cover a POST with body and headers, a base64 body, header,
  method, host, body-encoding and credential rejection (including a
  credential in the source profile), malformed and oversized replies,
  a socket timeout, session creation, reuse and recreation, the tier cap
  and selectors, blocked-evidence classification, and the API-profile
  invariant that TRAWL is never selected. Per-source policy validation
  rejects a non-GET grant without hosts, an unknown header, a URL in the
  host list, a session below tier 3 and `skip_http` at tier 1.
- `.env.example` documents every nested TRAWL setting (297 variables);
  `docs/sources.md` and `docs/runs.md` describe the policy and the new
  trace fields.
- `uv run poe check` passed: Ruff, import contracts, mypy and 1972
  offline tests at 97.42% branch coverage. `uv run --group docs
  properdocs build --strict` and `git diff --check` passed. No live
  TRAWL request was made in this stage; the service and the live matrix
  remain stages 9.2–9.7.

### 2026-12-13. Stage 9.2 verification

- Starting revision `1053215`, Deadwax 0.6.0, macOS arm64, Docker Engine
  29.4.3 and Compose 5.1.3. The implementation changed only
  `compose.yaml` and `docs/sources.md`; this evidence is the third change.
  No Deadwax `DEADWAX_*` setting, command or code changed, and the native
  endpoint stays `http://trawl:8191/scrape`.
- The smoke reused the locally loaded TRAWL 2.0.0 arm64 image
  `deadwax-stage4-trawl:arm64` (`sha256:5021caa7be68b3e68e4f654e6e28c74f0d1833b32e2cbedd9eddff0ceef65a7e`),
  the same image whose root filesystem layers matched the pinned arm64
  manifest
  `sha256:b063b7d4c008cbbc6606dcb124a6c3d4ab17450b8c220a37b34159b54cc6f386`
  in stage 8. The amd64 image `deadwax-stage4-trawl:amd64`
  (`sha256:e270cc032060e5d75848343017c071f4e45211d07ed34426a2e49ecf76b1f034`)
  was available but not run; stages 4 and 6 already exercised that
  platform.
- Checked every name against the image source before use.
  `/app/apps/api/src/config.ts` defines `BROWSER_POOL_SIZE`,
  `BROWSER_HEADFUL_POOL_SIZE`, `BROWSER_VIRTUAL_DISPLAY`,
  `BROWSER_LAUNCH_TIMEOUT_MS`, `SCRAPE_MAX_TIMEOUT_MS`,
  `BROWSER_RECYCLE_AFTER_CONTEXTS` and `SESSION_CACHE_DRIVER`.
  `/app/packages/tiers/src/utils/tier1Transport.ts` defines
  `TIER1_TRANSPORT` with the `bun` and `wreq` values.
  `/app/packages/config/src/catalog.ts` gives the recycle setting its
  default of 8. `/app/apps/api/src/runtimeMemory.ts` sizes the memory
  recommendation at `(1 + pool + headful pool) × 512 MiB`.
- Compose now sets `SESSION_CACHE_DRIVER=memory`, `BROWSER_POOL_SIZE=2`,
  `BROWSER_HEADFUL_POOL_SIZE=1`, `BROWSER_VIRTUAL_DISPLAY=true`,
  `BROWSER_LAUNCH_TIMEOUT_MS=180000`, `SCRAPE_MAX_TIMEOUT_MS=120000`,
  `BROWSER_RECYCLE_AFTER_CONTEXTS=8`, `TIER1_TRANSPORT=wreq`,
  `shm_size: 1g` and `mem_limit: 3g`. The recycle value pins the image
  default: it bounds browser memory and stale challenge state without
  relaunching during the first requests of a challenge-heavy run. The
  3 GiB limit is the image's 2 GiB recommendation plus room for the two
  virtual displays and the headful browser.
- The 90-second health start period did not cover the slowest observed
  first healthy reply. With the final settings the first `/health` 200
  arrived 132.24 seconds after the container started: `server.start` came
  38.77 seconds after start, browser 1 reported `launchMs=92482`, and
  Compose marked the service healthy at its next 30-second check. An
  earlier run with the same service settings reached `/health` at about
  98 seconds and all three browsers at 327 seconds, so Compose reached
  `healthy` through its retries in both cases. The start period is now
  210 seconds, the 180-second launch deadline plus one check interval, so
  a successful first launch that approaches the deadline is not counted
  as a failure.
- Readiness comes from the first live regular browser; the second regular
  browser and the headful browser finish warming after it. In the final
  run browser 2 took 51113 ms, the headful browser 26782 ms, and
  `server.ready` arrived 209.32 seconds after container start.
- A first cold attempt on the internal network exceeded the 180-second
  browser launch deadline and exited before health; the local origin
  stayed up. After the image and browser caches were warm, the final smoke
  and an earlier full run completed. The launch deadline stays at the
  plan's value; the 210-second start period gives a slow first launch the
  deadline plus one check interval before failures count.
- The controlled smoke used disposable project `deadwax-stage92`, an
  internal network, no published ports and no third-party source. A local
  Python origin served the only routes, and `BROWSER_GEOIP_IP=8.8.8.8`
  supplied the pinned startup GeoIP input as in stage 4. The commands
  were:

  ```sh
  DEADWAX_IMAGE_TAG=v0.6.0 docker compose --env-file /dev/null \
    -f compose.yaml config --quiet
  DEADWAX_IMAGE_TAG=v0.6.0 VERSION="$(uv version --short)" \
    REVISION="$(git rev-parse HEAD)" docker compose --env-file /dev/null \
    -f compose.yaml -f compose.dev.yaml config --quiet
  docker compose -p deadwax-stage92 -f compose.yaml \
    -f <smoke>/smoke.yaml --env-file /dev/null up -d --no-deps \
    trawl smoke-origin
  docker exec deadwax-stage92-trawl-1 curl -sf \
    http://127.0.0.1:8191/health
  docker exec deadwax-stage92-trawl-1 curl -sS -X POST \
    http://127.0.0.1:8191/scrape -H 'content-type: application/json' \
    --data '<body below>'
  docker compose -p deadwax-stage92 -f compose.yaml \
    -f <smoke>/smoke.yaml --env-file /dev/null up -d --wait trawl
  ```

  Both `config --quiet` commands exited 0. The `--data` body carried
  `{"url":"http://smoke-origin:8080/products/html","maxTimeout":30000,
  "solveEmbeddedCaptchas":false,"blockedEvidence":true,
  "redirectChain":true}`. `up -d --wait` reported `Healthy`.
- The health reply reported `status=ok`, the memory cache connected,
  `pool.total=2`, `pool.live=1`, `memory.limitBytes=3221225472`,
  `recommendedLimitBytes=2147483648`, `underProvisioned=false` and no OOM
  events. `docker stats` at full pool showed 818 MiB of the 3 GiB limit.
- `POST /scrape` returned HTTP 200 with `statusCode=200`, `tier=1`,
  `sessionCached=false`, no error and the controlled page (231 bytes
  containing `Controlled album`). TRAWL logged tier 1 `success` at
  `durationMs=735` and `request.success` at `totalMs=1008`, so the
  `wreq` transport served the GET. The local origin was the only server
  contacted.
- The built-in CAPTCHA solvers stay enabled at the service level; no
  `CAPTCHA_SOLVER` or `TWOCAPTCHA_API_KEY` is in Compose. `docs/sources.md`
  documents the operator path through the service environment and an
  untracked override. The native request body still sends
  `solveEmbeddedCaptchas: false`, unchanged from stage 9.1. The controlled
  origin served no CAPTCHA, so no solver ran.
- `uv run poe check` passed Ruff format and lint, all 16 import contracts,
  mypy over 328 files, and 1972 offline tests at 97.42% branch coverage.
  `uv run --group docs properdocs build --strict` and `git diff --check`
  passed.
- Skipped: the Linux amd64 smoke (the requested run used arm64; stages 4
  and 6 exercised the amd64 image at this digest), a browser-tier
  challenge and the external CAPTCHA solver (the controlled origin has no
  challenge and no key was added), and live sources (stages 9.3–9.7).
  `SCRAPE_MAX_TIMEOUT_MS` and `BROWSER_RECYCLE_AFTER_CONTEXTS` were
  accepted at startup and checked in the process environment; the smoke
  request sent `maxTimeout=30000` and did not reach eight challenge
  contexts.
- The smoke files and logs are under
  `/private/var/folders/my/mym_x4cx6xv37hh2_x3lr3d80000gn/T/opencode/deadwax-stage9.2-smoke/`.
  The disposable Compose project and its volume were removed.

### 2026-12-13. Stage 9.3 verification

- Starting revision `8138676`, Deadwax 0.6.0, Python 3.14.8 and uv
  0.12.24 on macOS arm64. `scripts/lookup_matrix.py` gained
  `MatrixMode.TRAWL`: it selects `http.browser_backend=trawl` and the
  existing `http.trawl_url`, sets the HTML transport to
  `Escalation.TRAWL` for every source and keeps API requests on HTTPX.
  The mode disables the cache, retries and concurrent adapters, and
  leaves the source stop rules in place. The `server` and `remote-html`
  modes keep their configured backend and FlareSolverr protocol.
  `docs/sources.md` documents the fourth mode.
- `--force-live` lets a corpus case with `live_skip` run, including the
  Rate Your Music, WhoSampled, Beatport and Press Reviews cases. It
  requires `--live` and otherwise exits 2 with
  `--force-live requires --live`. It does not bypass a missing
  credential, a halted source, an unavailable seed or any other stop
  rule; those cases still report `missing_key`, `access_skipped`,
  `seed_unavailable` or the observed rule result.
- A paced live matrix runs one source at a time in first-appearance
  order. It waits at least 2 seconds before the next scenario lookup of
  the same source and sleeps 30 seconds after a refusal, challenge or
  rate-limit stop before continuing. Thirty seconds is well above the
  per-source interval and the source rate limits, lets a throttle or
  challenge state settle, and does not stall a 33-source run for
  minutes. The CLI passes `asyncio.sleep`; tests inject a fake clock and
  sleep and wait no real time.
- Every `Attempt` reports its method, tier, final URL, origin status,
  `session`, `session_reused`, `challenge` and responding transport.
  JSON serialization carries all fields, and the Markdown report now
  adds one Attempts row per exchange next to the scenario summary.
  Tests cover TRAWL HTML routing, the API-only HTTPX invariant,
  `--force-live` behavior, source grouping and order, spacing, the
  cooldown and the Markdown/JSON attempt fields.
- `uv run poe check` passed Ruff format and lint, all 16 import
  contracts, mypy over 328 files, and 1,982 offline tests at 97.42%
  branch coverage. `uv run --group docs properdocs build --strict` and
  `git diff --check` passed.
- `uv run python scripts/probe_access.py lookup-matrix --check` found 33
  adapters, 108 scenarios and 35 unavailable operations, and ran zero
  cases. The same check with `--trawl-url http://trawl:8191/scrape`
  passed. `lookup-matrix --force-live --check` exited 2 with the
  required `--live` message.
- Skipped: all live third-party sources, TRAWL requests and live matrix
  rows, which belong to stages 9.4 and 9.6. No public music source was
  contacted.

### 2026-12-13. Stage 9.4 verification

- Starting revision `9f4eeaa`, Deadwax 0.6.0, Python 3.14.8 and uv
  0.12.24 on macOS arm64. This entry is offline only: no public music
  source and no TRAWL request was made, and stages 9.5–9.7 were not
  started. The stage 9 main status stays planned.
- Added explicit `TrawlPolicy` defaults to the 19 HTML settings classes
  in `src/deadwax/sources/config.py`. The four POST routes are Phonica's
  form search (`content-type` and `x-requested-with`, hosts
  `.phonicarecords.com`, session `search`), Resident Advisor's GraphQL
  JSON (`ra.co`, session `search`), WFMU's form search (`wfmu.org`,
  session `search`) and 1001Tracklists' form search
  (`.1001tracklists.com`, session `search`). All four derive one
  `deadwax-<source>-search` session for the detail hop. Bandcamp keeps
  its autocomplete POST on HTTPX and has no TRAWL POST grant. Genius
  keeps its token on the HTTPX API client and reads song HTML through
  the unauthorized page client.
- Corrected the plan's tier semantics from the pinned 2.0.0 source:
  `packages/tiers/src/orchestrator.ts` runs tier 1 as HTTP, tier 2 as a
  cached-session browser, tier 3 as a fresh browser and tier 4 as
  residential-proxy escalation. A headful browser is selected inside
  the browser tiers on DataDome, not by a tier. Every checked-in policy
  therefore caps at `max_tier=3`; tier 4 needs a residential proxy and
  remains an operator decision. The table's "4 headful cap" is
  corrected by this entry.
- The same source makes `waitForSelector` a `captureResponses` settle
  option, not a page wait. Odesli and Bleep use
  `contentWaitForSelector`; Odesli waits for `#__next` and Bleep for
  `.product-page.release, .track-list`, both present in the recorded
  pages. The other 17 policies add only their tier cap, `skip_http`, a
  session or the exact POST grant. Beatport's `__NEXT_DATA__` parser was
  already covered by `page_props` and the six recorded pages; no parser
  change was needed. The checked-in pages do not witness refreshed Juno
  selectors, so that row records `needs_live_fixture`.
- Corpus changes: the Bleep search witness now uses the recorded
  `https://bleep.com/release/288787-burial-untrue` page instead of the
  bare release prefix, and Beatport's four fixture-only reasons name the
  partner API route. Press Reviews reasons
  record the implemented route and the missing seed; the Quietus witness
  stays synthetic because no real Quietus review link is recorded. No
  `live_skip` was removed: each remaining entry records a real
  forced-fallback or missing-fixture limitation, not a transport that
  stage 9.4 implemented.
- Added offline tests for every policy shape, the four POST bodies,
  headers, host allowlists and derived sessions through a mock TRAWL
  transport, header and credential rejection, the tier cap and selectors,
  Bandcamp's HTTPX/TRAWL split, Deezer's forced HTML fallback and
  Genius's token-free page request. Existing transport tests that
  expected no policy now state `no_policy=True` explicitly.
- `uv run poe check` passed Ruff format and lint, all 16 import
  contracts, mypy over 328 files, and 2,001 offline tests at 97.45%
  branch coverage. `uv run --group docs properdocs build --strict` and
  `git diff --check` passed. `uv run python scripts/probe_access.py
  lookup-matrix --check` and the same check with
  `--trawl-url http://trawl:8191/scrape` both passed: 33 adapters,
  108 scenarios, 35 unavailable operations and zero cases run.
- The [compatibility report](../flaresolverr-compatibility.md#stage-94-routes-and-adapters-2026-12-13)
  records the 19-adapter disposition and the stage 7 holds. Live source
  requests, TRAWL calls, stage 9.5 parser repair, stage 9.6 escalation
  and stage 9.7 acceptance were skipped.

### 2026-12-14. Stage 9.5 and 9.6 verification

- Starting revision `ec897bd`, then `c148f7e`, `ca9d3c4` and `d69d7f0`,
  Deadwax 0.6.0, Python 3.14.8 on macOS arm64. TRAWL 2.0.0 ran as a local
  container from the verified arm64 image
  (`sha256:5021caa7be68b3e68e4f654e6e28c74f0d1833b32e2cbedd9eddff0ceef65a7`)
  with the stage 9.2 settings. The matrix ran every source alone in
  `--mode trawl` against `http://127.0.0.1:8191/scrape`; browser-tier
  scenarios raised the client budget to a 130-second HTTP timeout and
  150-second source timeouts, because the 15-second default leaves the
  service a 13-second budget while a challenge-page tier 3 fetch needs
  35-90 seconds. The operator's decisions of 2026-12-14 were applied:
  stop after tier 3 without local Patchright or Nodriver, report Beatport
  with evidence on failure, direct Press Reviews links, a one-off
  cache-enabled Last.fm check, live SoundCloud and NTS attempts, and
  credentials from the untracked `.env`.
- Parser and fact repairs: Discogs exchange attribution by the longest
  declared request plus the restated master `97203`
  (`c148f7e`); the Bleep search witness restated from the captured live
  page (`ca9d3c4`); Beatport's live `genres` rename and folded remixer
  credit with a sanitized live fixture; Juno's tier-1 policy after the
  live product page proved server-rendered (`d69d7f0`); real Press Reviews
  witness URLs; and the NTS multi-exchange producer attribution. Each
  repair carries a fixture-backed unit test.
- Live facts through TRAWL now exist for sixteen of the nineteen HTML
  adapters (Hard Wax, Soundohm, Bandcamp, Beatport, Juno, Forced Exposure,
  Bleep, Phonica, Boomkat, Norman, Genius, AllMusic, Album of the Year,
  Resident Advisor, WFMU and WhoSampled; Deezer's live fact is its API row
  with the HTML fallback a fixture case by design). Blocked routes with
  per-tier evidence: Rate Your Music (Sonemic 403 at tier 3), Phonica's
  search POST (Sucuri 403), 1001Tracklists track pages (206 shell to fresh
  contexts), Boomkat and Juno search (JS storefronts above the service's
  30-second goto cap), Odesli (song.link SSR `error 429`), The Wire
  (hCaptcha shell) and Beatport's album-search hop (warm-session 304).
  Press Reviews' publisher pages parse live through tier 1, but live
  MusicBrainz carries none of the corpus review links, and its API answers
  HTTP 503 on the first matrix request for the third consecutive day.
- Stage 7 holds: SoundCloud's two track rows and NTS's row pass live;
  Discogs passes six of seven rows; MusicBrainz stays throttled; Last.fm
  answers HTTP 403 error 33 `Pro Required`, so the provider paywall is the
  recorded blocker and the one-off cache-enabled check could not run.
- The [compatibility report](../flaresolverr-compatibility.md#stage-95-and-96-live-verification-2026-12-14)
  carries the per-adapter table, the blocker table for the operator's four
  options, and the raw report paths under
  `/private/var/folders/my/mym_x4cx6xv37hh2_x3lr3d80000gn/T/opencode/deadwax-stage9-live/`.
  `uv run poe check`, the strict ProperDocs build and `git diff --check`
  passed with each repair; the final run after the evidence entries is
  recorded below.

### 2026-12-14. Operator decisions and follow-up repairs

- The operator decided the blocked routes: Rate Your Music, the Phonica
  search POST and The Wire stay open blockers; Last.fm stays supported for
  a Pro subscription the operator does not hold; 1001Tracklists retries on
  a matured session; Boomkat, Juno, Odesli, Beatport and MusicBrainz were
  investigated further.
- Odesli is fixed (`d2e47ef`): song.link's SSR needs no JavaScript for an
  ordinary client (the 429 answered TRAWL's tier-1 wreq fingerprint only),
  and the embedded-URL path form now redirects tracks to `/not-found`, so
  the adapter requests the canonical `song.link/s/<id>` and
  `album.link/s/<id>` pages. Both direct corpus rows passed live through
  plain HTTPX with the Deezer link facts.
- 1001Tracklists gained the reproducible clearance recipe (`f62f161`): a
  compound `contentWaitForSelector` that no 206 shell matches, and a source
  timeout covering the browser-tier hop. The live track capture parses to
  the candidate, set links and the `Eric Hamilton` relation; the matrix row
  waits for the site's challenge state to cool, per the no-hammering rule.
- Boomkat and Juno search pages die on TRAWL 2.0.0's hard-coded 30-second
  `goto` cap (`no-response` for Boomkat, `goto: Timeout` for Juno); raising
  it means patching the service and revalidating the digest. MusicBrainz
  answers HTTP 503 to any sustained flow from this egress while single
  spaced requests pass, for the third day; the honest blocker is the
  egress's rolling budget. The [compatibility
  report](../flaresolverr-compatibility.md#operator-decisions-and-follow-up-repairs-2026-12-14)
  carries the details.
- After the repairs, sixteen of the nineteen HTML adapters hold live
  facts - fourteen through TRAWL page fetches, Deezer through its API row,
  and Odesli through its server-rendered page on HTTPX; Press Reviews
  awaits MB-linked witnesses, Rate Your Music carries the operator's
  blocker decision, and the two 1001Tracklists rows await the cool-down
  retry. The operator closed the Boomkat and Juno search routes as
  blockers after the full-budget tier-2 experiment showed the goto cap is
  not the binding constraint. `uv run poe check` passed 2007 tests at
  97.46% coverage, and the strict ProperDocs build passed.

### 2026-12-14. Odesli seeds decoupled from MusicBrainz

- Odesli's lookup consumes a streaming URL that any seed adapter can
  supply; the corpus pinned MusicBrainz only for its recorded seed. The
  track-search row now seeds through Spotify, matching the album row, and
  both search rows passed live through plain HTTPX with their Deezer link
  facts. All four Odesli rows hold live facts with zero MusicBrainz
  involvement. The [compatibility
  report](../flaresolverr-compatibility.md#odesli-seeds-decoupled-from-musicbrainz-2026-12-14)
  records the run. The offline corpus check still validates 33 adapters,
  108 scenarios and 35 unavailable operations.

### 2026-12-14. Stage 9.8. Press Reviews search decoupled from MusicBrainz

- Variant B per the operator decision: the adapter now searches the
  publication sites itself instead of waiting for a MusicBrainz-supplied
  review link. Recon on 2026-12-14: Pitchfork's `/search/?q=` page is
  server-rendered (TRAWL tier 1 answers the result rows, 2-4 s), so the
  anticipated `skip_http`/compound-wait-selector trap never arose and the
  policy stays `TrawlPolicy(max_tier=3)`; The Quietus' `/?s=` shell is an
  Algolia app that never initialized in the browser tier, and the pinned
  TRAWL returns the unrendered shell as a success (10-second visible-wait
  cap), so the search rides the publication's own Algolia backend through
  the plain-HTTP API client. The Wire is excluded by the hCaptcha blocker.
- Robots audit recorded per publication: both sites disallow their search
  paths to `*`; the operator's decision proceeds for a single-record tool
  at 0.5 rps, and the Quietus' Algolia host is outside its robots scope.
- Live matrix (`--mode trawl`): the pitchfork and quietus album rows pass
  (search GET and review GET on tier 1; the Quietus search POST on HTTPX;
  facts provenance the review pages), the wire row stays the operator's
  open blocker, and the offline check still validates 33 adapters, 108
  scenarios and 35 unavailable operations. The Quietus row's identity was
  restated from the observed live dossier ("Tunes, 2011 to 2019", the
  Quietus headline read last), and both rows dropped
  `include = ["musicbrainz"]` and their `live_skip` guards.
- MusicBrainz is no longer on Press Reviews' path: the linked route stays
  primary when an earlier pass supplies a supported link, and the search
  is the fallback. Fixtures recorded from the live captures (Pitchfork
  search page via `scripts/saved_pages.py`, Quietus search feed JSON),
  adapter/parser/config tests included; `uv run poe check` passes 2016
  tests at 97.45% coverage, the strict docs build passes, and
  `git diff --check` is clean. Evidence and raw captures:
  `docs/flaresolverr-compatibility.md` "Press Reviews search decoupled
  from MusicBrainz, 2026-12-14" and
  `/private/var/.../T/opencode/deadwax-stage9-live/9.8-*`.

### 2026-12-14. Odesli fallback seed verified through Deezer

- The operator confirmed the hard-coded seed order (`_SEED_SERVICES`) and
  declined a configurable setting; no code changed for either point. The
  missing piece was live coverage of the fallback branch: every corpus row
  seeded through Spotify, so the quoted-URL request form other services use
  was never exercised live.
- The new corpus row `odesli-track-search-deezer` seeds through Deezer's
  keyless API. Live observation: the quoted request redirects to the
  deezer-keyed page `https://song.link/d/138539973`, and the row passed live
  through HTTPX with its request check attributed. Both Odesli seed branches
  now carry live evidence; the offline corpus check lists 109 scenarios. The
  [compatibility
  report](../flaresolverr-compatibility.md#odesli-fallback-seed-verified-through-deezer-2026-12-14)
  records the run.

### 2026-12-14. Stage 9.7 acceptance

- Starting revision `2376035`, Deadwax 0.6.0, Python 3.14.8 on macOS arm64.
  TRAWL 2.0.0 ran as the local container `deadwax-stage9-trawl` from the
  verified arm64 image
  (`sha256:5021caa7be68b3e68e4f654e6e28c74f0d1833b32e2cbedd9eddff0ceef65a7e`)
  with the stage 9.2 settings against `http://127.0.0.1:8191/scrape`.
- The operator's two remaining decisions were taken before the acceptance:
  1001Tracklists closes as an open blocker with its proven recipe recorded
  (the matured-session retry was executed first, below), and the acceptance
  commit takes the distinct subject `test(sources): accept TRAWL block
  bypass for the source registry` because `dccdd52` already used the pinned
  9.7 subject for the 9.5/9.6 record.
- The authorized 1001Tracklists retry ran at 03:36 UTC, the third window of
  the day after 00:47 and 00:53, through `lookup-matrix --live --mode trawl
  --source tracklists --trawl-url http://127.0.0.1:8191/scrape` with the
  130-second client budget (`9.7-tracklists.json`). The search POST cleared
  at tier 3 (HTTP 200, 28.6 seconds, one clearance cookie, the
  `deadwax-tracklists-search` session created), but the track page's 206
  shell again exceeded the pinned service's 128-second scrape deadline
  ("Scrape deadline exceeded" at 137 seconds), and the deadline cleanup
  destroyed the session before the direct row could reuse it ("Session not
  found; create a new session"; browser 0's session-context cleanup timed
  out). Both rows timed out; per the no-hammering rule no further attempt
  was made, and the operator recorded the open blocker.
- The operator's quieter-window MusicBrainz option ran at 03:38 UTC
  (`9.7-musicbrainz.json`): the WS/2 search and recording entity exchanges
  answered HTTP 200 and the `alternative rock` fact was confirmed on the
  live recording page with identity and parse passing; the third exchange
  answered HTTP 503 and the source stopped, leaving the seven other rows
  blocked by the egress rolling budget. The run configured no TRAWL
  endpoint at all, so the API-only invariant is proven in its strongest
  form: zero TRAWL calls with no endpoint to call.
- The Discogs track-search row reran at 03:41 UTC (`9.7-discogs-track.json`)
  after the `masters/97203/versions` declaration completed the exchange
  attribution: all exchanges HTTP 200 through the operator token, the
  `Alternative Rock` fact confirmed on the live master, 7.6 seconds, zero
  TRAWL calls. Discogs is now seven of seven rows live.
- The [acceptance
  table](../flaresolverr-compatibility.md#stage-97-acceptance-2026-12-14)
  gives one row per adapter with its transport, method, tier, the final
  URL that produced the live fact and the remaining obstacle, and splits
  the challenges TRAWL resolves, the challenges it does not resolve and
  the unreachable routes. Search and direct-open stay separate where the
  adapter supports both. 31 of 33 adapters hold a live fact (30 through
  passing matrix rows, 1001Tracklists through its live capture that parses
  end to end); Rate Your Music and Last.fm carry the operator's
  open-blocker decisions.
- `uv run python scripts/probe_access.py lookup-matrix --check` and the
  same check with `--trawl-url http://trawl:8191/scrape` passed: 33
  adapters, 109 scenarios, 35 unavailable operations, zero cases run. The
  35 `unavailable` operations each name a real unsupported operation.
- `uv run poe check`, `uv run --group docs properdocs build --strict` and
  `git diff --check` passed. This stage changed documentation and evidence
  only; no coverage threshold, import contract or suppression moved, and
  tests stayed offline except the three live matrix invocations above.
- Skipped: the Linux amd64 live matrix (stage 9 ran arm64; the amd64 image
  was verified at the same digest in stages 4 and 6), a third-party CAPTCHA
  solver (no key configured; the controlled ladder stayed the plan's), and
  the local Patchright and Nodriver rungs (excluded by the operator's
  ladder-stop decision).

### 2026-12-14. Stage 10 implementation

- Starting revision `e2a38f7`, project version `0.6.0`, Python 3.14.8 and
  uv 0.12.24 on macOS arm64, Docker Engine 29.4.3 and Compose 5.1.3. The
  operator delegated this stage's release git operations (commits, `cz
  bump`, the tag, pushes, workflow monitoring) and declined the manual
  build-verification run: the release tag run itself verifies before its
  publishing step, and nothing publishes if a verification step fails.
- `.github/workflows/release.yml` gained an `image` job after CI and the
  wheel build (`needs: build`). It reads the project version, builds the
  verified Dockerfile from the same release revision for `linux/amd64`
  (native) and `linux/arm64` (QEMU) with `--provenance=false`, asserts
  that `deadwax --version` inside each image equals the project version,
  and runs `deadwax sources --format json` in both. Tag runs log in to
  GHCR with `GITHUB_TOKEN`, publish `ghcr.io/rwrotson/deadwax:vX.Y.Z` for
  both platforms through buildx with the Actions cache, and write the
  published index digest, version and revision to the job summary parsed
  from `docker buildx imagetools inspect`. Manual `workflow_dispatch` runs
  build and verify without logging in or publishing. The workflow keeps
  top-level `contents: read`; `packages: write` exists only in the `image`
  job.
- The four new actions are pinned to the commit SHAs of their current
  releases, all lightweight tags whose listed SHAs are the commits:
  `docker/setup-qemu-action@99012661` (v4.4.0),
  `docker/setup-buildx-action@f87e5991` (v4.4.1),
  `docker/login-action@8aa5831f` (v4.8.0) and
  `docker/build-push-action@c3c9e263` (v7.4.0).
- The wheel inside the image is the one the verified stage 1 Dockerfile
  builds from the release checkout: the job runs after the workflow's own
  wheel build at the same revision, the Dockerfile builds with its pinned
  uv 0.12.24 and `uv.lock`, it fails unless the `VERSION` build argument
  equals the installed deadwax version, and the job then asserts the image
  CLI reports the version the existing tag check validated. The image
  carries the `version` and `revision` OCI labels.
- `docs/sources.md` documents installation of the published image (the
  required `DEADWAX_IMAGE_TAG`, `docker compose pull` anonymous for the
  Deadwax and TRAWL images), readiness (on-demand `compose run` waits for
  the health check, the 210-second start period, `up -d --wait trawl` for
  batches), journal access through the same image, shutdown with the
  state volume retained, upgrade and rollback by tag with the same
  volume, and the TRAWL digest-upgrade procedure: the offline transport
  contract tests, a controlled GET through the candidate service, one
  reused recorded live result from the compatibility report, then the
  digest change with the controlled checks repeated. `README.md` states
  the container install and the image publishing in CI/CD; `docs/notes.md`
  records the job design, the scoped permission, and the first-release
  visibility and repository-link step followed by an anonymous-pull
  verification.
- Checks passed: `pre-commit run actionlint --all-files` on the edited
  workflow; `docker compose config --quiet` for the base file and with
  `compose.dev.yaml` at `DEADWAX_IMAGE_TAG=v0.7.0`;
  `UV_CACHE_DIR=.cache/uv uv run --offline --no-sync poe check` with
  formatting, lint, all 16 import contracts, mypy and 2,016 tests at
  97.45% coverage; `uv run --offline --no-sync --group docs properdocs
  build --strict` (the not-in-nav page notice for the compatibility
  report is pre-existing); `git diff --check`. The two CLI assertions the
  workflow makes were rehearsed against the local stage 7 image:
  `deadwax 0.6.0` output matched and `sources --format json` exited 0.
- The release run itself, the package visibility step and the Compose
  verification with the pulled image are recorded below.

### 2026-12-14. Stage 10 release verification

- Release commits: `94ff656` (workflow and docs), `ab17bd8` (cz bump
  0.6.0 → 0.7.0, CHANGELOG) and `c94b517` (a fix the release itself
  surfaced). The first tag run `49211738344` failed at `ci / lowest` and
  published nothing: pydantic 2.12.0, the direct floor, eagerly evaluates
  validator return annotations at class creation, so the unquoted
  self-references `-> ExpectedFact` and `-> Case` inside their own class
  bodies in `scripts/matrix_corpus.py` raised `NameError` at import —
  invisible in the locked environment because Python 3.14 defers
  annotations. Both became `-> Self`; an AST scan of every
  `model_validator`/`field_validator` annotation in `src/`, `scripts/`
  and `tests/` against the binding order found no further instance, and
  the lowest job replicated locally (`uv pip install --resolution
  lowest-direct --group dev -e ".[cli,stealth,browser]"`, then pytest)
  passed all 2,016 tests at pydantic 2.12.0 before re-tagging. The tag
  moved from the bump commit to `c94b517`; nothing had been published
  from the first attempt, so the move was safe.
- Local pre-tag artifact check: the workflow's exact build commands with
  `VERSION=0.7.0` and `REVISION=c94b517` built linux/arm64 (native) and
  linux/amd64 (emulated); both images printed `deadwax 0.7.0` and
  `sources --format json` exited 0.
- The release run `49212724237` passed every job: CI (quality, tests on
  Ubuntu and macOS, lowest, build with the wheel smoke, strict docs and
  audit), `build`, `docs` (Pages deployed) and `image` (2m5s). The image
  job built both platforms, asserted the CLI version in both, published
  and recorded the digest.
- Published `ghcr.io/rwrotson/deadwax:v0.7.0`: index
  `sha256:efd7164e312962557f78a1c79537c355b448b91363bcc6268427169a2af586c3`,
  `linux/amd64`
  `sha256:9a9b90d2292dfa29632e236d39bb594dd1c610ac7f69d590bc6b25895fdebfd7`,
  `linux/arm64`
  `sha256:ac876d1f0355132afeed8777066d67f6d11fa30d8f15fcd8ca837855e8c2952d`;
  OCI labels version `0.7.0`, revision
  `c94b517590b4b933cab9873ef93a0de0fa982ffc`, source
  `https://github.com/rwrotson/deadwax`.
- The `GITHUB_TOKEN` push from this public repository created the package
  public and linked, so the plan's owner visibility step needed no
  action; verified without signing in: a full `docker pull` under an
  empty `DOCKER_CONFIG` and the package page rendered signed-out with
  both platform digests. `docs/notes.md` now states the inherited default
  instead of the private-first instruction.
- Compose acceptance with the pulled image on both platforms (arm64
  native, amd64 under Docker Desktop QEMU), on a disposable internal
  network with the stage 9.2 GeoIP pin: anonymous `docker compose pull`
  fetched `ghcr.io/rwrotson/deadwax:v0.7.0` and the pinned TRAWL image,
  `up -d --wait trawl smoke-origin` reached healthy, and the run
  container printed `deadwax 0.7.0`. The controlled GET returned the
  album identity `Smoke Artist - Smoke Album`, the tag `Controlled
  Genre` and the shop text `controlled-shop-text` (`Boomkat`) with the
  controlled page's provenance, through the native endpoint at tier 3
  (`fetch_method=browser`), one attempt: 4.4 s on arm64 and 10.9 s on
  amd64, with `route: trawl`, tier, session and redirect chain recorded
  in the run journal. The origin 404 classified `not_found` on amd64 and
  a service retrieval failure on arm64 (no fact either way); the origin
  403 classified `blocked` (`TRAWL origin refusal (tried trawl)`) on
  both. The journal was read back through the same image (`deadwax
  runs`, `deadwax runs <id>`).
- Three harness defects were repaired during the smoke and are recorded
  for honesty: the bare `smoke-origin` host is outside Boomkat's URL
  patterns, so the first attempt inferred no kind and made no request;
  `up -d --wait trawl` alone does not start the synthetic origin, so the
  browser tier answered `NS_ERROR_UNKNOWN_HOST` for a name with no
  container behind it; and the default 15-second HTTP budget leaves the
  service 13 seconds, too little for the browser tiers under QEMU — the
  stage 9.5 budget (`DEADWAX_HTTP__TIMEOUT=130` and `--timeout 150`)
  applies to browser-tier smoke. The stage 4 command shape
  (`up -d --wait trawl smoke-origin` plus the `smoke.boomkat.com`
  network alias) is the correct one.
- No third-party source was contacted during release verification. The
  per-adapter rows are the stage 9.7 acceptance table in the
  [compatibility report](../flaresolverr-compatibility.md#stage-97-acceptance-2026-12-14):
  31 of 33 adapters hold a live fact; Rate Your Music and Last.fm stay
  the operator's open blockers and 1001Tracklists carries its recorded
  recipe. The offline corpus check from stage 9.7 stands (33 adapters,
  109 scenarios, 35 unavailable operations); no corpus row changed in
  this stage.
- The benchmark was not rerun: the stage 6 numbers for the pinned TRAWL
  image stand, and the external matrix and benchmark stay outside CI
  per the plan.
- Checks: `uv run poe check` passed on the touched tree twice (2,016
  tests at 97.45% coverage, before and after the pydantic-floor fix); the
  strict ProperDocs build, `pre-commit run actionlint --all-files`,
  `docker compose config` for the base file and the dev override, and
  `git diff --check` passed. Skipped: the live matrix on linux/amd64
  (stage 9 ran arm64; the amd64 image was verified at the same digests
  by the workflow's native runner check, the local emulated build and
  this stage's emulated compose smoke), and external matrix and
  benchmark reruns (recorded above). The smoke harness, lookups,
  timelines and journal reads are under
  `/private/var/folders/my/mym_x4cx6xv37hh2_x3lr3d80000gn/T/opencode/deadwax-stage10-release/`.

### 2026-12-14. Stage 9.9. Press reviews split into two sources

- The operator decided after stage 9.8 that the facade should become two
  independent sources: `pitchfork` and `quietus`, each with its own settings
  section, TRAWL policy, adapter package and corpus rows; `pressreviews` is
  removed (breaking: `--sources`, `DEADWAX_DEFAULT_SOURCES` - now 21 sources -
  and the corpus IDs) and The Wire is dropped entirely, its hCaptcha blocker
  no longer warranting a parser.
- Each source reads the review links earlier passes found on its own domain
  and otherwise searches by name: Pitchfork through its server-rendered
  search page on tier 1, The Quietus through the publication's own Algolia
  backend on the plain-HTTP API client. The corpus rows run per source now,
  so the Quietus row's identity is the Quietus page's spelling; the stage
  9.8 merged-dossier restatement ("Tunes, 2011 to 2019", read last) stayed
  correct for the split by coincidence of the same page.
- Live matrix (`--mode trawl`, both sources): `pitchfork-album-search` and
  `quietus-album-search` pass (tier 1 for the Pitchfork search and both
  review pages, HTTPX for the Algolia POST). The offline check validates 34
  adapters, 108 scenarios and 38 unavailable operations; the Wire row is
  deleted with the source. The TRAWL container had been removed between runs
  and was recreated with the stage 9.2 settings before the verification.
- `uv run poe check` passes 2021 tests at 97.43% coverage, the strict docs
  build passes, and `git diff --check` is clean. Evidence and the raw
  report: `docs/flaresolverr-compatibility.md` "Press reviews split into
  Pitchfork and The Quietus sources, 2026-12-14" and
  `/private/var/.../T/opencode/deadwax-stage9-live/9.9-pitchfork-quietus.json`.
