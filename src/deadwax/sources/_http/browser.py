import asyncio
import contextlib
import logging
import tempfile
from collections.abc import Collection
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote, urlsplit, urlunsplit

from deadwax.core import (
    ConfigurationError,
    SourceError,
    TraceEvent,
    pause_adapter_timeout,
    trace,
)
from deadwax.sources._http import identity, solve
from deadwax.sources._http.challenge import SOLVABLE_CHALLENGES, SOLVE_PROMPT, detect_challenge
from deadwax.sources._http.launch import HIDDEN_SWITCH, proxy_args, window_args
from deadwax.sources._http.messages import (
    BrowserMode,
    Request,
    Response,
    ResponseTooLargeError,
    TransportError,
)
from deadwax.sources.config import DIRECT

if TYPE_CHECKING:
    from patchright.async_api import Browser, BrowserContext, CDPSession, Page, Playwright
    from patchright.async_api import Response as PageResponse

MISSING_EXTRA = (
    "browser fetching needs the 'browser' extra: pip install 'deadwax[browser]', "
    "then run 'patchright install chromium'"
)
MISSING_BROWSER = "Chromium for Patchright is not installed: run 'patchright install chromium'"

_POLL_SECONDS = solve.POLL_SECONDS

# Page errors while a navigation replaces the document; the next poll reads the new one.
_NAVIGATING = ("page is navigating and changing the content", "Execution context was destroyed")

# The Turnstile widget of a Cloudflare challenge, its checkbox, and how long a found checkbox
# may take to report its position.
_WIDGET = "iframe[src^='https://challenges.cloudflare.com/cdn-cgi/challenge-platform/']"
_CHECKBOX = "input[type=checkbox]"
_LOCATE_MS = 1000

# Chromium's navigation error for an error status whose body it does not render.
_STATUS_WITHOUT_PAGE = "net::ERR_HTTP_RESPONSE_CODE_FAILURE"

# Launch errors that mean the browser executable is absent, not that this launch failed.
_MISSING_EXECUTABLE = ("Executable doesn't exist", "is not found at")

# Switches of Patchright's own launch that keep a Chrome started by deadwax from asking for
# the keychain, showing first-run screens, announcing automation, or slowing the background
# tabs of its minimized window.
_HIDDEN_ARGS = (
    "--disable-background-timer-throttling",
    "--disable-backgrounding-occluded-windows",
    "--disable-renderer-backgrounding",
    "--no-first-run",
    "--no-default-browser-check",
    "--password-store=basic",
    "--use-mock-keychain",
    "--disable-infobars",
    "--disable-search-engine-choice-screen",
    "--disable-blink-features=AutomationControlled",
)

# The one window of a hidden browser, created minimized in the background; it is shown for
# about half a second while it minimizes, so it stays open until the browser closes.
HIDDEN_WINDOW = {
    "url": "about:blank",
    "newWindow": True,
    "background": True,
    "windowState": "minimized",
}

# A page of a hidden browser: a background tab of its minimized window.
HIDDEN_TAB = {"url": "about:blank", "background": True}

# Seconds a browser that deadwax started gets to exit after Browser.close.
_EXIT_SECONDS = 5.0

logger = logging.getLogger(__name__)


def launch_proxy(proxy: str | None, bypass: Collection[str] = ()) -> dict[str, Any]:
    """Chromium launch options for a proxy setting and the hosts that connect without it."""
    if proxy is None:
        return {}
    if proxy == DIRECT:
        return {"args": ["--no-proxy-server"]}
    parts = urlsplit(proxy)
    server = urlunsplit(parts._replace(netloc=parts.netloc.rpartition("@")[2]))
    options: dict[str, Any] = {"server": server}
    if parts.username is not None:
        options["username"] = unquote(parts.username)
        options["password"] = unquote(parts.password or "")
    if bypass:
        options["bypass"] = ",".join(bypass)
    return {"proxy": options}


def _prepare_hidden(executable: str, port_file: Path) -> None:
    """Check the browser executable and remove a port file left by an earlier run."""
    if not Path(executable).exists():
        raise ConfigurationError(MISSING_BROWSER)
    port_file.unlink(missing_ok=True)


