"""The heavy read views: one computation per answer, a few at a time, and a reused answer until the store changes.

A heavy view (shell, needs you, progress, the outcome prompt, the search index, the Outbox list,
the summary) reads a large part of the store, and a browser with several tabs asks for each of them at once when
it reconnects. So such a route hands its computation to `serve`, which:

1. keys the answer by the path and query string, the API's config, the route's own extra input (whether the old
   mailer is loaded, for the views that show it), the New York day, a counter `run_write` bumps after every write
   through the API (his own clicks), and the newest event id (the number `/api/pulse` gives the page). Every write
   that changes what a screen shows appends an event (a send, a reply, a bounce, a draft, the MCP server's writes,
   the crawler's new postings) or comes through the API, so a new key, and a fresh computation, follows each one;
2. answers a key it holds with the stored bytes while the answer is fresh: at most `[api] cache_seconds` old and
   computed at the store's current `PRAGMA data_version` (a read-only connection of its own; the number moves when
   any other connection commits);
3. when the held answer is no longer fresh but is at most `[api] stale_seconds` old (another connection committed
   without an event, such as the sender's tick every 2 minutes or a crawl writing board state, or the clock moved
   on), answers the held bytes at once and computes a fresh answer in the background for the next read. A screen
   can lag such a quiet commit, or a clock line such as "6 hours ago", by one read at most; it never lags his own
   write or anything that appends an event.
   While an approve all run works (thousands of events in minutes), its events count as quiet too: a view answers at
   once with what it holds and is computed again at most every `[api] cache_seconds`, so the app stays quick. The
   run's own count never comes from here, and the moment the run ends every view is computed afresh. His own other
   writes are seen at once, as always;
4. otherwise computes it once: identical requests that arrive while it runs wait for that one computation;
5. lets at most `[api] max_heavy` computations run at the same time. A request that cannot get its answer within
   `[api] queue_wait_seconds` answers 503 `busy`; it never hangs. The computation it was waiting for still finishes
   and fills the cache for the retry. A page's own list (`first`: the job list and the Outbox list) has one more slot
   of its own, so it never waits behind the sidebar's and the search box's reads that a page load sends with it; a
   second such list at the same time waits its turn with the rest.

The stored bytes are what FastAPI itself would send for the route's `response_model` (validated, then `dump_json` by
alias), so a reused answer is byte for byte the answer computed for that key. When the store's version cannot be
read, nothing is reused: every request computes (still a few at a time).

`/api/health` and `/api/pulse` never come here, so they answer at once while heavy views wait.
"""
import asyncio
import sqlite3
import threading
import time
import weakref
from collections import OrderedDict
from collections.abc import Callable, Hashable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NamedTuple

from anyio import to_thread
from fastapi import Request, Response
from pydantic import TypeAdapter

from outreach.api.clock import get_clock
from outreach.api.errors import ApiProblem
from outreach.outcomes.windows import ny_day
from outreach.store.db import guard
from outreach.store.timefmt import ISO_FMT

BUSY_TEXT = "Knock is busy right now. Nothing was saved. Try again in a moment."
BUSY_HEADERS = {"Retry-After": "2"}
MAX_ENTRIES = 64  # a dozen views, each held for its newest key; older keys are never asked for again


def busy() -> ApiProblem:
    return ApiProblem("busy", BUSY_TEXT, headers=dict(BUSY_HEADERS))


