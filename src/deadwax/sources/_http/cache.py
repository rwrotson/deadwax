import asyncio
import hashlib
import json
import logging
import sqlite3
import threading
import time
from collections.abc import Callable, Collection
from pathlib import Path

from deadwax.core import ConfigurationError
from deadwax.sources._http.messages import Request, Response
from deadwax.sources.config import CacheSettings

logger = logging.getLogger(__name__)

_SELECT = "select url, status, headers, content from responses where key = ? and expires >= ?"
_UNKNOWN_STATUS = 0
_STALE_WINDOW = 86400
_SELECT_USABLE = _SELECT + " and (status = 0 or status between 200 and 299) and length(content) > 0"
_SCHEMA = """
create table if not exists responses (
    key text primary key,
    url text not null,
    status integer not null,
    headers text not null,
    content blob not null,
    expires real not null
)
"""


def cache_key(source: str, request: Request, secret_params: Collection[str]) -> str:
    """Return the cache key of a request, leaving out the values of secret parameters."""
    params = sorted((name, value) for name, value in request.params if name not in secret_params)
    body = hashlib.sha256(request.body).hexdigest() if request.body is not None else None
    material = json.dumps([source, request.method, request.url, params, body])
    return hashlib.sha256(material.encode()).hexdigest()


class ResponseCache:
    """SQLite store of responses with a lifetime per entry."""

    def __init__(self, path: Path, *, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            self._connection = sqlite3.connect(path, check_same_thread=False)
            with self._connection:
                self._connection.execute(_SCHEMA)
                now = clock()
                self._connection.execute(
                    "delete from responses where expires < ? - case"
                    " when (status = 0 or status between 200 and 299) and length(content) > 0"
                    " then ? else 0 end",
                    (now, _STALE_WINDOW),
                )
        except (OSError, sqlite3.Error) as error:
            message = f"cannot open the response cache at {path}: {error}"
            raise ConfigurationError(message) from error

    def _get(self, key: str, allow_stale: bool) -> Response | None:
        cutoff = self._clock()
        query = _SELECT
        if allow_stale:
            cutoff -= _STALE_WINDOW
            query = _SELECT_USABLE
        with self._lock:
            row = self._connection.execute(query, (key, cutoff)).fetchone()
        if row is None:
            return None
        url, status, headers, content = row
        return Response(
            url=url,
            status=None if status == _UNKNOWN_STATUS else status,
            content=content,
            headers=json.loads(headers),
        )

    def _put(self, key: str, response: Response, ttl: float) -> None:
        with self._lock, self._connection:
            self._connection.execute(
                "insert or replace into responses values (?, ?, ?, ?, ?, ?)",
                (
                    key,
                    response.url,
                    _UNKNOWN_STATUS if response.status is None else response.status,
                    json.dumps(dict(response.headers)),
                    response.content,
                    self._clock() + ttl,
                ),
            )

    async def get(self, key: str, *, allow_stale: bool = False) -> Response | None:
        """Return a fresh response, or allow a successful body up to one day past expiry."""
        try:
            return await asyncio.to_thread(self._get, key, allow_stale)
        except sqlite3.Error:
            logger.warning("response cache read failed", exc_info=True)
            return None

    async def put(self, key: str, response: Response, ttl: float) -> None:
        """Store a response for `ttl` seconds; a broken cache is skipped."""
        if ttl <= 0:
            return
        try:
            await asyncio.to_thread(self._put, key, response, ttl)
        except sqlite3.Error:
            logger.warning("response cache write failed", exc_info=True)

    def close(self) -> None:
        """Close the database."""
        self._connection.close()


def open_cache(
    settings: CacheSettings,
    *,
    clock: Callable[[], float] = time.time,
) -> ResponseCache | None:
    """Open the cache the settings describe, or return None when caching is off."""
    if not settings.enabled or settings.path is None:
        return None
    return ResponseCache(settings.path, clock=clock)