def _read_port(port_file: Path) -> int | None:
    """Return the debugging port that Chrome wrote, or None while there is none."""
    try:
        return int(port_file.read_text().splitlines()[0])
    except OSError, ValueError, IndexError:
        return None


async def _stop(process: asyncio.subprocess.Process) -> None:
    """Wait for a browser to exit after Browser.close, and kill it when it does not."""
    try:
        await asyncio.wait_for(process.wait(), timeout=_EXIT_SECONDS)
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        await process.wait()


def _status(navigations: list[PageResponse]) -> int:
    return navigations[-1].status if navigations else 200


class _PageView:
    """A Patchright page as `solve` reads it and clicks in it."""

    def __init__(self, page: Page, navigations: list[PageResponse]) -> None:
        self._page = page
        self._navigations = navigations
        self._clicks = 0

    async def read(self) -> solve.State | None:
        """Return what the page shows, or None while a navigation replaces its document."""
        from patchright.async_api import Error  # noqa: PLC0415 -- optional extra (R7)

        try:
            content = (await self._page.content()).encode()
            value = await self._page.evaluate(solve.PAGE_STATE)
        except Error as error:
            if any(marker in str(error) for marker in _NAVIGATING):
                return None
            raise
        if (decoded := solve.decode_state(value)) is None:
            return None
        loading, activity, url, _ = decoded
        return solve.State(
            content=content,
            url=url,
            loaded=not loading,
            activity=activity,
            challenge=detect_challenge(_status(self._navigations), {}, content),
        )

    async def checkbox(self) -> solve.Point | None:
        """Return the center of the Turnstile checkbox; locators pierce closed shadow roots."""
        checkbox = self._page.frame_locator(_WIDGET).locator(_CHECKBOX).first
        if not await checkbox.count():
            return None
        box = await checkbox.bounding_box(timeout=_LOCATE_MS)
        if box is None:
            return None
        return solve.Point(box["x"] + box["height"] / 2, box["y"] + box["height"] / 2)

    async def click(self, point: solve.Point) -> None:
        """Move the mouse to the checkbox in steps and click it once."""
        self._clicks += 1
        trace(
            logger,
            TraceEvent.HTTP_SOLVE,
            url=self._page.url,
            fetcher=BrowserFetcher.name,
            attempt=self._clicks,
        )
        mouse = self._page.mouse
        for step in solve.mouse_path(point):
            await mouse.move(step.x, step.y)
            await asyncio.sleep(solve.MOUSE_STEP_SECONDS)
        await mouse.down()
        await asyncio.sleep(solve.CLICK_SECONDS)
        await mouse.up()