class StoreVersion:
    """Cheap numbers that say how the store changed.

    `read` gives `(data_version, event, local)` from one read-only connection that never writes:
    `PRAGMA data_version` changes when any other connection, in this process or another, commits; `event` is the
    newest event id (one read of the primary key, the page's own pulse); `local` is bumped by this API's own writes,
    so a write through the API is seen even before SQLite's number moves. `read` returns None when the store cannot
    be asked (nothing is reused)."""

    def __init__(self, db_path: str):
        self._path = db_path
        self._open_conns: list[sqlite3.Connection] = []  # the one open connection, if any
        self._lock = threading.Lock()
        self.local = 0
        weakref.finalize(self, _close_all, self._open_conns)  # an app dropped without its shutdown closes it too

    def _conn(self) -> sqlite3.Connection:
        if not self._open_conns:
            guard(self._path)
            conn = sqlite3.connect(Path(self._path).as_uri() + "?mode=ro", uri=True, isolation_level=None,
                                   check_same_thread=False)
            self._open_conns.append(conn)
            conn.execute("PRAGMA busy_timeout = 1000")
        return self._open_conns[0]

    def read(self) -> tuple[int, int, int] | None:
        with self._lock:
            try:
                conn = self._conn()
                data_version = conn.execute("PRAGMA data_version").fetchone()[0]
                event = conn.execute("SELECT coalesce(max(event_id), 0) FROM event").fetchone()[0]
                return data_version, event, self.local
            except sqlite3.Error:
                _close_all(self._open_conns)
                return None

    def bump(self) -> None:
        with self._lock:
            self.local += 1

    def close(self) -> None:
        with self._lock:
            _close_all(self._open_conns)


def _close_all(conns: list[sqlite3.Connection]) -> None:
    while conns:
        conns.pop().close()


def clock_seconds(now: str) -> int:
    """`now` (the request's clock) as whole seconds."""
    return int(datetime.strptime(now, ISO_FMT).replace(tzinfo=timezone.utc).timestamp())


def clock_slice(now: str, seconds: int) -> int:
    """Which `seconds`-long slice of the clock `now` falls in."""
    return clock_seconds(now) // seconds


class Stamp(NamedTuple):
    """When an answer was computed: the store's `data_version` then, and the request's clock in seconds."""
    data_version: int
    moment: int


_ADAPTERS: dict[Any, TypeAdapter] = {}


def render(model: Any, value: Any) -> bytes:
    """The JSON FastAPI sends for `value` under `response_model=model`: validated, then dumped by alias."""
    adapter = _ADAPTERS.get(model)
    if adapter is None:
        adapter = _ADAPTERS[model] = TypeAdapter(model)
    return adapter.dump_json(adapter.validate_python(value, from_attributes=True), by_alias=True)


def remember_for(check: Callable[[], bool], seconds: int, clock: Callable[[], float] = time.monotonic
                 ) -> Callable[[], bool]:
    """`check`, asked at most once every `seconds` (the old mailer's `launchctl` question: a process per request
    otherwise)."""
    state: dict[str, Any] = {}
    lock = threading.Lock()

    def remembered() -> bool:
        with lock:
            at = state.get("at")
            if at is not None and clock() - at < seconds:
                return state["value"]
        value = check()
        with lock:
            state["at"], state["value"] = clock(), value
        return value

    return remembered


