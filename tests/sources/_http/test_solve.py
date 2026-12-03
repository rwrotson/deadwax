import asyncio
from dataclasses import dataclass, field

import pytest

from deadwax.core.deadline import adapter_deadline
from deadwax.sources._http import solve
from deadwax.sources._http.solve import Point, State, Wait

CLOUDFLARE = solve.CLOUDFLARE


def page_state(
    content: bytes = b"<html>page</html>",
    *,
    loaded: bool = True,
    activity: int = 0,
    challenge: str | None = None,
) -> State:
    return State(
        content=content,
        url="https://example.test/",
        loaded=loaded,
        activity=activity,
        challenge=challenge,
    )


@dataclass
class FakePage:
    """Returns its states in order, then the last one; records clicks."""

    states: list[State | None]
    checkboxes: list[Point | None] = field(default_factory=list)
    clicks: list[Point] = field(default_factory=list)
    reads: int = 0
    solved_by_click: bool = False

    async def read(self) -> State | None:
        self.reads += 1
        return self.states.pop(0) if len(self.states) > 1 else self.states[0]

    async def checkbox(self) -> Point | None:
        return self.checkboxes.pop(0) if self.checkboxes else Point(10, 20)

    async def click(self, point: Point) -> None:
        self.clicks.append(point)
        if self.solved_by_click:
            self.states = [page_state()]


@pytest.fixture(autouse=True)
def fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(solve, "POLL_SECONDS", 0.001)
    monkeypatch.setattr(solve, "AFTER_CLICK_SECONDS", 0.0)


@pytest.mark.asyncio
async def test_a_ready_page_is_returned_at_once() -> None:
    page = FakePage([page_state()])

    state = await solve.settle(page, None, Wait(1, 1))

    assert state == page_state()
    assert page.reads == 1


@pytest.mark.asyncio
async def test_a_page_is_read_until_its_marker_appears() -> None:
    page = FakePage([None, page_state(loaded=False), page_state(b"half"), page_state(b"ok mark")])

    state = await solve.settle(page, b"mark", Wait(1, 1))

    assert state is not None
    assert state.content == b"ok mark"


@pytest.mark.asyncio
async def test_a_page_without_a_document_gives_none() -> None:
    page = FakePage([None])

    assert await solve.settle(page, None, Wait(0.01, 5)) is None


@pytest.mark.asyncio
async def test_a_document_still_parsing_after_the_load_timeout_is_read_as_it_is() -> None:
    page = FakePage([page_state(loaded=False)])

    state = await solve.settle(page, None, Wait(0.01, 5))

    assert state == page_state(loaded=False)


@pytest.mark.asyncio
async def test_a_page_without_its_marker_is_returned_when_the_wait_ends() -> None:
    page = FakePage([page_state(b"half")])

    state = await solve.settle(page, b"mark", Wait(1, 0.02, shared=False))

    assert state is not None
    assert state.content == b"half"


@pytest.mark.asyncio
async def test_a_static_cloudflare_challenge_ends_the_wait_early() -> None:
    page = FakePage([page_state(challenge=CLOUDFLARE)])
    loop = asyncio.get_running_loop()
    started = loop.time()

    state = await solve.settle(page, None, Wait(1, 30, still=0.02))

    assert state is not None
    assert state.challenge == CLOUDFLARE
    assert loop.time() - started < 1
    assert page.clicks == []


@pytest.mark.asyncio
async def test_a_changing_challenge_is_read_until_it_clears() -> None:
    challenged = [page_state(challenge=CLOUDFLARE, activity=index) for index in range(5)]
    page = FakePage([*challenged, page_state()])

    state = await solve.settle(page, None, Wait(1, 5, still=0.0))

    assert state == page_state()


@pytest.mark.asyncio
async def test_another_challenge_is_waited_for_while_it_does_not_change() -> None:
    page = FakePage([page_state(challenge="AWS WAF challenge")])

    state = await solve.settle(page, None, Wait(1, 0.05, still=0.0, shared=False))

    assert state is not None
    assert state.challenge == "AWS WAF challenge"
    assert page.reads > 2


@pytest.mark.asyncio
async def test_without_still_a_cloudflare_challenge_waits_for_the_deadline() -> None:
    page = FakePage([page_state(challenge=CLOUDFLARE)])

    state = await solve.settle(page, None, Wait(1, 0.05, None, shared=False), auto_solve=True)

    assert state is not None
    assert page.clicks == []
    assert page.reads > 2


@pytest.mark.asyncio
async def test_auto_solve_clicks_a_static_checkbox_until_the_page_clears() -> None:
    page = FakePage([page_state(challenge=CLOUDFLARE)], checkboxes=[None], solved_by_click=True)

    state = await solve.settle(page, None, Wait(1, 5, still=0.0), auto_solve=True)

    assert state == page_state()
    assert page.clicks == [Point(10, 20)]


