"""Check that a page behind a late challenge gets a fresh load window, in a real browser.

A local server (127.0.0.1 only) answers `/challenge` with a Sucuri-style interstitial that
navigates to `/page` after `CLEAR_SECONDS`, longer than the fetch's `--timeout`. `/page` streams
its head, waits, and then sends the rest and an end marker. Each transport must wait for the
whole page; `--control` turns the fresh window off, and the head-sized page is then accepted.
Needs the `browser` and `nodriver` extras and Patchright's Chromium; run it by hand.
"""

import argparse
import asyncio
import contextlib
import sys
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from deadwax.sources._http import (
    BrowserFetcher,
    BrowserMode,
    NodriverFetcher,
    Request,
    Response,
    detect_challenge,
    solve,
)

CLEAR_SECONDS = 6.0
STREAM_SECONDS = 3.0
END_MARKER = b"END-OF-PAGE-MARKER"
HEAD_MARKER = b"HEAD-OF-PAGE-MARKER"

CHALLENGE = f"""<!doctype html><html><head><title>Checking</title></head><body>
<script>/* sucuri_cloudproxy_js */
setTimeout(() => location.replace('/page'), {CLEAR_SECONDS * 1000:g});</script>
</body></html>""".encode()

HEAD = (
    b"<!doctype html><html><head><title>Slow page</title></head><body><p>"
    + HEAD_MARKER
    + b"</p>"
    + b"<!-- "
    + b"x" * 2048
    + b" -->"
)
TAIL = b"<p>" + END_MARKER + b"</p></body></html>"


def say(text: str) -> None:
    """Write one line to stdout."""
    sys.stdout.write(f"{text}\n")


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        say(f"  server {time.monotonic() - _START:5.1f}s GET {self.path}")
        if self.path == "/challenge":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(CHALLENGE)))
            self.end_headers()
            self.wfile.write(CHALLENGE)
        elif self.path == "/page":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(HEAD)
            self.wfile.flush()
            time.sleep(STREAM_SECONDS)
            self.wfile.write(TAIL)
        else:
            self.send_error(404)

    def log_message(self, *_: object) -> None:
        """Keep the server's own request log quiet."""


# Reset when each transport starts, so that the lines of one run share a clock.
_START = time.monotonic()


@contextlib.contextmanager
def serve() -> Iterator[str]:
    """Serve the scratch pages on a free local port."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()


def trace_reads() -> None:
    """Print every read `settle` acts on, with its verdict."""
    original = solve._Watch.verdict
    last = ""

    def verdict(self: solve._Watch, state: solve.State | None, now: float) -> solve._Verdict:
        result = original(self, state, now)
        if state is None:
            what = "no document"
        else:
            what = (
                f"{len(state.content)} B, loaded={state.loaded}, challenge={state.challenge}, "
                f"end={END_MARKER in state.content}"
            )
        nonlocal last
        if (line := f"{what} -> {result}") != last:
            say(f"  read {time.monotonic() - _START:5.1f}s {line}")
            last = line
        return result

    solve._Watch.verdict = verdict  # type: ignore[method-assign]  # a trace of the library's reads


def drop_fresh_window() -> None:
    """The control: a page behind a challenge gets no load window of its own."""

    def follow(self: solve._Watch, state: solve.State, now: float) -> None:
        """Note nothing: the document after a challenge keeps the original window."""

    solve._Watch.follow = follow  # type: ignore[method-assign]  # the control


async def fetch(transport: str, url: str, args: argparse.Namespace) -> Response:
    """Fetch one URL through a transport the way a lookup does, with a long challenge wait."""
    common = {
        "timeout": args.timeout,
        "max_bytes": 1_000_000,
        "mode": BrowserMode.HIDDEN if args.hidden else BrowserMode.HEADLESS,
        "challenge_wait": 30.0,
    }
    if transport == "patchright":
        fetcher: BrowserFetcher | NodriverFetcher = BrowserFetcher(**common)
    else:
        fetcher = NodriverFetcher(**common, browser_path=args.browser_path)
    try:
        return await fetcher.fetch(Request("GET", url))
    finally:
        await fetcher.aclose()


async def chrome_for_testing() -> Path:
    """The Chromium build Patchright installed, which Nodriver is pointed at as well."""
    from patchright.async_api import async_playwright  # noqa: PLC0415 -- optional extra

    async with async_playwright() as playwright:
        return Path(playwright.chromium.executable_path)


async def main() -> int:
    """Run the check for each transport; return 1 when one of them gets the wrong page."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transports", default="patchright,nodriver")
    parser.add_argument("--timeout", type=float, default=4.0, help="http.timeout, the load window")
    parser.add_argument("--control", action="store_true", help="drop the fresh load window")
    parser.add_argument("--hidden", action="store_true", help="hidden instead of headless")
    parser.add_argument("--browser-path", type=Path, help="Chrome for Nodriver")
    args = parser.parse_args()
    args.browser_path = args.browser_path or await chrome_for_testing()
    trace_reads()
    if args.control:
        drop_fresh_window()
    failed = False
    with serve() as base:
        for transport in args.transports.split(","):
            clears = f"clears after {CLEAR_SECONDS:g} s"
            say(f"{transport}: timeout {args.timeout:g} s, challenge {clears}")
            global _START  # noqa: PLW0603 -- one clock for the server and the reads
            _START = began = time.monotonic()
            response = await fetch(transport, f"{base}/challenge", args)
            full = END_MARKER in response.content
            say(
                f"  accepted {len(response.content)} B after {time.monotonic() - began:.1f} s, "
                f"{'the full page' if full else 'a partial page'}, "
                f"challenge={detect_challenge(response.status, {}, response.content)}"
            )
            failed |= full is args.control
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
