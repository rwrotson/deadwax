"""Probe what protected sources and pages see of deadwax's transports.

`fingerprint` prints what a page can read from a browser transport launched with the
library's options. `matrix` loads one URL per source through `HttpClient`, one transport
per client, and prints Markdown or JSON. Both require `--live`.
`--profile-dir` keeps a profile per transport, so that a windowed session leaves its
identity there and a headless run presents it (`--mask-headless` is on by default, as
in the library; `--no-mask-headless` gives the browser's own identity).
"""

import argparse
import asyncio
import contextlib
import json
import re
import sys
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from http import HTTPStatus
from importlib.util import find_spec
from pathlib import Path
from typing import cast
from urllib.parse import urlencode

from pydantic import ValidationError

from deadwax import HttpSettings, LookupConfig
from deadwax.core import BlockedError, NotFoundError, RateLimitedError, SourceError
from deadwax.core.deadline import adapter_deadline
from deadwax.sources import Escalation, build_adapters
from deadwax.sources._http import (
    BrowserFetcher,
    BrowserMode,
    ClientSpec,
    Exchange,
    HttpClient,
    HttpResources,
    NodriverFetcher,
    Profile,
    Request,
    Response,
    TransportError,
    detect_challenge,
    escalation_steps,
    identity,
)
from deadwax.sources.config import ClientSettings

if not __package__:
    # Resolve sibling scripts consistently for direct and module execution.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.lookup_matrix import add_lookup_parser, lookup_command, safe_url

FINGERPRINT_URL = "https://example.com/"

# Seconds the page is given to count animation frames and resolve high-entropy hints.
SETTLE_SECONDS = 1.0

# Started on the page first: counts animation frames and asks for the high-entropy hints.
START_SCRIPT = """(() => {
  window.__deadwaxFrames = 0;
  const tick = () => { window.__deadwaxFrames += 1; requestAnimationFrame(tick); };
  requestAnimationFrame(tick);
  window.__deadwaxHints = null;
  if (navigator.userAgentData) {
    navigator.userAgentData
      .getHighEntropyValues(["architecture", "bitness", "platformVersion", "fullVersionList"])
      .then((values) => { window.__deadwaxHints = values; });
  }
  return "started";
})()"""

# Read after SETTLE_SECONDS; returns JSON so that both drivers hand back a plain string.
READ_SCRIPT = """JSON.stringify({
  userAgent: navigator.userAgent,
  brands: navigator.userAgentData
    ? navigator.userAgentData.brands.map((b) => `${b.brand} ${b.version}`).join(", ")
    : null,
  fullVersions: window.__deadwaxHints && window.__deadwaxHints.fullVersionList
    ? window.__deadwaxHints.fullVersionList.map((b) => `${b.brand} ${b.version}`).join(", ")
    : null,
  platform: navigator.userAgentData ? navigator.userAgentData.platform : navigator.platform,
  platformVersion: window.__deadwaxHints ? window.__deadwaxHints.platformVersion : null,
  architecture: window.__deadwaxHints
    ? `${window.__deadwaxHints.architecture} ${window.__deadwaxHints.bitness}`
    : null,
  languages: navigator.languages.join(", "),
  webdriver: navigator.webdriver,
  screen: `${screen.width}x${screen.height}, available ${screen.availWidth}x${screen.availHeight}`,
  outer: `${window.outerWidth}x${window.outerHeight} at (${window.screenX}, ${window.screenY})`,
  inner: `${window.innerWidth}x${window.innerHeight}`,
  devicePixelRatio: window.devicePixelRatio,
  visibility: document.visibilityState,
  hasFocus: document.hasFocus(),
  animationFrames: window.__deadwaxFrames,
})"""

FINGERPRINT_FIELDS = (
    ("userAgent", "User-Agent"),
    ("brands", "Client Hint brands"),
    ("fullVersions", "Full version list"),
    ("platform", "Platform"),
    ("platformVersion", "Platform version"),
    ("architecture", "Architecture, bitness"),
    ("languages", "`navigator.languages`"),
    ("webdriver", "`navigator.webdriver`"),
    ("screen", "Screen"),
    ("outer", "Window (outer)"),
    ("inner", "Inner"),
    ("devicePixelRatio", "`devicePixelRatio`"),
    ("visibility", "`visibilityState`"),
    ("hasFocus", "`document.hasFocus()`"),
    ("animationFrames", f"Animation frames in {SETTLE_SECONDS:g} s"),
)