class ViewCache:
    """The answers, the computations in flight and the limit on them. One per app; the event loop owns the dicts."""

    def __init__(self, db_path: str, run: Callable[[], str | None] = lambda: None):
        self.version = StoreVersion(db_path)
        self._run = run  # the approve all run that works now, if any (item 3 above)
        self._entries: OrderedDict[Hashable, tuple[float, Stamp, bytes]] = OrderedDict()  # (at, stamp, body)
        self._flights: dict[Hashable, asyncio.Task] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._limit: asyncio.Semaphore | None = None
        self._first: asyncio.Semaphore | None = None  # the page's own list's slot (item 5 above)
        self.computed = 0  # computations that finished (tests count these)

    def _bind(self, max_heavy: int) -> asyncio.Semaphore:
        """The limit and the flights belong to the running loop (a test client may start a new loop per call)."""
        loop = asyncio.get_running_loop()
        if self._loop is not loop or self._limit is None:
            self._loop, self._limit, self._flights = loop, asyncio.Semaphore(max_heavy), {}
            self._first = asyncio.Semaphore(1)
        return self._limit

    def _get(self, key: Hashable, stamp: Stamp, fresh_for: int, held_for: int, quiet: bool = False
             ) -> tuple[bytes, bool] | None:
        """`(body, fresh)` for a held answer at most `held_for` seconds old (by the monotonic clock and by the
        request's own clock); fresh when it is at most `fresh_for` old, was computed at the store's current
        `data_version` and in the same `fresh_for`-long slice of the request's clock (while a run works, `quiet`, its
        age alone counts). None when there is none (an older one is dropped)."""
        found = self._entries.get(key)
        if found is None:
            return None
        at, (version, moment), body = found
        age = time.monotonic() - at
        if age > held_for or abs(stamp.moment - moment) > held_for:
            del self._entries[key]
            return None
        fresh = age <= fresh_for and (quiet or (version == stamp.data_version
                                                and stamp.moment // fresh_for == moment // fresh_for))
        return body, fresh

    def _put(self, key: Hashable, stamp: Stamp, body: bytes, max_age: int) -> None:
        now = time.monotonic()
        self._entries[key] = (now, stamp, body)
        self._entries.move_to_end(key)
        while self._entries:
            oldest_key, (at, _, _) = next(iter(self._entries.items()))
            if len(self._entries) <= MAX_ENTRIES and now - at <= max_age:
                break
            del self._entries[oldest_key]

    async def _compute(self, key: Hashable | None, stamp: Stamp, limit: asyncio.Semaphore, wait: float,
                       max_age: int, run: Callable[[], bytes], first: bool = False) -> bytes:
        gate = self._first if first and self._first is not None and not self._first.locked() else limit
        try:
            await asyncio.wait_for(gate.acquire(), timeout=wait)
        except TimeoutError:
            raise busy() from None
        try:
            body = await to_thread.run_sync(run)
        finally:
            gate.release()
        self.computed += 1
        if key is not None:
            self._put(key, stamp, body, max_age)
        return body

    async def serve(self, request: Request, model: Any, compute: Callable[[str, Any], Any],
                    extra: Callable[[], Hashable] | None = None, first: bool = False) -> Response:
        """Answer with `compute(now, extra())` rendered as `model`, reusing or sharing it as the module says."""
        cfg = request.app.state.config
        limit = self._bind(cfg.max_heavy)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + cfg.queue_wait_seconds
        now = get_clock(request)()
        run = self._run()
        version, inputs = await to_thread.run_sync(lambda: (self.version.read(), extra() if extra else None))
        stamp = Stamp(version[0] if version is not None else 0, clock_seconds(now))
        seen = None if version is None else version[1:] if run is None else (run, version[2])
        key = None if seen is None else (request.url.path, request.url.query, seen, cfg, inputs, ny_day(now))
        held = None if key is None else self._get(key, stamp, cfg.cache_seconds, cfg.stale_seconds, run is not None)
        if held is not None and held[1]:
            return Response(content=held[0], media_type="application/json")
        task = self._flights.get(key) if key is not None else None
        if task is None:
            task = loop.create_task(self._compute(key, stamp, limit, cfg.queue_wait_seconds, cfg.stale_seconds,
                                                  lambda: render(model, compute(now, inputs)), first))
            task.add_done_callback(_retrieved)
            if key is not None:
                self._flights[key] = task
                task.add_done_callback(lambda done: self._forget(key, done))
        if held is not None:  # quiet commits or the clock only: the held answer now, the fresh one for the next read
            return Response(content=held[0], media_type="application/json")
        try:
            body = await asyncio.wait_for(asyncio.shield(task), timeout=max(deadline - loop.time(), 0))
        except TimeoutError:
            raise busy() from None
        return Response(content=body, media_type="application/json")

    def _forget(self, key: Hashable, task: asyncio.Task) -> None:
        if self._flights.get(key) is task:
            del self._flights[key]

    def clear(self) -> None:
        self._entries.clear()

    def close(self) -> None:
        self.version.close()


def _retrieved(task: asyncio.Task) -> None:
    """Mark a failed computation's error as seen: every waiter may have given up already, and that is fine."""
    if not task.cancelled():
        task.exception()


async def serve(request: Request, model: Any, compute: Callable[[str, Any], Any],
                extra: Callable[[], Hashable] | None = None, first: bool = False) -> Response:
    """A heavy view's answer: `compute(now, extra())` (run in a worker thread) as `model`, through the app's cache.
    `extra` is any input besides the store, the clock and the config; it runs in the worker thread too. `first`: the
    page's own list, which has a slot of its own (item 5 of the module's list)."""
    return await request.app.state.view_cache.serve(request, model, compute, extra, first)
