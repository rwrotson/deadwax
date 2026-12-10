import asyncio
import json
import logging
import sys
import tempfile
import types
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import ANY

import pytest

from deadwax.core import ConfigurationError, SourceError
from deadwax.sources import HttpSettings
from deadwax.sources._http import (
    BrowserFetcher,
    BrowserMode,
    Request,
    ResponseTooLargeError,
    TransportError,
    identity,
    launch_proxy,
    solve,
)
from deadwax.sources._http import browser as browser_module
from deadwax.sources._http import client as client_module
from deadwax.sources._http import launch as launch_module


class FakeError(Exception):
    pass


@dataclass
class Scenario:
    """What the fake browser does; tests change it before fetching."""

    html: str = "<html>page</html>"
    html_sequence: list[str] = field(default_factory=list)
    statuses: list[int] = field(default_factory=lambda: [403, 200])
    launch_fails: bool = False
    launch_error: str = "Executable doesn't exist"
    close_fails: bool = False
    goto_fails: bool = False
    goto_error: str | None = None
    new_page_fails: bool = False
    page_close_fails: bool = False
    start_fails: bool = False
    contexts: list[FakeContext] = field(default_factory=list)
    ready_states: list[str] = field(default_factory=list)
    never_idle: bool = False
    launches: list[dict[str, object]] = field(default_factory=list)
    pages: list[FakePage] = field(default_factory=list)
    closed: list[str] = field(default_factory=list)
    fronts: list[FakePage] = field(default_factory=list)
    executable: str = sys.executable
    processes: list[FakeProcess] = field(default_factory=list)
    process_writes_port: bool = True
    process_exits: int | None = None
    process_ignores_close: bool = False
    connections: list[str] = field(default_factory=list)
    commands: list[tuple[str, object]] = field(default_factory=list)
    checkbox: dict[str, float] | None = None
    unreadable: bool = False
    mouse: list[tuple[str, float, float] | str] = field(default_factory=list)
    locators: list[str] = field(default_factory=list)

    # What the browser answers `identity`: its own User-Agent, and what a page reports of it.
    owner: object = None
    reported: object = None
    own_page_fails: bool = False
    reads: int = 0

    # Navigations and CDP commands, in their order.
    events: list[str] = field(default_factory=list)


@dataclass
class FakeRequest:
    navigation: bool

    def is_navigation_request(self) -> bool:
        return self.navigation


@dataclass
class FakeResponse:
    status: int
    request: FakeRequest
    frame: object

    async def all_headers(self) -> dict[str, str]:
        return {"content-type": "text/html", "x-status": str(self.status)}


@dataclass
class FakeMouse:
    scenario: Scenario

    async def move(self, x: float, y: float) -> None:
        self.scenario.mouse.append(("move", x, y))

    async def down(self) -> None:
        self.scenario.mouse.append("down")

    async def up(self) -> None:
        self.scenario.mouse.append("up")
        self.scenario.html = "<html>page</html>"


@dataclass
class FakeLocator:
    scenario: Scenario

    def frame_locator(self, selector: str) -> FakeLocator:
        self.scenario.locators.append(selector)
        return self

    def locator(self, selector: str) -> FakeLocator:
        self.scenario.locators.append(selector)
        return self

    @property
    def first(self) -> FakeLocator:
        return self

    async def count(self) -> int:
        return int(self.scenario.checkbox is not None)

    async def bounding_box(self, **options: object) -> dict[str, float] | None:
        box, self.scenario.checkbox = self.scenario.checkbox, None
        return box or None


class FakePage:
    def __init__(self, scenario: Scenario) -> None:
        self.scenario = scenario
        self.mouse = FakeMouse(scenario)
        self.frame_locator = FakeLocator(scenario).frame_locator
        self.main_frame = object()
        self.handlers: list[Callable[[FakeResponse], None]] = []
        self.url = "about:blank"
        self.closed = False

    def on(self, event: str, handler: Callable[[FakeResponse], None]) -> None:
        self.handlers.append(handler)

    async def goto(self, url: str, **options: object) -> None:
        if self.scenario.goto_fails or (self.scenario.own_page_fails and url == identity.OWN_PAGE):
            raise FakeError("net::ERR_CONNECTION_RESET")
        self.scenario.events.append(f"goto {url}")
        self.url = url
        responses = [
            FakeResponse(s, FakeRequest(navigation=True), self.main_frame)
            for s in self.scenario.statuses
        ]
        responses.insert(1, FakeResponse(200, FakeRequest(navigation=False), self.main_frame))
        responses.append(FakeResponse(500, FakeRequest(navigation=True), object()))
        for response in responses:
            for handler in self.handlers:
                handler(response)
        if self.scenario.goto_error is not None:
            raise FakeError(self.scenario.goto_error)

    async def wait_for_load_state(self, state: str, **options: object) -> None:
        if self.scenario.never_idle:
            raise FakeError("Timeout")

    async def bring_to_front(self) -> None:
        self.scenario.fronts.append(self)

    async def content(self) -> str:
        if self.scenario.html_sequence:
            return self.scenario.html_sequence.pop(0)
        return self.scenario.html

    async def evaluate(
        self,
        script: str,
        arguments: dict[str, object] | None = None,
    ) -> object:
        if arguments is None and script == identity.USER_AGENT:
            return self.scenario.owner
        if arguments is None and script == identity.READ:
            self.scenario.reads += 1
            return self.scenario.reported
        if arguments is None and self.scenario.unreadable:
            return None
        if arguments is None:
            state = self.scenario.ready_states.pop(0) if self.scenario.ready_states else "complete"
            return json.dumps([state == "loading", 0, self.url, 0])
        return {
            "url": arguments["url"],
            "status": 200,
            "content": '{"results": 1}',
            "headers": {"content-type": "application/json"},
        }

    async def close(self) -> None:
        self.closed = True
        if self.scenario.page_close_fails:
            raise FakeError("Target page, context or browser has been closed")