@dataclass(frozen=True, slots=True)
class Target:
    """One page of a source, requested the way its adapter requests it."""

    source: str
    url: str
    method: str = "GET"
    form: tuple[tuple[str, str], ...] = ()
    headers: tuple[tuple[str, str], ...] = ()
    protected: bool = True
    skip: str | None = None


FORM_HEADERS = (("content-type", "application/x-www-form-urlencoded; charset=UTF-8"),)

# One page per source: the protected ones from the v3 baseline, then unprotected HTML pages.
TARGETS = (
    Target("albumoftheyear", "https://www.albumoftheyear.org/search/?q=Burial+Untrue"),
    Target("allmusic", "https://www.allmusic.com/album/mw0000497266"),
    Target(
        "beatport",
        "https://www.beatport.com/search/tracks?q=Burial+Archangel",
        skip="Beatport prohibits automated page access and requires API approval",
    ),
    Target("bleep", "https://bleep.com/search/query?q=Untrue"),
    Target("boomkat", "https://boomkat.com/search?q=Burial+Untrue"),
    Target("deezer", "https://www.deezer.com/search/Burial%20Untrue/album"),
    Target(
        "forcedexposure",
        "https://www.forcedexposure.com/SearchResult.html?Type=title&search=Untrue",
    ),
    Target("genius", "https://genius.com/Burial-archangel-lyrics"),
    Target("juno", "https://www.juno.co.uk/search/?q%5Ball%5D%5B%5D=Burial+Untrue"),
    Target("norman", "https://www.normanrecords.com/records/94267-burial-untrue"),
    Target(
        "phonica",
        "https://www.phonicarecords.com/api/product/json_category_search/Untrue/0",
        method="POST",
        form=(("id", "0"), ("href", "/search/Untrue/"), ("offset", "0")),
        headers=(*FORM_HEADERS, ("x-requested-with", "XMLHttpRequest")),
    ),
    Target(
        "rateyourmusic",
        "https://rateyourmusic.com/release/album/burial_f1/untrue_f1/",
        skip="automated access requires express permission from Rate Your Music",
    ),
    Target(
        "tracklists",
        "https://www.1001tracklists.com/track/1r93jjdf/radiohead-paranoid-android/index.html",
    ),
    Target("whosampled", "https://www.whosampled.com/Burial/Archangel/"),
    Target("bandcamp", "https://radiohead.bandcamp.com/track/paranoid-android", protected=False),
    Target("hardwax", "https://hardwax.com/55357/burial/untrue/", protected=False),
    Target("soundohm", "https://www.soundohm.com/search?query=Burial+Untrue", protected=False),
    Target("wfmu", "https://wfmu.org/playlists/shows/166649", protected=False),
)

TRANSPORTS = (Escalation.HTTPX, Escalation.IMPERSONATE, Escalation.BROWSER, Escalation.NODRIVER)
REFUSALS = {HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN}
SERVER_PRODUCTS = re.compile(
    r"(Apache|AkamaiGHost|cloudflare|cloudfront|envoy|gunicorn|nginx|openresty|Varnish)"
    r"(?:/\d+(?:\.\d+)*)?(?:\s.*)?",
    re.IGNORECASE,
)


async def chrome_for_testing() -> Path:
    """The Chromium build Patchright installed, which Nodriver is pointed at as well."""
    from patchright.async_api import async_playwright  # noqa: PLC0415 -- optional extra

    async with async_playwright() as playwright:
        return Path(playwright.chromium.executable_path)


def http_settings(
    mode: BrowserMode,
    *,
    nodriver_path: Path | None,
    retries: int,
    changes: dict[str, object],
) -> HttpSettings:
    """Library defaults with no headed fallback, the chosen mode, and `changes` applied."""
    settings = HttpSettings.model_validate(
        {
            "headed_fallback": False,
            "retries": retries,
            "nodriver_browser_path": nodriver_path,
            **changes,
        }
    )
    return settings.model_copy(update=mode.settings())


