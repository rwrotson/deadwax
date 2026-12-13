import argparse
import asyncio
import json
import math
import statistics
import sys
import time
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NotRequired, TypedDict
from urllib.parse import urlsplit

import httpx
from pydantic import AnyHttpUrl

from deadwax import CacheSettings, HttpSettings, LookupConfig, lookup, parse_query
from deadwax.logs import RunLogSettings, read_events, run_journal
from deadwax.sources.adapters.itunes import parse as itunes

SERVICE = "http://trawl:8191"
ORIGIN = "http://origin:8080"
PAGE = f"{ORIGIN}/products/html"
APPLE = "https://music.apple.com/us/song/controlled-track/123456789"
MARKER = "deadwax-controlled-page"
HTML = f"<!doctype html><html><title>Controlled album</title><p>{MARKER}</p></html>"
API_JSON = json.dumps(
    {
        "resultCount": 1,
        "results": [
            {
                "wrapperType": "track",
                "kind": "song",
                "trackId": 123456789,
                "artistName": "Controlled Artist",
                "trackName": "Controlled Track",
                "trackViewUrl": APPLE,
            }
        ],
    }
)


class Sample(TypedDict):
    """One measured response or request failure."""

    elapsed_ms: float
    error: NotRequired[str]
    tier: NotRequired[int | None]
    session_cached: NotRequired[bool | None]


class Origin(BaseHTTPRequestHandler):
    """Serve the fixed HTML and iTunes responses on the isolated network."""

    def do_GET(self) -> None:
        """Return the matching fixture."""
        path = urlsplit(self.path).path
        if path == "/products/html":
            body, content_type = HTML, "text/html; charset=utf-8"
        elif path == "/lookup":
            body, content_type = API_JSON, "application/json"
        else:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        content = body.encode()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)


def readiness() -> float:
    """Poll health and return the time of the successful probe."""
    deadline = time.monotonic() + 240
    with httpx.Client(timeout=1, trust_env=False) as client:
        while time.monotonic() < deadline:
            try:
                reply = client.get(f"{SERVICE}/health")
                if reply.is_success and reply.json().get("status") == "ok":
                    return time.time()
            except httpx.RequestError:
                pass
            time.sleep(0.25)
    raise RuntimeError("TRAWL health probe timed out")


def print_record(record: dict[str, object]) -> None:
    """Write one JSON Lines record."""
    sys.stdout.write(json.dumps(record) + "\n")
    sys.stdout.flush()


async def sample(client: httpx.AsyncClient, endpoint: str) -> Sample:
    """Fetch one verified page through the chosen TRAWL API."""
    payload = {"url": PAGE, "maxTimeout": 45000}
    if endpoint == "v1":
        payload["cmd"] = "request.get"
    else:
        payload["solveEmbeddedCaptchas"] = False

    start = time.perf_counter()
    try:
        reply = await client.post(f"{SERVICE}/{endpoint}", json=payload)
        reply.raise_for_status()
        result = reply.json()
        page = result["solution"] if endpoint == "v1" else result
        html = page["response"] if endpoint == "v1" else page["html"]
        status = page["status"] if endpoint == "v1" else page["statusCode"]
        if status != HTTPStatus.OK or page["url"] != PAGE or MARKER not in html:
            raise ValueError("Unexpected page content or final URL")
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
        return {"error": str(error), "elapsed_ms": (time.perf_counter() - start) * 1000}

    return {
        "elapsed_ms": (time.perf_counter() - start) * 1000,
        "tier": result.get("tier"),
        "session_cached": result.get("sessionCached"),
    }


async def series(endpoint: str, count: int, workers: int) -> None:
    """Time one series with a fixed maximum number of concurrent requests."""
    async with httpx.AsyncClient(timeout=50, trust_env=False) as client:
        rows = []
        start = time.perf_counter()
        for offset in range(0, count, workers):
            batch_size = min(workers, count - offset)
            batch = await asyncio.gather(*(sample(client, endpoint) for _ in range(batch_size)))
            rows.extend(batch)
        wall_ms = (time.perf_counter() - start) * 1000

    durations = sorted(row["elapsed_ms"] for row in rows if "error" not in row)
    print_record(
        {
            "requests": count,
            "concurrency": workers,
            "wall_ms": wall_ms,
            "median_ms": statistics.median(durations) if durations else None,
            "p95_ms": durations[math.ceil(0.95 * len(durations)) - 1] if durations else None,
            "errors": count - len(durations),
            "samples": rows,
        }
    )
    if not durations:
        raise RuntimeError("No successful TRAWL responses")


async def cold(endpoint: str, started_at: str) -> None:
    """Time readiness and the first successful fetch at service startup."""
    start = datetime.fromisoformat(started_at).timestamp()
    ready = readiness()
    async with httpx.AsyncClient(timeout=50, trust_env=False) as client:
        row = await sample(client, endpoint)
    print_record(
        {
            "start_to_health_ms": (ready - start) * 1000,
            "health_to_response_ms": (time.time() - ready) * 1000,
            **row,
        }
    )
    if "error" in row:
        raise RuntimeError("The first TRAWL fetch failed")


async def api_only(endpoint: str) -> None:
    """Time an isolated iTunes lookup and verify its journal and provenance."""
    itunes.API = f"{ORIGIN}/"
    http = HttpSettings(
        browser_backend="flaresolverr" if endpoint == "v1" else "trawl",
        flaresolverr_url=AnyHttpUrl(f"{SERVICE}/v1"),
        trawl_url=AnyHttpUrl(f"{SERVICE}/scrape"),
        retries=0,
    )
    config = LookupConfig(http=http, cache=CacheSettings(enabled=False))
    with TemporaryDirectory() as root:
        with run_journal(RunLogSettings(dir=Path(root), dossier=False)) as journal:
            start = time.perf_counter()
            dossier = await lookup(parse_query(APPLE), config, include=["itunes"])
            elapsed_ms = (time.perf_counter() - start) * 1000
        if journal.path is None:
            raise RuntimeError("Missing lookup journal")
        records = read_events(journal.path)

    title = dossier.identity.model_dump().get("title")
    expected = {"value": "Controlled Track", "sources": [{"source": "itunes", "url": APPLE}]}
    if dossier.errors or title != expected:
        raise RuntimeError("Unexpected iTunes result or provenance")
    requests = [event for event in records if event["event"] == "http.request"]
    (request,) = requests
    if (
        request["fetchers"] != ["httpx"]
        or request["status"] != HTTPStatus.OK
        or request["attempts"] != 1
    ):
        raise RuntimeError("Unexpected iTunes routing")
    print_record({"lookup_ms": elapsed_ms, "request": request})


def main() -> None:
    """Run the synthetic origin or an individual measurement."""
    parser = argparse.ArgumentParser(description="Client and origin for benchmark_trawl.sh")
    parser.add_argument("phase", choices=("origin", "cold", "series", "api"))
    parser.add_argument("--endpoint", choices=("v1", "scrape"), default="scrape")
    parser.add_argument("--started-at", default="")
    parser.add_argument("--workers", type=int, choices=(1, 2), default=1)
    args = parser.parse_args()
    match args.phase:
        case "origin":
            with ThreadingHTTPServer(("origin", 8080), Origin) as server:
                server.serve_forever()
        case "cold":
            asyncio.run(cold(args.endpoint, args.started_at))
        case "series":
            asyncio.run(series(args.endpoint, 30, args.workers))
        case "api":
            asyncio.run(api_only(args.endpoint))


if __name__ == "__main__":
    main()
