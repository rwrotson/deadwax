import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Collection, Mapping
from pathlib import Path
from typing import Protocol, cast

from deadwax.core import ConfigurationError, SourceError, pause_adapter_timeout
from deadwax.sources._http.challenge import SOLVABLE_CHALLENGES, SOLVE_PROMPT, detect_challenge
from deadwax.sources._http.launch import HIDDEN_SWITCH, proxy_args, window_args
from deadwax.sources._http.messages import (
    BrowserMode,
    Request,
    Response,
    ResponseTooLargeError,
    TransportError,
    lower_headers,
)


class _NavigationResponse(Protocol):
    url: str
    status: int
    headers: Mapping[str, str]


class _ResourceType(Protocol):
    value: str


class _ResponseEvent(Protocol):
    type_: _ResourceType
    response: _NavigationResponse


class _TargetInfo(Protocol):
    target_id: str


class _Tab(Protocol):
    url: str
    target: _TargetInfo

    async def send(self, command: object) -> object: ...
    async def evaluate(self, expression: str, *, return_by_value: bool) -> object: ...
    async def sleep(self, seconds: float) -> object: ...
    async def get_content(self) -> str: ...
    async def bring_to_front(self) -> object: ...
    async def close(self) -> object: ...
    def add_handler(self, event: object, callback: Callable[[object], None]) -> None: ...


class _Browser(Protocol):
    _process: asyncio.subprocess.Process | None
    targets: list[_Tab]

    async def get(self, url: str, *, new_tab: bool) -> _Tab: ...
    async def send(self, command: object) -> object: ...
    async def update_targets(self) -> None: ...
    async def aclose(self) -> None: ...
    def stop(self) -> None: ...


def _module() -> object:
    import nodriver  # type: ignore[import-untyped]  # noqa: PLC0415 -- optional package lacks py.typed

    return nodriver


MISSING_EXTRA = (
    "Nodriver needs the 'nodriver' extra: pip install 'deadwax[nodriver]' and install Chrome"
)
MISSING_BROWSER = "Chrome for Nodriver is not installed"
_MIN_HTTP_STATUS = 100
_MIN_ERROR_STATUS = 400
_POLL_SECONDS = 0.25
_ALLOW_ORIGINS = "--remote-allow-origins"

logger = logging.getLogger(__name__)


def _hidden_config(module: object, options: dict[str, object]) -> object:
    """Return Nodriver's configuration without the switch that forbids hidden targets."""
    config = vars(module)["Config"](**options)

    # Chrome 156 refuses Target.createTarget(hidden) while --remote-allow-origins is set;
    # Nodriver's websocket client sends no Origin header, so it does not need the switch.
    # Nodriver has no option to drop one of its default switches.
    defaults = config._default_browser_args
    config._default_browser_args = [arg for arg in defaults if not arg.startswith(_ALLOW_ORIGINS)]
    return config


def _chrome_error_page(content: bytes) -> bool:
    """Whether Chrome rendered its own network error instead of the requested page."""
    return bool(
        re.search(rb"ERR_[A-Z_]+", content)
        and (b'class="neterror"' in content or b"chromewebdata" in content),
    )


def _page_response(
    url: str,
    content: bytes,
    responses: list[_NavigationResponse],
    navigation_status: object,
    max_bytes: int,
) -> Response:
    final = next(
        (item for item in reversed(responses) if item.url == url),
        responses[-1] if responses else None,
    )
    if final is None and (url == "about:blank" or not content.strip()):
        raise TransportError("Nodriver did not load a document")
    if len(content) > max_bytes:
        raise ResponseTooLargeError(f"response is larger than {max_bytes} bytes")
    status = final.status if final is not None else navigation_status
    if not isinstance(status, int) or status < _MIN_HTTP_STATUS:
        status = 200
    return Response(
        url=url,
        status=status,
        content=content,
        headers=lower_headers(final.headers) if final is not None else {},
    )


async def _navigation_status(
    tab: _Tab,
    responses: list[_NavigationResponse],
    wait_seconds: float,
) -> object:
    if responses:
        return 0
    return await asyncio.wait_for(
        tab.evaluate(
            "performance.getEntriesByType('navigation')[0]?.responseStatus || 0",
            return_by_value=True,
        ),
        timeout=wait_seconds,
    )