async def _patchright_fingerprint(settings: HttpSettings, url: str) -> dict[str, object]:
    fetcher = BrowserFetcher(
        timeout=settings.timeout,
        max_bytes=settings.max_response_bytes,
        mode=BrowserMode.of(settings),
        channel=settings.patchright_channel,
        sandbox=settings.patchright_sandbox,
        window_size=settings.browser_window_size,
        args=settings.browser_args,
        profile_dir=settings.patchright_profile_dir,
        mask_headless=settings.browser_mask_headless,
    )
    windowed = BrowserMode.of(settings) is not BrowserMode.HEADLESS
    try:
        context = await fetcher._open()
        page = await fetcher._new_page(context)
        await fetcher._prepare(context, page)
        await page.goto(url, wait_until="load")
        if settings.patchright_profile_dir is not None and windowed:
            _store_identity(settings.patchright_profile_dir, await page.evaluate(identity.READ))
        await page.evaluate(START_SCRIPT)
        await asyncio.sleep(SETTLE_SECONDS)
        return cast(dict[str, object], json.loads(await page.evaluate(READ_SCRIPT)))
    finally:
        await fetcher.aclose()


async def _nodriver_fingerprint(settings: HttpSettings, url: str) -> dict[str, object]:
    import nodriver  # type: ignore[import-untyped]  # noqa: PLC0415 -- optional extra lacks py.typed

    fetcher = NodriverFetcher(
        timeout=settings.timeout,
        max_bytes=settings.max_response_bytes,
        mode=BrowserMode.of(settings),
        browser_path=settings.nodriver_browser_path,
        sandbox=settings.nodriver_sandbox,
        window_size=settings.browser_window_size,
        args=settings.browser_args,
        profile_dir=settings.nodriver_profile_dir,
        mask_headless=settings.browser_mask_headless,
    )
    windowed = BrowserMode.of(settings) is not BrowserMode.HEADLESS
    try:
        browser = await fetcher._open()
        tab = await fetcher._new_tab(browser, nodriver)
        await tab.send(nodriver.cdp.page.navigate(url))
        await asyncio.sleep(SETTLE_SECONDS)
        if settings.nodriver_profile_dir is not None and windowed:
            value = await tab.evaluate(identity.READ, await_promise=True, return_by_value=True)
            _store_identity(settings.nodriver_profile_dir, value)
        await tab.evaluate(START_SCRIPT, return_by_value=True)
        await asyncio.sleep(SETTLE_SECONDS)
        value = await tab.evaluate(READ_SCRIPT, return_by_value=True)
        if not isinstance(value, str):
            raise TransportError(f"Nodriver could not read the page: {value!r}")
        return cast(dict[str, object], json.loads(value))
    finally:
        await fetcher.aclose()


def _store_identity(profile: Path, value: object) -> None:
    """Keep what a windowed page reports, as a lookup does."""
    if (seen := identity.decode(value)) is not None:
        identity.store(profile, seen)


def _cell(value: object) -> str:
    text = "—" if value is None else str(value).lower() if isinstance(value, bool) else str(value)
    return text.replace("|", "\\|")


async def fingerprint(transports: Sequence[str], settings: HttpSettings, url: str) -> None:
    """Print, for each browser transport, what the page reads; one browser at a time."""
    seen: dict[str, dict[str, object]] = {}
    for transport in transports:
        if transport == "patchright":
            seen[transport] = await _patchright_fingerprint(settings, url)
        else:
            seen[transport] = await _nodriver_fingerprint(settings, url)
    mode = BrowserMode.of(settings)
    masked = ", masked" if settings.browser_mask_headless and mode is BrowserMode.HEADLESS else ""
    profiles = "" if settings.patchright_profile_dir is None else ", kept profiles"
    sys.stdout.write(f"Fingerprint, {mode}{masked}{profiles}, {safe_url(url) or '—'}\n\n")
    sys.stdout.write(f"| | {' | '.join(seen)} |\n| --- |{' --- |' * len(seen)}\n")
    for key, label in FINGERPRINT_FIELDS:
        cells = " | ".join(_cell(values.get(key)) for values in seen.values())
        sys.stdout.write(f"| {label} | {cells} |\n")


class RecordingClient(HttpClient):
    """Keep the last response and stop the probe when a source refuses access."""

    last: Response | None = None
    responding_transport: str | None = None
    exchange: Exchange | None = None

    def _should_retry(self, response: Response) -> bool:
        return response.status != HTTPStatus.TOO_MANY_REQUESTS and super()._should_retry(response)

    async def _attempt(
        self,
        step: Escalation,
        request: Request,
        safe_url: str,
        exchange: Exchange,
    ) -> Response:
        self.exchange = exchange
        response = await super()._attempt(step, request, safe_url, exchange)
        self.last = response
        self.responding_transport = exchange.fetchers[-1]
        if response.status == HTTPStatus.TOO_MANY_REQUESTS:
            raise RateLimitedError("source rate limit", status=response.status)
        if response.status in REFUSALS or _challenge(response, self.spec):
            raise BlockedError("source refused access", status=response.status)
        return response


