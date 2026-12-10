"""Probe what protected sources and pages see of deadwax's transports.

`fingerprint` prints what a page can read from a browser transport launched with the
library's options. `matrix` loads one URL per source through `HttpClient`, one transport
per client, and prints a Markdown table. Both reach the network; run them by hand.
`--profile-dir` keeps a profile per transport, so that a windowed session leaves its
identity there and a headless run presents it (`--mask-headless` is on by default, as
in the library; `--no-mask-headless` gives the browser's own identity).
"""

import argparse
import asyncio
import contextlib
import json
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast
from urllib.parse import urlencode

import nodriver  # type: ignore[import-untyped]  # optional package lacks py.typed

from deadwax import HttpSettings, LookupConfig
from deadwax.core import SourceError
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
    identity,
)
from deadwax.sources.config import ClientSettings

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


FORM_HEADERS = (("content-type", "application/x-www-form-urlencoded; charset=UTF-8"),)

# One page per source: the protected ones from the v3 baseline, then unprotected HTML pages.
TARGETS = (
    Target("albumoftheyear", "https://www.albumoftheyear.org/search/?q=Burial+Untrue"),
    Target("allmusic", "https://www.allmusic.com/album/mw0000497266"),
    Target("beatport", "https://www.beatport.com/search/tracks?q=Burial+Archangel"),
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
    Target("rateyourmusic", "https://rateyourmusic.com/release/album/burial_f1/untrue_f1/"),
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
    sys.stdout.write(f"Fingerprint, {mode}{masked}{profiles}, {url}\n\n")
    sys.stdout.write(f"| | {' | '.join(seen)} |\n| --- |{' --- |' * len(seen)}\n")
    for key, label in FINGERPRINT_FIELDS:
        cells = " | ".join(_cell(values.get(key)) for values in seen.values())
        sys.stdout.write(f"| {label} | {cells} |\n")


class RecordingClient(HttpClient):
    """`HttpClient` that keeps the last response a transport gave, to classify a refusal."""

    last: Response | None = None

    async def _attempt(
        self,
        step: Escalation,
        request: Request,
        safe_url: str,
        exchange: Exchange,
    ) -> Response:
        response = await super()._attempt(step, request, safe_url, exchange)
        self.last = response
        return response


@dataclass(frozen=True, slots=True)
class Cell:
    """What one transport got for one target."""

    result: str
    challenge: str | None
    status: int | None
    server: str | None
    seconds: float
    detail: str | None = None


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
    result, detail = "pass", None
    async with RecordingClient(spec, settings, resources) as client:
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
            result, detail = type(error).__name__, str(error)
        except TimeoutError:
            result, detail = (
                "timeout",
                f"no answer within the {adapter_seconds:.0f} s adapter timeout",
            )
        last = client.last
    seconds = time.monotonic() - started
    if last is None or result == "timeout":
        return Cell("failed" if last is None else result, None, None, None, seconds, detail)
    challenge = detect_challenge(last.status, last.headers, last.content)
    if result != "pass":
        result = "challenge" if challenge else "refused" if not last.ok else "incomplete"
    return Cell(result, challenge, last.status, last.headers.get("server"), seconds, detail)


async def matrix(
    targets: Sequence[Target],
    ladders: Sequence[tuple[Escalation, ...]],
    http: HttpSettings,
    *,
    adapter_timeout: bool = False,
) -> None:
    """Load every target through each ladder of transports and print one row per pair.

    The ladders run one after another, each with resources of its own, so that one
    browser and one temporary profile are open at a time. With `adapter_timeout`, each
    target gets a lookup's adapter timeout.
    """
    config = LookupConfig(http=http)
    rows: list[tuple[Target, str, Cell]] = []
    for ladder in ladders:
        name = ",".join(ladder)
        resources = HttpResources()
        specs = _specs(config, resources)
        try:
            for target in targets:
                settings = config.client_settings(target.source).model_copy(
                    update={"html_transports": ladder, "http": http},
                )
                timeout = config.adapter_timeout if adapter_timeout else None
                cell = await _load(target, specs[target.source], settings, resources, timeout)
                rows.append((target, name, cell))
                sys.stderr.write(f"{target.source} {name}: {cell.result} {cell.seconds:.1f}s\n")
        finally:
            await resources.sessions.aclose()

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
    return parser


async def main() -> None:
    """Run one probe."""
    parser = _parser()
    args = parser.parse_args()
    nodriver_path = args.nodriver_browser_path or await chrome_for_testing()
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
    if args.command == "fingerprint":
        browsers = ("patchright", "nodriver") if args.transport == "all" else (args.transport,)
        settings = http_settings(mode, nodriver_path=nodriver_path, retries=0, changes=changes)
        await fingerprint(browsers, settings, args.url)
        return

    targets = [target for target in TARGETS if target.protected or args.targets == "all"]
    if args.sources:
        names = set(args.sources.split(","))
        if unknown := names - {target.source for target in TARGETS}:
            parser.error(f"unknown target sources: {', '.join(sorted(unknown))}")
        targets = [target for target in targets if target.source in names]
    try:
        transports = [Escalation(name) for name in args.transports.split(",")]
    except ValueError as error:
        parser.error(str(error))
    settings = http_settings(
        mode,
        nodriver_path=nodriver_path,
        retries=args.retries,
        changes={**changes, "browser_auto_solve": args.auto_solve},
    )
    ladders = [tuple(transports)] if args.ladder else [(transport,) for transport in transports]
    await matrix(targets, ladders, settings, adapter_timeout=args.ladder)


if __name__ == "__main__":
    asyncio.run(main())