class FakeProcess:
    def __init__(self, scenario: Scenario, args: tuple[str, ...]) -> None:
        self.args = args
        self.returncode = scenario.process_exits
        self.exited = asyncio.Event()
        self.killed = False

    def exit(self, code: int) -> None:
        self.returncode = code
        self.exited.set()

    def kill(self) -> None:
        self.killed = True
        self.exit(-9)

    async def wait(self) -> int:
        await self.exited.wait()
        assert self.returncode is not None
        return self.returncode


@dataclass
class FakePageEvent:
    scenario: Scenario

    @property
    async def value(self) -> FakePage:
        return self.scenario.pages[-1]


@dataclass
class FakeContext:
    scenario: Scenario
    on_close: Callable[[object], None] | None = None
    crashed: bool = False

    def __post_init__(self) -> None:
        self.scenario.contexts.append(self)

    def on(self, event: str, handler: Callable[[object], None]) -> None:
        assert event == "close"
        self.on_close = handler

    def crash(self) -> None:
        self.crashed = True
        if self.on_close is not None:
            self.on_close(self)

    async def new_page(self) -> FakePage:
        if self.crashed or self.scenario.new_page_fails:
            raise FakeError("Target page, context or browser has been closed")
        page = FakePage(self.scenario)
        self.scenario.pages.append(page)
        return page

    async def new_cdp_session(self, page: FakePage) -> FakeSession:
        return FakeSession(self.scenario)

    @asynccontextmanager
    async def expect_page(self, **options: object) -> AsyncIterator[FakePageEvent]:
        yield FakePageEvent(self.scenario)

    async def close(self) -> None:
        self.scenario.closed.append("context")
        if self.scenario.close_fails:
            raise FakeError("driver connection closed")


@dataclass
class FakeSession:
    scenario: Scenario

    async def send(self, method: str, params: object = None) -> object:
        self.scenario.commands.append((method, params))
        self.scenario.events.append(method)
        if method == "Target.createTarget":
            self.scenario.pages.append(FakePage(self.scenario))
        if method == "Browser.close" and not self.scenario.process_ignores_close:
            self.scenario.processes[-1].exit(0)
        return {}


@dataclass
class FakeBrowser:
    scenario: Scenario

    @property
    def contexts(self) -> list[FakeContext]:
        return [FakeContext(self.scenario)]

    async def new_browser_cdp_session(self) -> FakeSession:
        return FakeSession(self.scenario)

    async def close(self) -> None:
        self.scenario.closed.append("browser")


@dataclass
class FakeChromium:
    scenario: Scenario

    @property
    def executable_path(self) -> str:
        return self.scenario.executable

    async def connect_over_cdp(self, endpoint: str, **options: object) -> FakeBrowser:
        self.scenario.connections.append(endpoint)
        return FakeBrowser(self.scenario)

    async def launch_persistent_context(self, **options: object) -> FakeContext:
        await asyncio.sleep(0)
        self.scenario.launches.append(options)
        if self.scenario.launch_fails:
            raise FakeError(self.scenario.launch_error)
        return FakeContext(self.scenario)


@dataclass
class FakePlaywright:
    scenario: Scenario

    @property
    def chromium(self) -> FakeChromium:
        return FakeChromium(self.scenario)

    async def stop(self) -> None:
        self.scenario.closed.append("playwright")


@pytest.fixture
def scenario(monkeypatch: pytest.MonkeyPatch) -> Iterator[Scenario]:
    state = Scenario()
    profiles: list[tempfile.TemporaryDirectory[str]] = []

    def tracked_directory(
        *,
        prefix: str,
        ignore_cleanup_errors: bool,
    ) -> tempfile.TemporaryDirectory[str]:
        directory = tempfile.TemporaryDirectory(
            prefix=prefix,
            ignore_cleanup_errors=ignore_cleanup_errors,
        )
        profiles.append(directory)
        return directory

    class Manager:
        async def start(self) -> FakePlaywright:
            if state.start_fails:
                raise OSError("no driver")
            return FakePlaywright(state)

    async def start_process(executable: str, *args: str, **options: object) -> FakeProcess:
        process = FakeProcess(state, (executable, *args))
        state.processes.append(process)
        profile = Path(
            next(arg for arg in args if arg.startswith("--user-data-dir=")).partition("=")[2]
        )
        if state.process_writes_port:
            (profile / "DevToolsActivePort").write_text("9222\n/devtools/browser/x\n")
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", start_process)
    api = types.ModuleType("patchright.async_api")
    api.Error = FakeError  # type: ignore[attr-defined]
    api.async_playwright = Manager  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "patchright", types.ModuleType("patchright"))
    monkeypatch.setitem(sys.modules, "patchright.async_api", api)

    # A browser the test does not close must not leave a profile that warns when collected.
    monkeypatch.setattr(
        browser_module,
        "tempfile",
        SimpleNamespace(TemporaryDirectory=tracked_directory),
    )
    yield state
    for directory in profiles:
        directory.cleanup()