def _challenge(response: Response, spec: ClientSpec) -> str | None:
    return response.challenge or detect_challenge(
        response.status,
        response.headers,
        response.content,
        refusal_markers=spec.refusal_markers,
    )


def _server(response: Response) -> str | None:
    if product := SERVER_PRODUCTS.fullmatch(response.headers.get("server", "")):
        return product[1].lower()
    return None


@dataclass(frozen=True, slots=True)
class Cell:
    """What one transport got for one target."""

    result: str
    challenge: str | None
    status: int | None
    server: str | None
    seconds: float
    detail: str | None = None
    responding_transport: str | None = None
    attempts: int = 0


FAILURE_DETAILS = {
    "blocked": "source refused access",
    "challenge": "source returned a challenge page",
    "failed": "no usable response",
    "incomplete": "required page state missing",
    "not_found": "source returned HTTP 404",
    "rate_limited": "source requested a wait or returned HTTP 429",
    "refused": "origin returned a non-success status",
    "service_failed": "FlareSolverr did not return a usable reply",
    "timeout": "request exceeded its time budget",
}


def _result(error: SourceError, last: Response | None, challenge: str | None) -> str:
    if isinstance(error, RateLimitedError):
        return "rate_limited"
    if isinstance(error, NotFoundError):
        return "not_found"
    if challenge or isinstance(error, BlockedError):
        return "challenge" if challenge else "blocked"
    if last is not None:
        return "incomplete" if last.ok else "refused"
    if isinstance(error, TransportError):
        return _transport_result(str(error))
    return "failed"


def _transport_result(message: str) -> str:
    if message.startswith(
        ("FlareSolverr", "invalid FlareSolverr", "insufficient time for FlareSolverr")
    ):
        return (
            "timeout"
            if "Timeout" in message or "insufficient time" in message
            else "service_failed"
        )
    if message.partition(":")[0].endswith(("Timeout", "TimeoutError")):
        return "timeout"
    return "failed"


def _specs(config: LookupConfig, resources: HttpResources) -> dict[str, ClientSpec]:
    return {
        adapter.name: adapter.client_spec(Profile.BROWSER)
        for adapter in build_adapters(config, resources)
    }


async def _load(
    target: Target,
    spec: ClientSpec,
    settings: ClientSettings,
    resources: HttpResources,
    adapter_seconds: float | None = None,
) -> Cell:
    body = urlencode(target.form).encode() if target.form else None
    started = time.monotonic()
    result = "pass"
    async with RecordingClient(spec, settings, resources) as client:
        challenge = None
        try:
            async with (
                adapter_deadline(adapter_seconds) if adapter_seconds else contextlib.nullcontext()
            ):
                await client.request(
                    target.method,
                    target.url,
                    headers=dict(target.headers),
                    body=body,
                )
        except SourceError as error:
            challenge = _challenge(client.last, spec) if client.last else None
            result = _result(error, client.last, challenge)
        except TimeoutError:
            result = "timeout"
    last = client.last
    return Cell(
        result,
        challenge,
        last.status if last else None,
        _server(last) if last else None,
        time.monotonic() - started,
        FAILURE_DETAILS.get(result),
        client.responding_transport,
        client.exchange.attempts if client.exchange else 0,
    )


def _skip(target: Target, ladder: tuple[Escalation, ...], resources: HttpResources) -> str | None:
    if target.skip:
        return target.skip
    steps = escalation_steps(ladder, resources.installed)
    if not steps:
        return "the selected transport requires an optional dependency"
    if steps == [Escalation.FLARESOLVERR] and (
        target.method != "GET" or target.headers or target.form
    ):
        return "FlareSolverr accepts public GET requests without custom headers or a body"
    return None


