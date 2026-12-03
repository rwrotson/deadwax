import asyncio
import json
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from enum import StrEnum, auto
from typing import Protocol

from deadwax.core import adapter_time_left

# Seconds between two reads of a page that is not ready yet.
POLL_SECONDS = 0.25

# A Cloudflare challenge that has not changed for this long waits for a click or has stopped
# working. Other challenges, such as AWS WAF, show the same page for seconds while they are solved.
STATIC_SECONDS = 3.0

# Clicks on a Turnstile checkbox per page load, the steps of the mouse's approach, and their pauses.
CLICK_TRIES = 2
MOUSE_STEPS = 20
MOUSE_STEP_SECONDS = 0.02
CLICK_SECONDS = 0.05

# A Turnstile widget took about 4 s from a click to the next navigation; the page gets this long
# beyond STATIC_SECONDS before a second click.
AFTER_CLICK_SECONDS = 2.0

# Where the mouse starts, relative to the checkbox it clicks.
APPROACH_X = -80.0
APPROACH_Y = 30.0

# A challenge wait ends this long before the adapter times out, so that the transport can return
# the challenged page and the request can end as blocked rather than as a timeout.
ADAPTER_RESERVE_SECONDS = 2.0

# The challenge whose checkbox a browser can click.
CLOUDFLARE = "Cloudflare challenge"

# Read by a transport from a page: still loading, resources loaded so far, its URL, the status of
# its document as the page saw it.
PAGE_STATE = """JSON.stringify([
  document.readyState === 'loading',
  performance.getEntriesByType('resource').length,
  location.href,
  (performance.getEntriesByType('navigation')[0] || {}).responseStatus || 0,
])"""


@dataclass(frozen=True, slots=True)
class Point:
    """A position in the viewport of a page, in CSS pixels."""

    x: float
    y: float


@dataclass(frozen=True, slots=True)
class State:
    """What one read of a page shows; `activity` grows while the page loads resources."""

    content: bytes
    url: str
    loaded: bool
    activity: int
    challenge: str | None


class Page(Protocol):
    """A page as its transport reads it and clicks in it."""

    async def read(self) -> State | None:
        """Return what the page shows, or None while its document cannot be read."""

    async def checkbox(self) -> Point | None:
        """Return the center of the Turnstile checkbox the page shows now, or None."""

    async def click(self, point: Point) -> None:
        """Move the mouse to a point in steps and click once with trusted input events."""


@dataclass(frozen=True, slots=True)
class Wait:
    """How long a browser reads a page that is not ready yet.

    The document gets `load` seconds. A loaded page that shows a challenge or lacks its required
    marker gets `challenge` more seconds, taken from the request's shared budget when `shared`;
    a Cloudflare challenge ends the wait once it has not changed for `still` seconds.
    """

    load: float
    challenge: float
    still: float | None = STATIC_SECONDS
    shared: bool = True


@dataclass(slots=True)
class _Budget:
    """Seconds one request may wait for challenges in all of its browser transports."""

    seconds: float
    ends: float | None = None


_budget: ContextVar[_Budget | None] = ContextVar("deadwax_challenge_budget", default=None)


@contextmanager
def challenge_budget(seconds: float) -> Iterator[None]:
    """Share one challenge wait among the browser transports that try a request."""
    token = _budget.set(_Budget(seconds))
    try:
        yield
    finally:
        _budget.reset(token)


def renew_budget() -> None:
    """Start the request's challenge wait over, for a retry in a more capable browser."""
    if (budget := _budget.get()) is not None:
        budget.ends = None


def challenge_deadline(default: float) -> float:
    """Return the loop time by which a browser stops waiting for a challenge.

    A request with a budget starts it with its first wait and leaves the rest to its later
    transports; another one waits `default` seconds from now. Inside an adapter the wait ends
    `ADAPTER_RESERVE_SECONDS` before the adapter's timeout.
    """
    now = asyncio.get_running_loop().time()
    if (budget := _budget.get()) is None:
        ends = now + default
    else:
        if budget.ends is None:
            budget.ends = now + budget.seconds
        ends = budget.ends
    return _within_adapter(ends, now)


def _within_adapter(ends: float, now: float) -> float:
    """Return `ends`, or `ADAPTER_RESERVE_SECONDS` before the adapter's timeout if sooner."""
    if (left := adapter_time_left()) is not None:
        ends = min(ends, now + left - ADAPTER_RESERVE_SECONDS)
    return ends