CHALLENGE = "<html><title>Just a moment...</title></html>"
PAGE = Request("GET", "https://www.discogs.com/release/1-reviews", (("page", "2"),))


def launch(**changes: object) -> dict[str, object]:
    """Return the launch options of a headless temporary profile, with `changes` applied."""
    options: dict[str, object] = {
        "user_data_dir": ANY,
        "channel": "chromium",
        "headless": True,
        "no_viewport": True,
        "args": ["--window-size=1440,900", "--screen-info={1440x900}"],
        "chromium_sandbox": True,
    }
    return options | changes


@pytest.mark.asyncio
async def test_page_keeps_the_browser_own_identity(scenario: Scenario) -> None:
    fetcher = BrowserFetcher(timeout=5, max_bytes=100)

    first = await fetcher.fetch(PAGE)
    scenario.never_idle = True
    second = await fetcher.fetch(PAGE)
    await fetcher.aclose()
    await fetcher.aclose()

    assert first.status == second.status == 200
    assert first.url == "https://www.discogs.com/release/1-reviews?page=2"
    assert first.text == "<html>page</html>"
    assert first.headers["x-status"] == "200"
    assert scenario.launches == [launch()]
    assert scenario.commands == []
    assert scenario.reads == 0
    assert all(page.closed for page in scenario.pages)
    assert scenario.closed == ["context", "playwright"]


@pytest.mark.asyncio
async def test_page_without_navigation_fails(scenario: Scenario) -> None:
    scenario.statuses = []
    fetcher = BrowserFetcher(timeout=5, max_bytes=100)

    with pytest.raises(TransportError, match="did not receive a document response"):
        await fetcher.fetch(PAGE)


@pytest.mark.asyncio
async def test_navigation_errors_and_size_limit(scenario: Scenario) -> None:
    fetcher = BrowserFetcher(timeout=5, max_bytes=5)

    with pytest.raises(ResponseTooLargeError):
        await fetcher.fetch(PAGE)
    scenario.goto_fails = True
    with pytest.raises(TransportError, match="ERR_CONNECTION_RESET"):
        await fetcher.fetch(PAGE)
    with pytest.raises(SourceError, match="cannot send PUT"):
        await fetcher.fetch(Request("PUT", "https://x"))

    assert all(page.closed for page in scenario.pages)


@pytest.mark.asyncio
async def test_post_uses_browser_page_and_returns_api_response(scenario: Scenario) -> None:
    fetcher = BrowserFetcher(timeout=5, max_bytes=100)

    response = await fetcher.fetch(
        Request("POST", "https://example.com/search", body=b"id=0"),
    )

    assert response.status == 200
    assert response.json() == {"results": 1}
    assert scenario.pages[0].closed


@pytest.mark.asyncio
async def test_missing_chromium_is_a_configuration_error(scenario: Scenario) -> None:
    scenario.launch_fails = True
    fetcher = client_module._browser(HttpSettings(), None)

    with pytest.raises(ConfigurationError, match="patchright install chromium"):
        await fetcher.fetch(PAGE)

    profile = scenario.launches[0]["user_data_dir"]
    assert scenario.closed == ["playwright"]
    assert isinstance(profile, str)
    assert not await asyncio.to_thread(Path(profile).exists)


def test_missing_extra_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "patchright", None)

    with pytest.raises(ConfigurationError, match=r"deadwax\[browser\]"):
        BrowserFetcher(timeout=5, max_bytes=5)


@pytest.mark.asyncio
async def test_chromium_is_launched_with_the_proxy_and_its_bypass_list(
    scenario: Scenario,
    page_report: Callable[..., str],
) -> None:
    scenario.reported = page_report()
    settings = HttpSettings(proxy_bypass=("a.example", ".b.example"))
    fetcher = client_module._browser(settings, "http://proxy.example:8080")

    await fetcher.fetch(PAGE)
    await fetcher.aclose()

    assert scenario.launches == [
        launch(
            proxy={
                "server": "http://proxy.example:8080",
                "bypass": "a.example,.b.example",
            },
        ),
    ]


