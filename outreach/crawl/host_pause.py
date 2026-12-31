"""A site that tripped the breaker stays paused across runs (#327).

The breaker lives in one `PoliteClient`, which lives for one crawl process. Before this the next crawl, about 5 minutes
later, started from zero and asked the site again, whatever it had said. Now each trip is kept in `pipeline_meta`
under `host_pause`, as JSON `{bucket: {until, at, status, reason, url, retry_after_s}}`: paused until its Retry-After
has passed, or `pause_default_s` when it sent none, never less than a minute and never more than `pause_max_s`. A run
`apply`s the pauses still in force before it sends anything, so nothing goes to a paused site; its boards are deferred
as for any trip. `record` keeps the new trips when a run ends. Backing off and waiting is the only answer to a site that
pushes back (#9, job board ruling point 5): nothing here retries sooner.
"""
from __future__ import annotations

import json
import math
import sqlite3

from outreach.crawl.cadence import add_seconds
from outreach.crawl.config import CrawlConfig
from outreach.crawl.polite import PoliteClient, Trip
from outreach.store import atomic, is_busy

__all__ = ["KEY", "MIN_PAUSE_S", "load", "apply", "entry", "record"]

KEY = "host_pause"
MIN_PAUSE_S = 60


def _stored(conn: sqlite3.Connection) -> dict:
    row = conn.execute("SELECT value FROM pipeline_meta WHERE key = ?", (KEY,)).fetchone()
    if row is None:
        return {}
    try:
        stored = json.loads(row[0])
    except ValueError:
        return {}
    return stored if isinstance(stored, dict) else {}


def load(conn: sqlite3.Connection, now: str) -> dict[str, dict]:
    """The pauses still in force at `now`, by bucket. A value that cannot be read holds nothing."""
    return {b: e for b, e in _stored(conn).items()
            if isinstance(e, dict) and isinstance(e.get("until"), str) and e["until"] > now}


def apply(conn: sqlite3.Connection, polite: PoliteClient, now: str) -> list[str]:
    """Open the breaker of every bucket still paused at `now`, before any request. Returns those buckets."""
    paused = sorted(load(conn, now))
    for bucket in paused:
        polite.pause(bucket)
    return paused


def _wait_s(retry_after_s: float | None, cfg: CrawlConfig) -> int:
    wait = cfg.pause_default_s if retry_after_s is None else retry_after_s
    return int(min(max(math.ceil(wait), MIN_PAUSE_S), cfg.pause_max_s))


def entry(trip: Trip, now: str, cfg: CrawlConfig) -> dict:
    """The stored pause for `trip`, tripped at `now`."""
    return {"until": add_seconds(now, _wait_s(trip.retry_after_s, cfg)), "at": now, "status": trip.status,
            "reason": trip.reason, "url": trip.url, "retry_after_s": trip.retry_after_s}


def record(conn: sqlite3.Connection, polite: PoliteClient, now: str, cfg: CrawlConfig) -> dict[str, dict]:
    """Keep the trips of `polite` that are not already paused, each until its wait has passed, and drop the pauses that
    have passed (the store is written only when one of those changes something). Returns the pauses this call added.
    A busy store keeps nothing this time and returns {}: the breaker still holds the site for the rest of this run."""
    trips = polite.trips()
    stored = _stored(conn)
    kept = load(conn, now)
    if not trips and len(kept) == len(stored):
        return {}
    added = {}
    for bucket, trip in sorted(trips.items()):
        if bucket in kept:  # one trip per bucket per client: the first record of it wins
            continue
        added[bucket] = entry(trip, now, cfg)
    if not added and len(kept) == len(stored):
        return {}
    try:
        with atomic(conn, "host_pause"):
            conn.execute("INSERT INTO pipeline_meta (key, value) VALUES (?, ?) "
                         "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                         (KEY, json.dumps({**kept, **added}, sort_keys=True)))
    except sqlite3.OperationalError as e:
        if not is_busy(e):
            raise
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        return {}
    return added