class NodriverFetcher:
    """Chrome transport controlled through Nodriver."""

    name = "nodriver"

    def __init__(  # noqa: PLR0913 -- transport launch options are independent settings
        self,
        *,
        timeout: float,
        max_bytes: int,
        proxy: str | None = None,
        mode: BrowserMode = BrowserMode.HEADLESS,
        browser_path: Path | None = None,
        sandbox: bool = True,
        challenge_wait: float = 5.0,
        manual_challenge_wait: float = 60.0,
        profile_dir: Path | None = None,
        window_size: str = "1440x900",
        args: Collection[str] = (),
        bypass: Collection[str] = (),
    ) -> None:
        try:
            _module()
        except ImportError as error:
            raise ConfigurationError(MISSING_EXTRA) from error
        self._timeout = timeout
        self._max_bytes = max_bytes
        self._proxy = proxy
        self._bypass = tuple(bypass)
        self._mode = mode
        self._browser_path = browser_path
        self._sandbox = sandbox
        self._challenge_wait = challenge_wait
        self._manual_challenge_wait = manual_challenge_wait
        self._profile_dir = profile_dir
        self._window_size = window_size
        self._args = tuple(args)
        self._browser: _Browser | None = None
        self._opening = asyncio.Lock()

        # One challenged tab at a time is brought to the front of a visible browser.
        self._front = asyncio.Lock()

    async def _open(self) -> _Browser:
        async with self._opening:
            if self._browser is not None:
                return self._browser

            # Launching is a cost shared by every source of the lookup, not adapter time.
            async with pause_adapter_timeout():
                return await self._launch()

    async def _launch(self) -> _Browser:
        module = _module()

        if self._browser is None:
            args = [
                *proxy_args(self._proxy, self._bypass, "Nodriver"),
                *window_args(self._window_size, headless=self._mode is BrowserMode.HEADLESS),
                *([HIDDEN_SWITCH] if self._mode is BrowserMode.HIDDEN else []),
                *self._args,
            ]
            try:
                start = cast(Callable[..., Awaitable[_Browser]], vars(module)["start"])
                self._browser = await start(**self._start_options(module, args))
                if self._mode is BrowserMode.HIDDEN:
                    await self._keep_profile(self._browser, module)
            except FileNotFoundError as error:
                raise ConfigurationError(MISSING_BROWSER) from error
            except (OSError, RuntimeError) as error:
                raise TransportError(f"browser launch failed: {error}") from error
        return self._browser

    def _start_options(self, module: object, args: list[str]) -> dict[str, object]:
        options: dict[str, object] = {
            "headless": self._mode is BrowserMode.HEADLESS,
            "browser_args": args,
        }
        if self._browser_path is not None:
            options["browser_executable_path"] = str(self._browser_path)
        if self._profile_dir is not None:
            options["user_data_dir"] = str(self._profile_dir)
        if not self._sandbox:
            options["sandbox"] = False
        if self._mode is BrowserMode.HIDDEN:
            return {"config": _hidden_config(module, options)}
        return options

    async def fetch(self, request: Request) -> Response:
        """Load a document and return its rendered HTML and final navigation status."""
        module = _module()

        if request.method != "GET":
            raise SourceError(f"the Nodriver transport cannot send {request.method} requests")
        browser = await self._open()
        protocol_error = cast(type[Exception], vars(module)["ProtocolException"])
        try:
            tab = await self._new_tab(browser, module)
        except protocol_error as error:
            raise TransportError(f"Nodriver could not open a tab: {error}") from error
        responses: list[_NavigationResponse] = []

        def record(event: object) -> None:
            received = cast(_ResponseEvent, event)
            if received.type_.value == "Document":
                responses.append(received.response)

        cdp = vars(vars(module)["cdp"])
        network = vars(cdp["network"])
        navigate = vars(cdp["page"])["navigate"]
        tab.add_handler(network["ResponseReceived"], record)
        try:
            await asyncio.wait_for(tab.send(network["enable"]()), timeout=self._timeout)
            await asyncio.wait_for(tab.send(navigate(request.full_url)), timeout=self._timeout)
            response = await self._ready_response(tab, request, responses)
        except (TimeoutError, OSError, RuntimeError, protocol_error) as error:
            raise TransportError(f"{type(error).__name__}: {error}") from error
        finally:
            await tab.close()
        return response

    async def _keep_profile(self, browser: _Browser, module: object) -> None:
        """Open a hidden target that stays open while the browser runs.

        Without a window, the browser drops its profile when its last page closes and then
        refuses to create hidden targets.
        """
        target = vars(vars(vars(module)["cdp"])["target"])
        await browser.send(target["create_target"]("about:blank", hidden=True))

    async def _new_tab(self, browser: _Browser, module: object) -> _Tab:
        """Open a tab; a hidden browser opens a hidden target, which has no window."""
        if self._mode is not BrowserMode.HIDDEN:
            return await browser.get("about:blank", new_tab=True)
        cdp = vars(vars(module)["cdp"])
        target_id = await browser.send(
            vars(cdp["target"])["create_target"]("about:blank", hidden=True),
        )
        await browser.update_targets()
        tab = next(tab for tab in browser.targets if tab.target.target_id == target_id)

        # Without a window the page measures 0x0 and has no focus; it gets the size the
        # window would have, on the real screen at its real scale.
        emulation = vars(cdp["emulation"])
        width, _, height = self._window_size.partition("x")
        await tab.send(emulation["set_focus_emulation_enabled"](enabled=True))
        await tab.send(
            emulation["set_device_metrics_override"](
                width=int(width),
                height=int(height),
                device_scale_factor=0,
                mobile=False,
            ),
        )
        return tab

    async def _ready_response(
        self,
        tab: _Tab,
        request: Request,
        responses: list[_NavigationResponse],
    ) -> Response:
        """Wait for the page to clear; a visible browser then asks the visitor for help."""
        response, ready = await self._poll(tab, request, responses, self._challenge_wait)
        if ready or self._mode is not BrowserMode.HEADED:
            return response
        challenge = detect_challenge(response.status, response.headers, response.content)
        if challenge not in SOLVABLE_CHALLENGES:
            return response
        async with pause_adapter_timeout(), self._front:
            await tab.bring_to_front()
            logger.warning(SOLVE_PROMPT, tab.url, self._manual_challenge_wait)
            response, _ = await self._poll(tab, request, responses, self._manual_challenge_wait)
        return response

    async def _poll(
        self,
        tab: _Tab,
        request: Request,
        responses: list[_NavigationResponse],
        wait: float,
    ) -> tuple[Response, bool]:
        """Return the page once it is ready or the wait ends, and whether it is ready."""
        deadline = asyncio.get_running_loop().time() + wait
        while True:
            content = (await asyncio.wait_for(tab.get_content(), timeout=self._timeout)).encode()
            if _chrome_error_page(content):
                final = responses[-1] if responses else None
                if final is None or final.status < _MIN_ERROR_STATUS:
                    raise TransportError("Chrome could not load the page")

                # Chrome shows its own page for an error status with an empty body.
                headers = lower_headers(final.headers)
                return Response(
                    url=final.url,
                    status=final.status,
                    content=b"",
                    headers=headers,
                ), True
            navigation_status = await _navigation_status(tab, responses, self._timeout)
            response = _page_response(
                tab.url,
                content,
                responses,
                navigation_status,
                self._max_bytes,
            )
            loading = (
                await asyncio.wait_for(
                    tab.evaluate("document.readyState", return_by_value=True),
                    timeout=self._timeout,
                )
                == "loading"
            )
            incomplete = loading or (
                request.required_marker is not None and request.required_marker not in content
            )
            if (
                not incomplete
                and detect_challenge(response.status, response.headers, content) is None
            ):
                return response, True
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                return response, False
            await asyncio.sleep(min(_POLL_SECONDS, remaining))

    async def aclose(self) -> None:
        """Stop the browser and discard its temporary profile."""
        if self._browser is not None:
            browser = self._browser
            process = browser._process
            await browser.aclose()
            browser.stop()
            if process is not None:
                await process.wait()
            await asyncio.sleep(0)
            self._browser = None