@pytest.mark.asyncio
async def test_switches_window_size_and_sandbox_reach_the_browser(
    scenario: Scenario,
    page_report: Callable[..., str],
) -> None:
    scenario.reported = page_report()
    settings = HttpSettings(
        patchright_sandbox=False,
        browser_window_size="1280x720",
        browser_args=("--disable-features=Translate", "--lang=en-US"),
    )
    fetcher = client_module._browser(settings, None)

    await fetcher.fetch(PAGE)
    await fetcher.aclose()

    assert scenario.launches == [
        launch(
            chromium_sandbox=False,
            args=[
                "--window-size=1280,720",
                "--screen-info={1280x720}",
                "--disable-features=Translate",
                "--lang=en-US",
            ],
        ),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("channel", ["chromium", "chrome"])
async def test_a_temporary_profile_is_removed_after_the_lookup(
    scenario: Scenario,
    channel: str,
) -> None:
    fetcher = BrowserFetcher(timeout=5, max_bytes=100, channel=channel, mode=BrowserMode.HEADED)

    await fetcher.fetch(PAGE)
    profile = scenario.launches[0]["user_data_dir"]
    await fetcher.aclose()

    assert scenario.launches == [
        launch(channel=channel, headless=False, args=["--window-size=1440,900"]),
    ]
    assert scenario.closed == ["context", "playwright"]
    assert isinstance(profile, str)
    assert not await asyncio.to_thread(Path(profile).exists)


@pytest.mark.asyncio
async def test_an_explicit_profile_is_kept(scenario: Scenario, tmp_path: Path) -> None:
    profile = tmp_path / "browser-profile"
    fetcher = BrowserFetcher(timeout=5, max_bytes=100, profile_dir=profile)

    await fetcher.fetch(PAGE)
    await fetcher.aclose()

    assert scenario.launches == [launch(user_data_dir=str(profile))]
    assert fetcher._profile is None


@pytest.mark.asyncio
async def test_browser_waits_for_required_page_state(scenario: Scenario) -> None:
    scenario.html_sequence = ["<html>loading</html>", "<html>READY</html>"]
    fetcher = BrowserFetcher(timeout=5, max_bytes=100, challenge_wait=1)

    response = await fetcher.fetch(
        Request("GET", PAGE.url, required_marker=b"READY"),
    )

    assert response.text == "<html>READY</html>"


@pytest.mark.asyncio
async def test_browser_waits_for_aws_waf_page_to_clear(scenario: Scenario) -> None:
    scenario.html_sequence = [
        "<script>window.awsWafCookieDomainList = [];</script>",
        "<html>ready</html>",
    ]
    fetcher = BrowserFetcher(timeout=5, max_bytes=100, challenge_wait=1)

    response = await fetcher.fetch(PAGE)

    assert response.text == "<html>ready</html>"


@pytest.mark.asyncio
async def test_driver_close_error_does_not_mask_navigation_error(scenario: Scenario) -> None:
    scenario.goto_fails = True
    scenario.close_fails = True
    fetcher = BrowserFetcher(timeout=5, max_bytes=100, channel="chrome")

    with pytest.raises(TransportError, match="ERR_CONNECTION_RESET"):
        await fetcher.fetch(PAGE)
    await fetcher.aclose()

    assert scenario.closed == ["context", "playwright"]


@pytest.mark.asyncio
async def test_browser_returns_incomplete_page_when_wait_expires(scenario: Scenario) -> None:
    fetcher = BrowserFetcher(timeout=5, max_bytes=100, challenge_wait=0)

    response = await fetcher.fetch(Request("GET", PAGE.url, required_marker=b"MISSING"))

    assert b"MISSING" not in response.content


@pytest.mark.parametrize(
    ("proxy", "bypass", "expected"),
    [
        (None, (), {}),
        (None, ("a.example",), {}),
        ("direct", (), {"args": ["--no-proxy-server"]}),
        ("direct", ("a.example",), {"args": ["--no-proxy-server"]}),
        ("http://proxy.example:8080", (), {"proxy": {"server": "http://proxy.example:8080"}}),
        (
            "http://proxy.example:8080",
            ("a.example", ".b.example"),
            {"proxy": {"server": "http://proxy.example:8080", "bypass": "a.example,.b.example"}},
        ),
        (
            "https://us%40r:p%3Ass@[::1]:3128",
            (),
            {"proxy": {"server": "https://[::1]:3128", "username": "us@r", "password": "p:ss"}},
        ),
    ],
)
def test_launch_proxy(
    proxy: str | None,
    bypass: tuple[str, ...],
    expected: dict[str, object],
) -> None:
    assert launch_proxy(proxy, bypass) == expected


@pytest.mark.asyncio
async def test_concurrent_first_fetches_launch_one_browser(scenario: Scenario) -> None:
    fetcher = BrowserFetcher(timeout=5, max_bytes=100)

    await asyncio.gather(fetcher.fetch(PAGE), fetcher.fetch(PAGE))

    assert len(scenario.launches) == 1
    assert len(scenario.pages) == 2


@pytest.mark.asyncio
async def test_other_launch_failures_are_transport_errors(scenario: Scenario) -> None:
    scenario.launch_fails = True
    scenario.launch_error = "ProcessSingleton: the profile is already in use"
    fetcher = BrowserFetcher(timeout=5, max_bytes=100)

    with pytest.raises(TransportError, match="browser launch failed: ProcessSingleton"):
        await fetcher.fetch(PAGE)


@pytest.mark.asyncio
async def test_visible_browser_brings_a_challenge_to_the_front(
    scenario: Scenario,
    caplog: pytest.LogCaptureFixture,
) -> None:
    scenario.html_sequence = [CHALLENGE, CHALLENGE, "<html>solved</html>"]
    fetcher = BrowserFetcher(
        timeout=5,
        max_bytes=100,
        mode=BrowserMode.HEADED,
        challenge_wait=0,
        manual_challenge_wait=1,
    )

    with caplog.at_level(logging.WARNING, logger="deadwax.sources._http.browser"):
        response = await fetcher.fetch(PAGE)

    assert response.text == "<html>solved</html>"
    assert scenario.fronts == scenario.pages
    assert "solve the challenge in the browser window" in caplog.text


@pytest.mark.asyncio
async def test_challenged_pages_take_the_front_one_at_a_time(scenario: Scenario) -> None:
    scenario.html = CHALLENGE
    fetcher = BrowserFetcher(
        timeout=5,
        max_bytes=100,
        mode=BrowserMode.HEADED,
        challenge_wait=0,
        manual_challenge_wait=0.05,
    )
    started = asyncio.get_running_loop().time()

    await asyncio.gather(fetcher.fetch(PAGE), fetcher.fetch(PAGE))

    assert len(scenario.fronts) == 2
    assert asyncio.get_running_loop().time() - started >= 0.1


@pytest.mark.asyncio
async def test_headless_browser_does_not_ask_for_help(scenario: Scenario) -> None:
    scenario.html = CHALLENGE
    fetcher = BrowserFetcher(timeout=5, max_bytes=100, challenge_wait=0)

    response = await fetcher.fetch(PAGE)

    assert response.text == CHALLENGE
    assert scenario.fronts == []


@pytest.mark.asyncio
async def test_an_error_status_without_a_page_is_returned(scenario: Scenario) -> None:
    scenario.statuses = [403]
    scenario.goto_error = "net::ERR_HTTP_RESPONSE_CODE_FAILURE at https://rateyourmusic.com/"
    fetcher = BrowserFetcher(timeout=5, max_bytes=100)

    response = await fetcher.fetch(PAGE)

    assert response.status == 403
    assert response.content == b""
    assert scenario.pages[0].closed


@pytest.mark.asyncio
async def test_other_navigation_errors_stay_transport_errors(scenario: Scenario) -> None:
    scenario.goto_error = "net::ERR_NAME_NOT_RESOLVED"
    fetcher = BrowserFetcher(timeout=5, max_bytes=100)

    with pytest.raises(TransportError, match="ERR_NAME_NOT_RESOLVED"):
        await fetcher.fetch(PAGE)


@pytest.mark.asyncio
async def test_only_the_launch_is_kept_out_of_the_adapter_timeout(
    scenario: Scenario,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pauses: list[str] = []

    @asynccontextmanager
    async def pause() -> AsyncIterator[None]:
        pauses.append("paused")
        yield

    monkeypatch.setattr(browser_module, "pause_adapter_timeout", pause)
    fetcher = BrowserFetcher(timeout=5, max_bytes=100)

    await fetcher.fetch(PAGE)
    await fetcher.fetch(PAGE)

    assert pauses == ["paused"]
    assert len(scenario.launches) == 1


@pytest.mark.asyncio
async def test_a_document_still_loading_is_not_ready(scenario: Scenario) -> None:
    scenario.ready_states = ["loading", "complete"]
    fetcher = BrowserFetcher(timeout=5, max_bytes=100, challenge_wait=1)

    response = await fetcher.fetch(PAGE)

    assert response.text == "<html>page</html>"
    assert scenario.ready_states == []


@pytest.mark.asyncio
async def test_a_refusal_is_not_offered_for_solving(scenario: Scenario) -> None:
    scenario.statuses = [403]
    scenario.html = "<html><a href='https://errors.edgesuite.net/x'>Access Denied</a></html>"
    fetcher = BrowserFetcher(timeout=5, max_bytes=1000, mode=BrowserMode.HEADED, challenge_wait=0)

    response = await fetcher.fetch(PAGE)

    assert response.status == 403
    assert scenario.fronts == []


HIDDEN = BrowserMode.HIDDEN


@pytest.mark.asyncio
async def test_a_hidden_browser_starts_without_a_window_and_attaches(
    scenario: Scenario,
    tmp_path: Path,
) -> None:
    profile = tmp_path / "profile"
    profile.mkdir()
    (profile / "DevToolsActivePort").write_text("1\n")
    fetcher = BrowserFetcher(timeout=5, max_bytes=100, mode=HIDDEN, profile_dir=profile)

    response = await fetcher.fetch(PAGE)
    await fetcher.aclose()

    [process] = scenario.processes
    assert process.args == (
        sys.executable,
        f"--user-data-dir={profile}",
        "--remote-debugging-port=0",
        "--no-startup-window",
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
        "--window-size=1440,900",
    )
    assert scenario.launches == []
    assert scenario.connections == ["http://127.0.0.1:9222"]
    assert response.text == "<html>page</html>"
    assert scenario.commands == [
        ("Target.createTarget", browser_module.HIDDEN_WINDOW),
        ("Target.createTarget", browser_module.HIDDEN_TAB),
        ("Browser.close", None),
    ]
    window, page = scenario.pages
    assert page.closed
    assert not window.closed
    assert scenario.closed == ["browser", "playwright"]
    assert process.returncode == 0
    assert not process.killed


@pytest.mark.asyncio
async def test_a_hidden_browser_passes_its_launch_options_as_switches(scenario: Scenario) -> None:
    fetcher = BrowserFetcher(
        timeout=5,
        max_bytes=100,
        mode=HIDDEN,
        proxy="http://proxy.test:8080",
        bypass=["example.com"],
        sandbox=False,
        args=["--lang=en-GB"],
    )

    await fetcher.fetch(PAGE)
    await fetcher.aclose()

    assert scenario.processes[0].args[-5:] == (
        "--no-sandbox",
        "--window-size=1440,900",
        "--proxy-server=http://proxy.test:8080",
        "--proxy-bypass-list=example.com",
        "--lang=en-GB",
    )


@pytest.mark.asyncio
async def test_a_hidden_browser_neither_takes_the_front_nor_asks_for_help(
    scenario: Scenario,
    caplog: pytest.LogCaptureFixture,
) -> None:
    scenario.html = CHALLENGE
    fetcher = BrowserFetcher(timeout=5, max_bytes=100, mode=HIDDEN, challenge_wait=0)

    with caplog.at_level(logging.WARNING, logger="deadwax.sources._http.browser"):
        response = await fetcher.fetch(PAGE)
    await fetcher.aclose()

    assert response.text == CHALLENGE
    assert scenario.fronts == []
    assert "solve the challenge" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("changes", "error", "message"),
    [
        ({"process_exits": 21}, TransportError, "Chrome exited with status 21"),
        ({"process_writes_port": False}, TransportError, "opened no debugging port"),
        ({"executable": "/nonexistent/chrome"}, ConfigurationError, "not installed"),
    ],
)
async def test_a_hidden_launch_failure_is_reported(
    scenario: Scenario,
    changes: dict[str, object],
    error: type[Exception],
    message: str,
) -> None:
    for name, value in changes.items():
        setattr(scenario, name, value)
    fetcher = BrowserFetcher(timeout=0.3, max_bytes=100, mode=HIDDEN)

    with pytest.raises(error, match=message):
        await fetcher.fetch(PAGE)

    assert scenario.closed == ["playwright"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("channel", "proxy", "message"),
    [
        ("chrome", None, "only the bundled Chromium"),
        ("chromium", "http://user:secret@proxy.test:8080", "authenticated HTTP proxy"),
    ],
)
async def test_a_hidden_browser_rejects_what_it_cannot_launch(
    scenario: Scenario,
    channel: str,
    proxy: str | None,
    message: str,
) -> None:
    fetcher = BrowserFetcher(timeout=5, max_bytes=100, mode=HIDDEN, channel=channel, proxy=proxy)

    with pytest.raises(ConfigurationError, match=message):
        await fetcher.fetch(PAGE)

    assert scenario.processes == []


@pytest.mark.asyncio
async def test_a_hidden_browser_that_does_not_exit_is_killed(
    scenario: Scenario,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(launch_module, "EXIT_SECONDS", 0.01)
    scenario.process_ignores_close = True
    fetcher = BrowserFetcher(timeout=5, max_bytes=100, mode=HIDDEN)

    await fetcher.fetch(PAGE)
    await fetcher.aclose()

    assert scenario.processes[0].killed


@pytest.fixture
def still(monkeypatch: pytest.MonkeyPatch) -> None:
    """Treat a page as static at once and skip the pauses of the mouse."""
    monkeypatch.setattr(solve.Wait.__init__, "__defaults__", (0.0, True))
    monkeypatch.setattr(solve, "MOUSE_STEP_SECONDS", 0.0)
    monkeypatch.setattr(solve, "CLICK_SECONDS", 0.0)
    monkeypatch.setattr(solve, "POLL_SECONDS", 0.001)


@pytest.mark.asyncio
@pytest.mark.usefixtures("still")
async def test_a_hidden_browser_clicks_the_turnstile_checkbox(
    scenario: Scenario,
    caplog: pytest.LogCaptureFixture,
) -> None:
    scenario.html = CHALLENGE
    scenario.checkbox = {"x": 281.0, "y": 324.5, "width": 168.0, "height": 24.0}
    fetcher = BrowserFetcher(timeout=5, max_bytes=100, mode=HIDDEN, auto_solve=True)

    with caplog.at_level(logging.DEBUG, logger="deadwax.sources._http.browser"):
        response = await fetcher.fetch(PAGE)
    await fetcher.aclose()

    assert response.text == "<html>page</html>"
    assert scenario.locators == [browser_module._WIDGET, "input[type=checkbox]"]
    assert scenario.mouse[-3:] == [("move", 293.0, 336.5), "down", "up"]
    assert len(scenario.mouse) == solve.MOUSE_STEPS + 2
    assert scenario.fronts == []
    assert "http.solve" in caplog.text


@pytest.mark.asyncio
@pytest.mark.usefixtures("still")
async def test_a_headless_browser_does_not_click(scenario: Scenario) -> None:
    scenario.html = CHALLENGE
    scenario.checkbox = {"x": 281.0, "y": 324.5, "width": 168.0, "height": 24.0}
    fetcher = BrowserFetcher(timeout=5, max_bytes=100, auto_solve=True)

    response = await fetcher.fetch(PAGE)
    await fetcher.aclose()

    assert response.text == CHALLENGE
    assert scenario.mouse == []


@pytest.mark.asyncio
@pytest.mark.usefixtures("still")
async def test_a_checkbox_without_a_position_is_not_clicked(scenario: Scenario) -> None:
    scenario.html = CHALLENGE
    scenario.checkbox = {}
    fetcher = BrowserFetcher(
        timeout=5,
        max_bytes=100,
        mode=HIDDEN,
        auto_solve=True,
        challenge_wait=0.05,
    )

    response = await fetcher.fetch(PAGE)
    await fetcher.aclose()

    assert response.text == CHALLENGE
    assert scenario.mouse == []


@pytest.mark.asyncio
async def test_a_page_whose_document_cannot_be_read_fails(scenario: Scenario) -> None:
    scenario.unreadable = True
    fetcher = BrowserFetcher(timeout=0.05, max_bytes=100)

    with pytest.raises(TransportError, match=r"did not finish loading within 0\.05 s"):
        await fetcher.fetch(PAGE)
    await fetcher.aclose()


@pytest.mark.asyncio
async def test_a_document_still_parsing_after_the_timeout_is_read_as_it_is(
    scenario: Scenario,
) -> None:
    scenario.ready_states = ["loading"] * 1000
    fetcher = BrowserFetcher(timeout=0.05, max_bytes=100)

    response = await fetcher.fetch(PAGE)
    await fetcher.aclose()

    assert response.text == "<html>page</html>"


MASKED = HttpSettings(browser_mask_headless=True)


def decoded(report: str) -> identity.PageIdentity:
    seen = identity.decode(report)
    assert seen is not None
    return seen


def emulations(scenario: Scenario) -> list[tuple[str, object]]:
    return [command for command in scenario.commands if command[0].startswith("Emulation")]


@pytest.mark.asyncio
async def test_a_masked_headless_browser_presents_its_own_identity(
    scenario: Scenario,
    page_report: Callable[..., str],
) -> None:
    scenario.reported = page_report()
    fetcher = client_module._browser(MASKED, None)

    first = await fetcher.fetch(PAGE)
    second = await fetcher.fetch(PAGE)
    await fetcher.aclose()

    masked = identity.unheadless(decoded(page_report()))
    page, scratch, other = scenario.pages
    assert (first.text, second.text) == ("<html>page</html>", "<html>page</html>")
    assert scratch.closed
    assert scratch.url == identity.OWN_PAGE
    assert page.closed
    assert other.closed
    assert scenario.launches == [launch()]
    assert scenario.reads == 1
    assert scenario.events == [
        f"goto {identity.OWN_PAGE}",
        "Emulation.setUserAgentOverride",
        f"goto {PAGE.full_url}",
        "Emulation.setUserAgentOverride",
        f"goto {PAGE.full_url}",
    ]
    assert (
        emulations(scenario) == [("Emulation.setUserAgentOverride", identity.override(masked))] * 2
    )


@pytest.mark.asyncio
async def test_a_masked_headless_browser_presents_the_identity_its_profile_kept(
    scenario: Scenario,
    tmp_path: Path,
    page_report: Callable[..., str],
) -> None:
    profile = tmp_path / "profile"
    kept = decoded(page_report(windowed=True))
    identity.store(profile, kept)
    scenario.owner = json.loads(page_report())["userAgent"]
    scenario.reported = page_report()
    settings = HttpSettings(browser_mask_headless=True, patchright_profile_dir=profile)
    fetcher = client_module._browser(settings, None)

    await fetcher.fetch(PAGE)
    await fetcher.aclose()

    page, scratch = scenario.pages
    assert page.closed
    assert scratch.closed
    assert scratch.url == "about:blank"  # the browser's own page is not loaded
    assert scenario.reads == 0
    assert scenario.events == ["Emulation.setUserAgentOverride", f"goto {PAGE.full_url}"]
    assert emulations(scenario) == [("Emulation.setUserAgentOverride", identity.override(kept))]
    assert scenario.launches == [launch(user_data_dir=str(profile))]
    assert identity.load(profile) == kept


@pytest.mark.asyncio
async def test_the_identity_of_another_browser_gives_way_to_the_browser_s_own(
    scenario: Scenario,
    tmp_path: Path,
    page_report: Callable[..., str],
) -> None:
    profile = tmp_path / "profile"
    identity.store(
        profile,
        decoded(
            page_report(windowed=True, userAgent="Mozilla/5.0 (Windows NT 10.0) Chrome/155.0.0.0")
        ),
    )
    scenario.owner = json.loads(page_report())["userAgent"]
    scenario.reported = page_report()
    settings = HttpSettings(browser_mask_headless=True, patchright_profile_dir=profile)
    fetcher = client_module._browser(settings, None)

    await fetcher.fetch(PAGE)

    assert scenario.launches == [launch(user_data_dir=str(profile))]
    assert not (profile / identity.IDENTITY_FILE).exists()
    own = identity.unheadless(decoded(page_report()))
    assert emulations(scenario) == [("Emulation.setUserAgentOverride", identity.override(own))]


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["no identity", "own page fails"])
async def test_a_headless_browser_whose_own_identity_cannot_be_read_is_not_masked(
    scenario: Scenario,
    caplog: pytest.LogCaptureFixture,
    page_report: Callable[..., str],
    case: str,
) -> None:
    scenario.own_page_fails = case == "own page fails"
    scenario.reported = None
    fetcher = client_module._browser(MASKED, None)

    with caplog.at_level(logging.WARNING, logger="deadwax.sources._http.browser"):
        response = await fetcher.fetch(PAGE)
    await fetcher.aclose()

    page, scratch = scenario.pages
    assert page.closed
    assert scratch.closed
    assert response.text == "<html>page</html>"
    assert emulations(scenario) == []
    assert scenario.reads == (1 if case == "no identity" else 0)
    assert scratch.closed
    assert "headless Patchright is not masked" in caplog.text


@pytest.mark.asyncio
async def test_a_browser_post_is_masked_before_its_origin_loads(
    scenario: Scenario,
    page_report: Callable[..., str],
) -> None:
    scenario.reported = page_report()
    fetcher = client_module._browser(MASKED, None)

    response = await fetcher.fetch(Request("POST", "https://example.com/search", body=b"id=0"))

    assert response.json() == {"results": 1}
    assert scenario.events == [
        f"goto {identity.OWN_PAGE}",
        "Emulation.setUserAgentOverride",
        "goto https://example.com/",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [BrowserMode.HEADED, HIDDEN])
async def test_a_windowed_browser_keeps_what_its_page_reports_of_it(
    scenario: Scenario,
    tmp_path: Path,
    page_report: Callable[..., str],
    mode: BrowserMode,
) -> None:
    profile = tmp_path / "profile"
    profile.mkdir()
    scenario.reported = page_report(windowed=True)
    settings = HttpSettings(browser_mask_headless=True, patchright_profile_dir=profile)
    fetcher = client_module._browser(settings.model_copy(update=mode.settings()), None)

    await fetcher.fetch(PAGE)
    await fetcher.fetch(PAGE)
    await fetcher.aclose()

    assert identity.load(profile) == decoded(page_report(windowed=True))
    assert scenario.reads == 1
    assert emulations(scenario) == []


@pytest.mark.asyncio
async def test_a_windowed_browser_keeps_nothing_from_an_insecure_page(
    scenario: Scenario,
    tmp_path: Path,
    page_report: Callable[..., str],
) -> None:
    profile = tmp_path / "profile"
    scenario.reported = None
    fetcher = BrowserFetcher(timeout=5, max_bytes=100, mode=BrowserMode.HEADED, profile_dir=profile)

    await fetcher.fetch(PAGE)
    await fetcher.fetch(PAGE)

    assert scenario.reads == 2
    assert not (profile / identity.IDENTITY_FILE).exists()


@pytest.mark.asyncio
async def test_a_temporary_profile_keeps_no_identity(
    scenario: Scenario,
    page_report: Callable[..., str],
) -> None:
    scenario.reported = page_report(windowed=True)
    fetcher = BrowserFetcher(timeout=5, max_bytes=100, mode=BrowserMode.HEADED)

    await fetcher.fetch(PAGE)

    assert scenario.reads == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [BrowserMode.HEADLESS, HIDDEN])