@pytest.mark.asyncio
async def test_auto_solve_stops_after_two_clicks() -> None:
    page = FakePage([page_state(challenge=CLOUDFLARE)] * 10)

    state = await solve.settle(page, None, Wait(1, 5, still=0.0), auto_solve=True)

    assert state is not None
    assert state.challenge == CLOUDFLARE
    assert len(page.clicks) == solve.CLICK_TRIES


@pytest.mark.asyncio
async def test_the_transports_of_a_request_share_one_challenge_wait() -> None:
    loop = asyncio.get_running_loop()
    with solve.challenge_budget(0.05):
        first = FakePage([page_state(challenge="AWS WAF challenge")])
        await solve.settle(first, None, Wait(1, 99, still=0.0))
        second = FakePage([page_state(challenge="AWS WAF challenge")])
        started = loop.time()
        await solve.settle(second, None, Wait(1, 99, still=0.0))

        assert second.reads == 1
        assert loop.time() - started < 0.05

        solve.renew_budget()
        assert solve.challenge_deadline(99) >= loop.time() + 0.04


@pytest.mark.asyncio
async def test_without_a_budget_each_wait_starts_now() -> None:
    solve.renew_budget()
    loop = asyncio.get_running_loop()

    assert solve.challenge_deadline(3) >= loop.time() + 2.9


@pytest.mark.asyncio
async def test_a_challenge_wait_ends_before_the_adapter_times_out() -> None:
    loop = asyncio.get_running_loop()
    async with adapter_deadline(10):
        with solve.challenge_budget(20):
            ends = solve.challenge_deadline(99)

    assert ends <= loop.time() + 10 - solve.ADAPTER_RESERVE_SECONDS


@pytest.mark.asyncio
async def test_a_challenge_wait_shorter_than_the_adapter_time_is_kept() -> None:
    loop = asyncio.get_running_loop()
    async with adapter_deadline(60):
        ends = solve.challenge_deadline(5)

    assert loop.time() + 4.9 <= ends <= loop.time() + 5


WAF = page_state(challenge="AWS WAF challenge")
HEAD = page_state(b"<head>", loaded=False)


def watch(challenge: float = 2) -> solve._Watch:
    return solve._Watch(None, Wait(1, challenge, shared=False), 1.0, auto_solve=False)


@dataclass
class ClearingPage(FakePage):
    """Shows a challenge until `clears_at` in loop time, then its states."""

    clears_at: float = 0.0

    async def read(self) -> State | None:
        if asyncio.get_running_loop().time() < self.clears_at:
            return WAF
        return await super().read()


@pytest.mark.asyncio
async def test_the_page_behind_a_late_challenge_is_read_once_it_has_loaded() -> None:
    loop = asyncio.get_running_loop()
    page = ClearingPage([HEAD, HEAD, page_state()], clears_at=loop.time() + 0.1)

    state = await solve.settle(page, None, Wait(0.05, 5, shared=False))

    assert state == page_state()


def test_the_page_behind_a_challenge_gets_a_load_window_of_its_own() -> None:
    page = watch()

    assert page.verdict(WAF, 0.5) is solve._Verdict.WAIT
    assert page.verdict(HEAD, 3.0) is solve._Verdict.WAIT
    assert page.verdict(HEAD, 3.9) is solve._Verdict.WAIT
    assert page.verdict(HEAD, 4.0) is solve._Verdict.READY


def test_without_a_challenge_a_late_document_is_read_as_it_is() -> None:
    page = watch()

    assert page.verdict(HEAD, 0.5) is solve._Verdict.WAIT
    assert page.verdict(HEAD, 1.5) is solve._Verdict.READY


def test_a_second_challenge_gets_no_new_load_window() -> None:
    page = watch(challenge=10)

    page.verdict(WAF, 0.5)
    assert page.verdict(HEAD, 3.0) is solve._Verdict.WAIT
    assert page.verdict(WAF, 3.5) is solve._Verdict.WAIT
    assert page.verdict(HEAD, 4.5) is solve._Verdict.READY


@pytest.mark.asyncio
async def test_the_load_window_after_a_challenge_ends_before_the_adapter_times_out() -> None:
    loop = asyncio.get_running_loop()
    async with adapter_deadline(3):
        now = loop.time()
        page = solve._Watch(None, Wait(10, 20, shared=False), now, auto_solve=False)
        page.verdict(WAF, now)
        page.verdict(HEAD, now)

    assert now + 0.9 <= page.load_until <= now + 3 - solve.ADAPTER_RESERVE_SECONDS


def test_page_state_is_decoded() -> None:
    assert solve.decode_state('[false, 3, "https://a.test/", 200]') == (
        False,
        3,
        "https://a.test/",
        200,
    )
    assert solve.decode_state({"exceptionDetails": "x"}) is None


def test_the_mouse_approaches_the_checkbox_in_steps() -> None:
    path = solve.mouse_path(Point(100, 50))

    assert len(path) == solve.MOUSE_STEPS
    assert path[0].x < path[-2].x < path[-1].x
    assert path[-1] == Point(100, 50)