class BrowserFetcher:
    """Patchright Chromium that loads pages the way a visitor's browser does."""

    name = "browser"

    def __init__(  # noqa: PLR0913 -- independent browser launch and request settings
        self,
        *,
        timeout: float,
        max_bytes: int,
        proxy: str | None = None,
        mode: BrowserMode = BrowserMode.HEADLESS,
        channel: str = "chromium",
        sandbox: bool = True,
        challenge_wait: float = 10.0,
        auto_solve: bool = False,
        manual_challenge_wait: float = 60.0,
        profile_dir: Path | None = None,
        mask_headless: bool = False,
        window_size: str = "1440x900",
        args: Collection[str] = (),
        bypass: Collection[str] = (),
    ) -> None:
        try:
            import patchright.async_api  # noqa: F401, PLC0415 -- optional extra (R7)
        except ImportError as error:
            raise ConfigurationError(MISSING_EXTRA) from error
        self._timeout = timeout
        self._timeout_ms = timeout * 1000
        self._max_bytes = max_bytes
        self._proxy = proxy
        self._mode = mode
        self._channel = channel
        self._sandbox = sandbox
        self._challenge_wait = challenge_wait
        self._auto_solve = auto_solve and mode is not BrowserMode.HEADLESS
        self._manual_challenge_wait = manual_challenge_wait
        self._profile_dir = profile_dir
        self._mask_headless = mask_headless and mode is BrowserMode.HEADLESS
        self._window_size = window_size
        self._args = tuple(args)
        self._bypass = tuple(bypass)
        self._profile: tempfile.TemporaryDirectory[str] | None = None
        self._playwright: Playwright | None = None
        self._context: BrowserContext | None = None
        self._opening = asyncio.Lock()

        # A hidden browser is a Chrome process of deadwax's own that Patchright attaches to.
        self._process: asyncio.subprocess.Process | None = None
        self._browser: Browser | None = None
        self._cdp: CDPSession | None = None
        self._creating = asyncio.Lock()

        # The identity a masked headless browser presents: the one its profile kept, or its own
        # without the headless tokens.
        self._kept: identity.PageIdentity | None = None
        self._mask: identity.Mask | None = None
        self._masking = asyncio.Lock()
        self._stored = False

        # One challenged page at a time is brought to the front of a visible browser.
        self._front = asyncio.Lock()

    async def _open(self) -> BrowserContext:
        async with self._opening:
            if self._context is not None:
                return self._context

            # Launching is a cost shared by every source of the lookup, not adapter time.
            async with pause_adapter_timeout():
                return await self._launch()

    async def _launch(self) -> BrowserContext:
        from patchright.async_api import Error, async_playwright  # noqa: PLC0415 -- optional (R7)

        if self._context is None:
            profile_dir = self._profile_dir
            if profile_dir is None:
                temporary_profile = tempfile.TemporaryDirectory(prefix="deadwax-patchright-")
                self._profile = temporary_profile
                profile_dir = Path(temporary_profile.name)
            self._kept = (
                identity.load(self._profile_dir)
                if self._mask_headless and self._profile_dir is not None
                else None
            )
            self._mask, self._stored = None, False
            self._playwright = await async_playwright().start()
            try:
                if self._mode is BrowserMode.HIDDEN:
                    self._context = await self._launch_hidden(self._playwright, profile_dir)
                else:
                    self._context = await self._launch_persistent(self._playwright, profile_dir)
            except Error as error:
                await self.aclose()
                if any(marker in str(error) for marker in _MISSING_EXECUTABLE):
                    raise ConfigurationError(MISSING_BROWSER) from error
                raise TransportError(f"browser launch failed: {error}") from error
            except BaseException:
                await self.aclose()
                raise
        return self._context

    def _window_args(self, *, headless: bool) -> list[str]:
        """Return the window switches; a masked headless browser takes those of the kept window."""
        kept = self._kept
        if kept is not None:
            size, screen = identity.window(kept)
            return window_args(size, headless=headless, screen=screen)
        return window_args(self._window_size, headless=headless)

    async def _launch_persistent(self, playwright: Playwright, profile_dir: Path) -> BrowserContext:
        headless = self._mode is BrowserMode.HEADLESS
        proxy = launch_proxy(self._proxy, self._bypass)
        return await playwright.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            channel=self._channel,
            headless=headless,
            no_viewport=True,
            args=[*self._window_args(headless=headless), *self._args, *proxy.pop("args", [])],
            chromium_sandbox=self._sandbox,
            **proxy,
        )

    async def _launch_hidden(self, playwright: Playwright, profile_dir: Path) -> BrowserContext:
        """Start Chrome without a window and attach to it.

        Patchright's persistent launch waits for a first window, which takes the focus.
        """
        if self._channel != "chromium":
            raise ConfigurationError("hidden Patchright runs only the bundled Chromium channel")
        executable = playwright.chromium.executable_path
        port_file = profile_dir / "DevToolsActivePort"
        args = [
            f"--user-data-dir={profile_dir}",
            "--remote-debugging-port=0",
            HIDDEN_SWITCH,
            *_HIDDEN_ARGS,
            *([] if self._sandbox else ["--no-sandbox"]),
            *self._window_args(headless=False),
            *proxy_args(self._proxy, self._bypass, "Hidden Patchright"),
            *self._args,
        ]
        _prepare_hidden(executable, port_file)
        self._process = await asyncio.create_subprocess_exec(
            executable,
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        port = await self._debugging_port(port_file)
        self._browser = await playwright.chromium.connect_over_cdp(
            f"http://127.0.0.1:{port}",
            timeout=self._timeout_ms,
        )
        self._cdp = await self._browser.new_browser_cdp_session()
        context = self._browser.contexts[0]
        await self._create_page(context, self._cdp, HIDDEN_WINDOW)
        return context

    async def _debugging_port(self, port_file: Path) -> int:
        """Wait for the port that Chrome writes into its profile once it listens."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._timeout_ms / 1000
        while True:
            if self._process is not None and self._process.returncode is not None:
                raise TransportError(
                    f"browser launch failed: Chrome exited with status {self._process.returncode}",
                )
            if (port := _read_port(port_file)) is not None:
                return port
            if loop.time() >= deadline:
                raise TransportError("browser launch failed: Chrome opened no debugging port")
            await asyncio.sleep(_POLL_SECONDS)

    async def _new_page(self, context: BrowserContext) -> Page:
        """Open a page; a hidden browser opens a background tab of its minimized window."""
        if self._cdp is None:
            return await context.new_page()
        return await self._create_page(context, self._cdp, HIDDEN_TAB)

    async def _create_page(
        self,
        context: BrowserContext,
        cdp: CDPSession,
        target: dict[str, object],
    ) -> Page:
        async with self._creating, context.expect_page(timeout=self._timeout_ms) as event:
            await cdp.send("Target.createTarget", target)
        return await event.value

    async def _prepare(self, context: BrowserContext, page: Page) -> None:
        """Give a page the identity its headless browser presents, before its first navigation."""
        if not self._mask_headless:
            return
        async with self._masking:
            if self._mask is None:
                self._mask = await self._read_mask(context)
            mask = self._mask
        if mask is None:
            return
        cdp = await context.new_cdp_session(page)
        await cdp.send("Emulation.setUserAgentOverride", identity.override(mask.identity))
        if mask.window:
            await cdp.send(
                "Emulation.setDeviceMetricsOverride", identity.device_metrics(mask.identity)
            )

    async def _read_mask(self, context: BrowserContext) -> identity.Mask | None:
        """Read once what this headless browser reports of itself."""
        from patchright.async_api import Error  # noqa: PLC0415 -- optional extra (R7)

        page = await self._new_page(context)
        try:
            own: str | None = await page.evaluate(identity.USER_AGENT)
            if self._kept is not None and own is not None and identity.belongs_to(self._kept, own):
                logger.info("headless Patchright presents the identity its profile kept")
                return identity.Mask(self._kept, window=True)
            await page.goto(identity.OWN_PAGE, wait_until="load", timeout=self._timeout_ms)
            seen = identity.decode(await page.evaluate(identity.READ))
        except Error as error:
            logger.warning("headless Patchright is not masked: %s", error)
            return None
        finally:
            with contextlib.suppress(Error):
                await page.close()
        if seen is None:
            logger.warning(
                "headless Patchright is not masked: %s gave no identity", identity.OWN_PAGE
            )
            return None
        if self._kept is not None:
            self._forget_kept()
        logger.info("headless Patchright presents its own identity without the headless tokens")
        return identity.Mask(identity.unheadless(seen), window=False)

    def _forget_kept(self) -> None:
        """Remove the kept identity: it belongs to another browser."""
        if self._profile_dir is not None:
            identity.discard(self._profile_dir)
        self._kept = None

    async def _keep_identity(self, page: Page) -> None:
        """Keep what a windowed page reports of its browser, for the headless sessions to come."""
        from patchright.async_api import Error  # noqa: PLC0415 -- optional extra (R7)

        if self._stored or self._mode is BrowserMode.HEADLESS or self._profile_dir is None:
            return
        try:
            seen = identity.decode(await page.evaluate(identity.READ))
        except Error:
            return
        if seen is not None:
            self._stored = identity.store(self._profile_dir, seen)

    async def fetch(self, request: Request) -> Response:
        """Fetch a rendered page or a same-origin browser POST."""
        if request.method == "POST":
            return await self._post(request)
        if request.method != "GET":
            raise SourceError(f"the browser transport cannot send {request.method} requests")
        return await self._get(request)

    async def _post(self, request: Request) -> Response:
        from patchright.async_api import Error  # noqa: PLC0415 -- optional extra (R7)

        context = await self._open()
        page = await self._new_page(context)
        try:
            await self._prepare(context, page)
            return await self._post_from_page(page, request)
        except Error as error:
            raise TransportError(f"{type(error).__name__}: {error}") from error
        finally:
            await page.close()

    async def _get(self, request: Request) -> Response:
        """Load the page, wait for a challenge to clear, and return rendered HTML."""
        from patchright.async_api import Error  # noqa: PLC0415 -- optional extra (R7)

        context = await self._open()
        page = await self._new_page(context)
        navigations: list[PageResponse] = []

        def record(response: PageResponse) -> None:
            if response.request.is_navigation_request() and response.frame == page.main_frame:
                navigations.append(response)

        page.on("response", record)
        try:
            await self._prepare(context, page)
            try:
                await page.goto(request.full_url, wait_until="commit", timeout=self._timeout_ms)
            except Error as error:
                if _STATUS_WITHOUT_PAGE not in str(error) or not navigations:
                    raise
                refused = navigations[-1]
                headers = await refused.all_headers()
                return Response(
                    url=request.full_url,
                    status=refused.status,
                    content=b"",
                    headers=headers,
                )

            content = (await self._ready(page, request.required_marker, navigations)).content
            await self._keep_identity(page)
            final = navigations[-1] if navigations else None
            headers = await final.all_headers() if final is not None else {}
            url = page.url
        except Error as error:
            raise TransportError(f"{type(error).__name__}: {error}") from error
        finally:
            await page.close()
        if len(content) > self._max_bytes:
            raise ResponseTooLargeError(f"response is larger than {self._max_bytes} bytes")
        if final is None:
            raise TransportError("the browser did not receive a document response")
        status = final.status
        return Response(url=url, status=status, content=content, headers=headers)

    async def _post_from_page(self, page: Page, request: Request) -> Response:
        """Send a same-origin POST with the profile's browser cookies."""
        parts = urlsplit(request.full_url)
        origin = urlunsplit((parts.scheme, parts.netloc, "/", "", ""))
        await page.goto(origin, wait_until="commit", timeout=self._timeout_ms)
        await self._ready(page, None, [])
        await self._keep_identity(page)
        result = await page.evaluate(
            """async ({url, headers, body}) => {
                const response = await fetch(url, {method: 'POST', headers, body});
                return {url: response.url, status: response.status,
                    headers: Object.fromEntries(response.headers.entries()),
                    content: await response.text()};
            }""",
            {
                "url": request.full_url,
                "headers": dict(request.headers),
                "body": request.body.decode("utf-8") if request.body is not None else None,
            },
        )
        content = result["content"].encode()
        if len(content) > self._max_bytes:
            raise ResponseTooLargeError(f"response is larger than {self._max_bytes} bytes")
        return Response(
            url=result["url"],
            status=result["status"],
            content=content,
            headers=result["headers"],
        )

    async def _ready(
        self,
        page: Page,
        marker: bytes | None,
        navigations: list[PageResponse],
    ) -> solve.State:
        """Wait for the page to clear; a visible browser then asks the visitor for help."""
        view = _PageView(page, navigations)
        wait = solve.Wait(self._timeout, self._challenge_wait)
        state = await solve.settle(view, marker, wait, auto_solve=self._auto_solve)
        if state is None:
            raise TransportError(f"the page did not finish loading within {self._timeout:g} s")
        if self._mode is not BrowserMode.HEADED or state.challenge not in SOLVABLE_CHALLENGES:
            return state
        async with pause_adapter_timeout(), self._front:
            await page.bring_to_front()
            logger.warning(SOLVE_PROMPT, page.url, self._manual_challenge_wait)
            manual = solve.Wait(self._timeout, self._manual_challenge_wait, None, shared=False)
            settled = await solve.settle(view, marker, manual)
        return settled or state

    async def aclose(self) -> None:
        """Close the browser and stop Patchright."""
        from patchright.async_api import Error  # noqa: PLC0415 -- optional extra (R7)

        try:
            if self._cdp is not None:
                with contextlib.suppress(Error):
                    await self._cdp.send("Browser.close")
            elif self._context is not None:
                with contextlib.suppress(Error):
                    await self._context.close()
        finally:
            if self._browser is not None:
                with contextlib.suppress(Error):
                    await self._browser.close()
            if self._playwright is not None:
                with contextlib.suppress(Error):
                    await self._playwright.stop()
            if self._process is not None:
                await _stop(self._process)
            if self._profile is not None:
                self._profile.cleanup()
                self._profile = None
            self._context = self._playwright = self._browser = self._cdp = self._process = None