async def test_a_crashed_browser_is_relaunched_once(
    scenario: Scenario,
    mode: BrowserMode,
) -> None:
    fetcher = BrowserFetcher(timeout=5, max_bytes=100, mode=mode)
    await fetcher.fetch(PAGE)
    assert fetcher._profile is not None
    profile = Path(fetcher._profile.name)

    scenario.contexts[-1].crash()
    responses = await asyncio.gather(fetcher.fetch(PAGE), fetcher.fetch(PAGE))

    assert [response.status for response in responses] == [200, 200]
    assert len(scenario.launches) + len(scenario.processes) == 2
    assert not await asyncio.to_thread(profile.exists)
    assert "playwright" in scenario.closed
    await fetcher.aclose()


@pytest.mark.asyncio
async def test_a_page_error_keeps_the_browser(scenario: Scenario) -> None:
    fetcher = BrowserFetcher(timeout=5, max_bytes=100)
    scenario.goto_fails = True
    with pytest.raises(TransportError):
        await fetcher.fetch(PAGE)

    scenario.goto_fails = False
    await fetcher.fetch(PAGE)

    assert len(scenario.launches) == 1
    assert scenario.closed == []


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["GET", "POST"])
async def test_a_page_that_cannot_be_opened_is_a_transport_error(
    scenario: Scenario,
    method: str,
) -> None:
    scenario.new_page_fails = True
    fetcher = BrowserFetcher(timeout=5, max_bytes=100)

    with pytest.raises(TransportError, match="has been closed"):
        await fetcher.fetch(Request(method, PAGE.url))


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["GET", "POST"])
async def test_a_page_that_cannot_be_closed_keeps_its_response(
    scenario: Scenario,
    method: str,
) -> None:
    scenario.page_close_fails = True
    fetcher = BrowserFetcher(timeout=5, max_bytes=100)

    response = await fetcher.fetch(Request(method, PAGE.url))

    assert response.status == 200


@pytest.mark.asyncio
async def test_a_driver_that_does_not_start_is_a_transport_error(scenario: Scenario) -> None:
    scenario.start_fails = True
    fetcher = BrowserFetcher(timeout=5, max_bytes=100)

    with pytest.raises(TransportError, match="browser launch failed: no driver"):
        await fetcher.fetch(PAGE)

    assert fetcher._profile is None