async def matrix(
    targets: Sequence[Target],
    ladders: Sequence[tuple[Escalation, ...]],
    http: HttpSettings,
    *,
    adapter_timeout: bool = False,
    format_: str = "markdown",
) -> None:
    """Load every target through each ladder of transports and print one row per pair.

    The ladders run one after another, each with resources of its own, so that one
    browser and one temporary profile are open at a time. With `adapter_timeout`, each
    target gets a lookup's adapter timeout.
    """
    config = LookupConfig(http=http)
    rows: list[tuple[Target, str, Cell]] = []
    stopped: set[str] = set()
    for ladder in ladders:
        name = ",".join(ladder)
        resources = HttpResources()
        specs = _specs(config, resources)
        try:
            for target in targets:
                reason = (
                    "an earlier attempt was refused or rate-limited"
                    if target.source in stopped
                    else _skip(target, ladder, resources)
                )
                if reason:
                    cell = Cell("skipped", None, None, None, 0.0, reason)
                else:
                    settings = config.client_settings(target.source).model_copy(
                        update={"html_transports": ladder, "http": http},
                    )
                    timeout = config.timeout_for(target.source) if adapter_timeout else None
                    cell = await _load(target, specs[target.source], settings, resources, timeout)
                    if cell.result in {"blocked", "challenge", "rate_limited"}:
                        stopped.add(target.source)
                rows.append((target, name, cell))
                sys.stderr.write(f"{target.source} {name}: {cell.result} {cell.seconds:.1f}s\n")
        finally:
            await resources.sessions.aclose()

    if format_ == "json":
        _write_json(http, rows)
    else:
        _write_table(http, rows)


def _write_json(http: HttpSettings, rows: list[tuple[Target, str, Cell]]) -> None:
    report = {
        "mode": BrowserMode.of(http),
        "mask_headless": http.browser_mask_headless,
        "auto_solve": http.browser_auto_solve,
        "retries": http.retries,
        "rows": [
            {
                "source": target.source,
                "url": safe_url(target.url),
                "method": target.method,
                "transport": transport,
                **asdict(cell),
            }
            for target, transport, cell in rows
        ],
    }
    sys.stdout.write(json.dumps(report, indent=2) + "\n")


def _write_table(http: HttpSettings, rows: list[tuple[Target, str, Cell]]) -> None:
    mode = BrowserMode.of(http)
    masked = ", masked" if http.browser_mask_headless and mode is BrowserMode.HEADLESS else ""
    profiles = "kept profiles" if http.patchright_profile_dir is not None else "fresh profiles"
    sys.stdout.write(
        f"Matrix, {mode}{masked}, auto-solve {http.browser_auto_solve}, {profiles}, "
        f"retries {http.retries}\n\n",
    )
    sys.stdout.write("| Source | Transport | Result | Challenge | Status | Server | s | Detail |\n")
    sys.stdout.write("| --- | --- | --- | --- | --- | --- | --- | --- |\n")
    for target, transport, cell in rows:
        cells = (
            target.source,
            transport,
            cell.result,
            cell.challenge,
            cell.status,
            cell.server,
            f"{cell.seconds:.1f}",
            None if cell.result == "pass" else cell.detail,
        )
        sys.stdout.write(f"| {' | '.join(_cell(value) for value in cells)} |\n")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Probe deadwax's transports against live pages.")
    commands = parser.add_subparsers(dest="command", required=True)

    printed = commands.add_parser("fingerprint", help="what a page sees of a browser transport")
    printed.add_argument(
        "--transport",
        choices=("patchright", "nodriver", "all"),
        default="all",
        help="browser transport to launch (default: %(default)s, one after the other)",
    )
    printed.add_argument(
        "--url", default=FINGERPRINT_URL, help="page to read (default: %(default)s)"
    )

    loaded = commands.add_parser("matrix", help="one page per source through each transport")
    loaded.add_argument(
        "--targets",
        choices=("protected", "all"),
        default="protected",
        help="protected sources only, or also unprotected HTML pages (default: %(default)s)",
    )
    loaded.add_argument("--sources", help="comma-separated target sources (default: all chosen)")
    loaded.add_argument(
        "--transports",
        default=",".join(TRANSPORTS),
        help="comma-separated transports, each in a client of its own (default: %(default)s)",
    )
    loaded.add_argument("--flaresolverr-url", help="FlareSolverr API URL, including /v1")
    loaded.add_argument("--format", choices=("markdown", "json"), default="markdown")
    loaded.add_argument("--retries", type=int, default=0, help="retries per request (default: 0)")
    loaded.add_argument(
        "--ladder",
        action="store_true",
        help="try the transports in order in one client, under the adapter timeout, like a lookup",
    )
    loaded.add_argument(
        "--auto-solve",
        action="store_true",
        help="click the checkbox of a Cloudflare challenge (http.browser_auto_solve)",
    )

    for command in (printed, loaded):
        command.add_argument("--live", action="store_true", help="allow live network requests")
        command.add_argument(
            "--mask-headless",
            action=argparse.BooleanOptionalAction,
            default=True,
            help=(
                "headless pages take a windowed session's identity "
                "(http.browser_mask_headless; default on, as in the library)"
            ),
        )
        command.add_argument(
            "--profile-dir",
            type=Path,
            help="keep a profile per transport under this directory, instead of temporary profiles",
        )
        mode = command.add_mutually_exclusive_group()
        mode.add_argument("--headless", action="store_true", help="no window (the default)")
        mode.add_argument(
            "--hidden",
            action="store_true",
            help="an ordinary browser out of sight, as `lookup --hidden` runs it",
        )
        mode.add_argument("--headed", action="store_true", help="a visible window on the screen")
        command.add_argument(
            "--nodriver-browser-path",
            type=Path,
            help="Chrome for Nodriver (default: the Chrome for Testing Patchright installed)",
        )
    add_lookup_parser(commands)
    return parser