def decode_state(value: object) -> tuple[bool, int, str, int] | None:
    """Return what `PAGE_STATE` gave a transport, or None when the page gave something else."""
    if not isinstance(value, str):
        return None
    loading, activity, url, status = json.loads(value)
    return loading, activity, url, status


class _Verdict(StrEnum):
    """What a browser does after reading a page."""

    WAIT = auto()
    READY = auto()
    UNLOADED = auto()
    DONE = auto()
    CLICK = auto()


@dataclass(slots=True)
class _Watch:
    """Follows a page from one read to the next and says when to stop."""

    marker: bytes | None
    wait: Wait
    load_until: float
    auto_solve: bool
    until: float | None = None
    signature: tuple[bytes, str, int] | None = None
    changed_at: float = 0.0
    tries: int = 0
    challenged: bool = False
    reloaded: bool = False

    def verdict(self, state: State | None, now: float) -> _Verdict:
        """Decide what to do after a read."""
        if state is not None:
            self.follow(state, now)
        # A parser that waits on slow scripts can keep a document loading for longer than the
        # load timeout; once that has passed, the document is read as it is.
        if state is None or (not state.loaded and now < self.load_until):
            limit = self.load_until if self.until is None else max(self.load_until, self.until)
            return _Verdict.WAIT if now < limit else _Verdict.UNLOADED
        if state.challenge is None and (self.marker is None or self.marker in state.content):
            return _Verdict.READY
        if self.until is None:
            self.until = self._deadline(now)
        if now >= self.until:
            return _Verdict.DONE
        if state.challenge != CLOUDFLARE or self.changed(state, now) or self.recent(now):
            return _Verdict.WAIT
        if not self.auto_solve or self.tries == CLICK_TRIES:
            return _Verdict.DONE
        return _Verdict.CLICK

    def follow(self, state: State, now: float) -> None:
        """Give the document that replaces a challenge a load window of its own, once."""
        # A challenge, and a click on it, can use up the load window, so that the page behind it
        # would be read while its parser is still in the head.
        if state.challenge is not None:
            self.challenged = True
        elif self.challenged and not self.reloaded:
            self.reloaded = True
            self.load_until = _within_adapter(now + self.wait.load, now)

    def _deadline(self, now: float) -> float:
        if self.wait.shared:
            return challenge_deadline(self.wait.challenge)
        return now + self.wait.challenge

    def recent(self, now: float) -> bool:
        """Whether the page changed too recently to click it or give up on it."""
        return self.wait.still is None or now - self.changed_at < self.wait.still

    def changed(self, state: State, now: float) -> bool:
        """Note a read; return whether the page differs from the one before."""
        signature = (state.content, state.url, state.activity)
        if signature == self.signature:
            return False
        self.signature, self.changed_at = signature, now
        return True

    def clicked(self, now: float) -> None:
        """Count a click and give the page time to react to it."""
        self.tries += 1
        self.changed_at = now + AFTER_CLICK_SECONDS


def mouse_path(point: Point) -> list[Point]:
    """Return the points of a mouse that approaches a checkbox in a straight line."""
    return [
        Point(
            point.x + APPROACH_X * (1 - step / MOUSE_STEPS),
            point.y + APPROACH_Y * (1 - step / MOUSE_STEPS),
        )
        for step in range(1, MOUSE_STEPS + 1)
    ]


async def settle(
    page: Page,
    marker: bytes | None,
    wait: Wait,
    *,
    auto_solve: bool = False,
) -> State | None:
    """Read a page until it is ready, stops changing, or runs out of time.

    A page is ready when it shows no challenge and contains `marker`, if any; a document still
    parsing after `wait.load` seconds is read as it is. The first document that replaces a
    challenge gets `wait.load` seconds of its own, within the adapter's timeout. Returns None
    when no document can be read. With `auto_solve`, a Cloudflare challenge that stopped
    changing is clicked on its Turnstile checkbox, at most `CLICK_TRIES` times.
    """
    loop = asyncio.get_running_loop()
    watch = _Watch(marker, wait, loop.time() + wait.load, auto_solve)
    while True:
        state = await page.read()
        verdict = watch.verdict(state, loop.time())
        if verdict not in {_Verdict.WAIT, _Verdict.CLICK}:
            return None if verdict is _Verdict.UNLOADED else state
        if verdict is _Verdict.CLICK and (point := await page.checkbox()) is not None:
            await page.click(point)
            watch.clicked(loop.time())
        await asyncio.sleep(POLL_SECONDS)
