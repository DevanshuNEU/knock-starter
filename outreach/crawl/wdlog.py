"""Every Workday request, one row each (job plan step 3, 2026-12-22): when, which data center, the answer's status, and
Cloudflare's `cf-ray` and `cf-mitigated` headers, so the refusals can be read by data center and hour of the day.

The clients that send to Workday (`PoliteClient`, the daily readers' `DailyClient`, the canary and the sweep) note
each request in a `WorkdayLog` as it is answered, from whatever thread sent it; nothing there touches the store. The
run that owns the store connection writes the notes with `flush` when it ends, in one short write, and drops rows
older than `KEEP_DAYS`; a command that built its own polite client (the judge, the ATS seed, `crawl probe`) writes
them with `flush_client`. A busy store keeps the notes for the next flush of the same log.
"""
from __future__ import annotations

import sqlite3
import threading
import urllib.parse
from collections.abc import Mapping
from dataclasses import astuple, dataclass

from outreach.crawl.config import workday_dc
from outreach.store import atomic, is_busy

__all__ = ["KEEP_DAYS", "WorkdayRequest", "WorkdayLog", "flush", "flush_client", "kind_of"]

KEEP_DAYS = 180


@dataclass(frozen=True)
class WorkdayRequest:
    at: str
    dc: str
    host: str
    method: str
    kind: str  # robots, sitemap, list, detail or page
    status: int | None  # None: no answer (a timeout or a network failure)
    cf_ray: str
    cf_mitigated: str
    who: str  # crawler, workday_sitemap, canary or sweep
    error: str


def kind_of(url: str, method: str) -> str:
    """What a Workday address asks for: robots.txt, a sitemap, a list page (the jobs POST), a posting's detail through
    the jobs API, or a page."""
    path = urllib.parse.urlsplit(url).path.lower()
    if path == "/robots.txt":
        return "robots"
    if path.endswith("sitemap.xml"):
        return "sitemap"
    if path.startswith("/wday/cxs/"):
        return "list" if method == "POST" or path.endswith("/jobs") else "detail"
    return "page"


class WorkdayLog:
    """Notes kept in memory until `flush`. Safe to share between threads."""

    def __init__(self):
        self._lock = threading.Lock()
        self._rows: list[WorkdayRequest] = []

    def note(self, url: str, method: str, *, at: str, who: str, status: int | None = None,
             headers: Mapping[str, str] | None = None, error: str = "") -> None:
        """Keep one request when its host is a Workday data center; any other host is ignored."""
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        dc = workday_dc(host)
        if dc is None:
            return
        headers = headers or {}
        row = WorkdayRequest(at=at, dc=dc, host=host, method=method, kind=kind_of(url, method), status=status,
                             cf_ray=str(headers.get("cf-ray", ""))[:100],
                             cf_mitigated=str(headers.get("cf-mitigated", ""))[:100], who=who, error=error[:300])
        with self._lock:
            self._rows.append(row)

    def take(self) -> list[WorkdayRequest]:
        with self._lock:
            rows, self._rows = self._rows, []
        return rows

    def put_back(self, rows: list[WorkdayRequest]) -> None:
        with self._lock:
            self._rows[:0] = rows

    def __len__(self) -> int:
        with self._lock:
            return len(self._rows)


def flush(conn: sqlite3.Connection, log: WorkdayLog, now: str | None = None) -> int:
    """Write the log's notes and drop rows older than `KEEP_DAYS` before `now` (when given). Returns the rows written.
    A busy store writes nothing and keeps the notes; a transaction already open is left alone (the notes wait)."""
    if conn.in_transaction:
        return 0
    rows = log.take()
    if not rows and now is None:
        return 0
    try:
        with atomic(conn, "workday_request"):
            conn.executemany(
                "INSERT INTO workday_request(at, dc, host, method, kind, status, cf_ray, cf_mitigated, who, error) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", [astuple(r) for r in rows])
            if now is not None:
                conn.execute("DELETE FROM workday_request WHERE at < strftime('%Y-%m-%dT%H:%M:%SZ', ?, ?)",
                             (now, f"-{KEEP_DAYS} days"))
    except sqlite3.OperationalError as e:
        if not is_busy(e):
            raise
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        log.put_back(rows)
        return 0
    return len(rows)


def flush_client(conn: sqlite3.Connection, client: object) -> int:
    """`flush` the Workday notes `client` kept, when it keeps any (a `PoliteClient`); anything else writes nothing."""
    log = getattr(client, "workday_log", None)
    return flush(conn, log) if isinstance(log, WorkdayLog) else 0