def _browser_options(args: argparse.Namespace) -> tuple[BrowserMode, dict[str, object]]:
    mode = (
        BrowserMode.HEADED
        if args.headed
        else BrowserMode.HIDDEN
        if args.hidden
        else BrowserMode.HEADLESS
    )
    changes: dict[str, object] = {"browser_mask_headless": args.mask_headless}
    if args.profile_dir is not None:
        changes |= {
            "patchright_profile_dir": args.profile_dir / "patchright",
            "nodriver_profile_dir": args.profile_dir / "nodriver",
        }
    return mode, changes


def _targets(args: argparse.Namespace, parser: argparse.ArgumentParser) -> list[Target]:
    targets = [target for target in TARGETS if target.protected or args.targets == "all"]
    if args.sources:
        names = set(args.sources.split(","))
        if unknown := names - {target.source for target in TARGETS}:
            parser.error(f"unknown target sources: {', '.join(sorted(unknown))}")
        targets = [target for target in targets if target.source in names]
    return targets


def _transports(args: argparse.Namespace, parser: argparse.ArgumentParser) -> list[Escalation]:
    try:
        declared = [Escalation(name.strip()) for name in args.transports.split(",")]
    except ValueError as error:
        parser.error(str(error))
    return [Escalation.BROWSER if step is Escalation.PATCHRIGHT else step for step in declared]


async def _with_browser_path(settings: HttpSettings, *, needs_nodriver: bool) -> HttpSettings:
    if (
        needs_nodriver
        and settings.nodriver_browser_path is None
        and find_spec("nodriver") is not None
        and find_spec("patchright") is not None
    ):
        return settings.model_copy(update={"nodriver_browser_path": await chrome_for_testing()})
    return settings


async def _raw_matrix(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    targets = _targets(args, parser)
    transports = _transports(args, parser)
    mode, changes = _browser_options(args)
    changes["browser_auto_solve"] = args.auto_solve
    if args.flaresolverr_url is not None:
        changes["flaresolverr_url"] = args.flaresolverr_url
    try:
        settings = http_settings(
            mode, nodriver_path=args.nodriver_browser_path, retries=args.retries, changes=changes
        )
    except ValidationError as error:
        fields = ", ".join(".".join(map(str, issue["loc"])) for issue in error.errors())
        parser.error(f"invalid probe settings ({fields})")
    settings = await _with_browser_path(settings, needs_nodriver=Escalation.NODRIVER in transports)
    ladders = [tuple(transports)] if args.ladder else [(transport,) for transport in transports]
    await matrix(targets, ladders, settings, adapter_timeout=args.ladder, format_=args.format)


async def main() -> None:
    """Run one probe."""
    parser = _parser()
    args = parser.parse_args()
    if args.command == "lookup-matrix":
        await lookup_command(args, parser)
        return
    if not args.live:
        parser.error(f"{args.command} requires --live to make network requests")
    if args.command == "matrix":
        await _raw_matrix(args, parser)
        return

    browsers = ("patchright", "nodriver") if args.transport == "all" else (args.transport,)
    mode, changes = _browser_options(args)
    settings = http_settings(
        mode, nodriver_path=args.nodriver_browser_path, retries=0, changes=changes
    )
    settings = await _with_browser_path(settings, needs_nodriver="nodriver" in browsers)
    await fingerprint(browsers, settings, args.url)


if __name__ == "__main__":
    asyncio.run(main())
