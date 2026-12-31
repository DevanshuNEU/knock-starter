"""The polite wrapper: per-host spacing and a circuit breaker around any HttpClient (#21).

It adds nothing else: no retries, no parsing, no judgment of a status beyond "did this host push back". The
declared User-Agent comes from the crawl config. A host that keeps failing trips its bucket and the crawler defers
that bucket's boards with no streak change (a tripped bucket is an outage, not a finding about any one board). A host
of an ATS whose reader is switched off (`ats_off`, #46) is never sent to: `HostOff`, a `HostTripped`.

An ATS whose tenants sit on their own domains (iCIMS Jibe sites, #220) shares no host suffix to space by. Its reader
sends inside `sent_by(<ats>)`, and each host it sends to waits that ATS's `[ats_interval_s]` between requests, on its
own key; the host keeps that wait for every later request through this client, whoever sends it.

A gated Workday data center (`[workday_sweep] gated`, 2026-12-22) is sent nothing (`HostGated`, a `HostTripped`)
unless the request is sent inside `gate_pass(dc, who)` for that data center, which only the canary and the sweep do
(`outreach.crawl.sweep`). Every request to a Workday data center is noted in the client's `workday_log` with its
status and Cloudflare's headers (`outreach.crawl.wdlog`); the run that owns the store writes the notes.
"""
from __future__ import annotations

import contextlib
import email.utils
import re
import threading
import time
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from outreach.crawl.config import CrawlConfig, workday_dc
from outreach.crawl.wdlog import WorkdayLog
from outreach.net import FetchError, HttpClient, Response
from outreach.store.timefmt import ISO_FMT

__all__ = ["HostTripped", "HostOff", "HostQuiet", "HostGated", "Trip", "bucket_for", "spacing_key", "sent_by",
           "gate_pass", "PoliteClient"]

_sender = threading.local()
_gate = threading.local()


@contextlib.contextmanager
def gate_pass(dc: str, who: str):
    """Let the requests this thread sends inside the block reach the gated Workday data center `dc` (`wd5`), and note
    them in the Workday log as `who`'s (`canary` or `sweep`). Only `outreach.crawl.sweep` uses it."""
    before = getattr(_gate, "pass_", None)
    _gate.pass_ = (dc, who)
    try:
        yield
    finally:
        _gate.pass_ = before


@contextlib.contextmanager
def sent_by(ats: str):
    """Mark the requests this thread sends inside the block as `ats`'s reader's (#220), so a `PoliteClient` spaces each
    host by that ATS's `[ats_interval_s]` as well as by its bucket. Any client wrapper in between passes the request on
    in the same thread, so the mark reaches the polite client without a new argument on every client."""
    before = getattr(_sender, "ats", None)
    _sender.ats = ats
    try:
        yield
    finally:
        _sender.ats = before


class HostTripped(Exception):
    """A bucket's breaker is open, so the request was not sent. Not a FetchError: an adapter that turns fetch
    failures into an `error` read must not swallow this, because it says nothing about the board."""

    def __init__(self, bucket: str):
        super().__init__(f"{bucket}: too many failures, not sending")
        self.bucket = bucket


class HostQuiet(HostTripped):
    """The host is in a `[quiet_until]` period, so the request was not sent. Handled as an open breaker: the board is
    deferred and nothing is written against it."""

    def __init__(self, bucket: str, host: str, suffix: str, until: datetime):
        Exception.__init__(self, f"{host}: quiet until {until.isoformat()} ({suffix}), not sending")
        self.bucket, self.host, self.suffix, self.until = bucket, host, suffix, until


class HostGated(HostTripped):
    """The host is on a gated Workday data center (`[workday_sweep] gated`), which only the canary and the sweep may
    read, so the request was not sent. Handled as an open breaker: the board is deferred and nothing is written."""

    def __init__(self, bucket: str, host: str, dc: str):
        Exception.__init__(self, f"{host}: {dc} is read by the Workday canary and sweep only, not sending")
        self.bucket, self.host, self.dc = bucket, host, dc


class HostOff(HostTripped):
    """The host belongs to an ATS whose reader is switched off in config.toml (#46), so the request was not sent. A
    HostTripped, so every caller treats it as an outage (a deferral, no streak change, no item), never as a finding
    about a board or a page."""

    def __init__(self, bucket: str, host: str, ats: str, reason: str):
        Exception.__init__(self, f"{host}: the {ats} reader is switched off ({reason}), not sending")
        self.bucket, self.host, self.ats, self.reason = bucket, host, ats, reason


@dataclass(frozen=True)
class Trip:
    """What opened a bucket's breaker (#327): the HTTP status (None for a network failure or a timeout), the address,
    the seconds its Retry-After asked for (None when it sent none), and the reason in one word: `too_many` (429),
    `refused` (403), `server_error` (5xx), `redirect` (a redirect answer to a POST), `network` or `timeout`."""
    status: int | None
    url: str
    retry_after_s: float | None
    reason: str


def _reason(status: int | None, kind: str = "") -> str:
    if status is None:
        return "timeout" if kind == "timeout" else "network"
    if status == 429:
        return "too_many"
    if status in _REDIRECTS:
        return "redirect"
    return "refused" if status == 403 else "server_error"


def _retry_after(headers: Mapping[str, str]) -> float | None:
    """Seconds from a Retry-After header: a number of seconds, or an HTTP date taken against the answer's own Date (or
    now when it has none). None when there is none or it cannot be read."""
    value = (headers.get("retry-after") or "").strip()
    if not value:
        return None
    if value.isdigit():
        return float(value)
    try:
        when = email.utils.parsedate_to_datetime(value)
        sent = headers.get("date")
        base = email.utils.parsedate_to_datetime(sent) if sent else None
    except (TypeError, ValueError):
        return None
    if base is None:
        base = datetime.now(timezone.utc)
    return max(0.0, (when - base).total_seconds())


def bucket_for(host: str, cfg: CrawlConfig) -> str:
    """The longest configured suffix that matches `host` (the suffix itself or a subdomain of it), else the host."""
    host = host.lower().rstrip(".")
    best = ""
    for suffix in cfg.host_interval_s:
        if (host == suffix or host.endswith("." + suffix)) and len(suffix) > len(best):
            best = suffix
    return best or host


def spacing_key(host: str, cfg: CrawlConfig) -> str:
    """What a request waits behind: the host itself when its bucket is in `split_hosts` (each tenant of an ATS is its
    own server), else the bucket. The breaker always counts by bucket."""
    bucket = bucket_for(host, cfg)
    return host.lower().rstrip(".") if bucket in cfg.split_hosts else bucket


_REDIRECTS = (301, 302, 303, 307, 308)
_HTTP_STATUS = re.compile(r"\bHTTP (\d{3})\b")


def _host(url: str) -> str:
    return (urllib.parse.urlsplit(url).hostname or "").lower()


def _status_of(e: FetchError) -> int | None:
    """The HTTP status a failed download reports in its message ("<url>: HTTP 404"), else None."""
    m = _HTTP_STATUS.search(str(e))
    return int(m.group(1)) if m else None


class PoliteClient:
    def __init__(self, inner: HttpClient, cfg: CrawlConfig, *, clock=time.monotonic, sleep=time.sleep,
                 wall=lambda: datetime.now(timezone.utc)):
        self.inner = inner
        self.cfg = cfg
        self._clock = clock
        self._sleep = sleep
        self._wall = wall  # the date and time now, for `[quiet_until]`, the gate and the Workday log
        self.workday_log = WorkdayLog()  # every request to a Workday data center, for the run to write
        # One lock guards the three dicts below and nothing else: never a sleep, never a request. Several worker
        # threads share one client (#158).
        self._lock = threading.Lock()
        self._next_start: dict[str, float] = {}
        self._failures: dict[str, int] = {}
        self._floors: dict[str, float] = {}  # spacing key -> the longest [ats_interval_s] a reader sent to it with
        self._trips: dict[str, Trip] = {}  # bucket -> what opened its breaker in this client (#327)

    def tripped(self, bucket: str) -> bool:
        with self._lock:
            return self._failures.get(bucket, 0) >= self.cfg.breaker_failures

    def trips(self) -> dict[str, Trip]:
        """The buckets whose breaker opened in this client, each with what opened it (#327). A bucket `pause`d from an
        earlier run is not here: nothing new tripped it."""
        with self._lock:
            return dict(self._trips)

    def pause(self, bucket: str) -> None:
        """Open `bucket`'s breaker before any request: a site still paused from an earlier run (#327)."""
        with self._lock:
            self._failures[bucket] = self.cfg.breaker_failures

    def _headers(self, headers: Mapping[str, str] | None) -> dict[str, str]:
        merged = {k: v for k, v in (headers or {}).items() if k.lower() != "user-agent"}
        merged["User-Agent"] = self.cfg.user_agent
        return merged

    def _begin(self, url: str) -> str:
        """Refuse a switched-off ATS's host and a tripped bucket, wait out the bucket's spacing, then refuse a bucket
        that tripped meanwhile. Returns the bucket. Every request and every redirect hop starts here, so nothing
        reaches a switched-off host."""
        host = _host(url)
        bucket = bucket_for(host, self.cfg)
        ats = self.cfg.off_host(host)
        if ats is not None:
            raise HostOff(bucket, host, ats, self.cfg.ats_off[ats])
        quiet = self.cfg.quiet_host(host, self._wall())
        if quiet is not None:
            raise HostQuiet(bucket, host, *quiet)
        dc = self.cfg.gated_dc(host)
        if dc is not None and (getattr(_gate, "pass_", None) or ("", ""))[0] != dc:
            raise HostGated(bucket, host, dc)
        key = spacing_key(host, self.cfg)
        interval = self.cfg.host_interval_s.get(bucket, self.cfg.default_host_interval_s)
        floor = self.cfg.ats_interval_s.get(getattr(_sender, "ats", None) or "", 0.0)
        with self._lock:
            if self._failures.get(bucket, 0) >= self.cfg.breaker_failures:
                raise HostTripped(bucket)
            if floor > self._floors.get(key, 0.0):
                self._floors[key] = floor
            interval = max(interval, self._floors.get(key, 0.0))
            # Reserve this request's start slot under the lock, then wait for it outside the lock. A split bucket
            # with a site-wide gap (#327) reserves a slot on the bucket too, and the later of the two wins.
            now = self._clock()
            due = self._next_start.get(key, now)
            site_gap = self.cfg.bucket_interval_s.get(bucket) if key != bucket else None
            if site_gap is not None:
                due = max(due, self._next_start.get(bucket, now))
            start = max(now, due)
            self._next_start[key] = start + interval
            if site_gap is not None:
                self._next_start[bucket] = start + site_gap
        wait = max(0.0, due - now)
        if wait:
            self._sleep(wait)
            # Another worker's 429 may have opened the breaker while this one slept. The switched-off check needs
            # no repeat: the config never changes.
            if self.tripped(bucket):
                raise HostTripped(bucket)
        return bucket

    def _failed(self, bucket: str, trip: Trip, *, at_once: bool = False) -> None:
        with self._lock:
            before = self._failures.get(bucket, 0)
            self._failures[bucket] = self.cfg.breaker_failures if at_once else before + 1
            if before < self.cfg.breaker_failures <= self._failures[bucket]:
                self._trips[bucket] = trip

    def _reset(self, bucket: str) -> None:
        with self._lock:
            self._failures[bucket] = 0

    def _judge(self, bucket: str, status: int, url: str, headers: Mapping[str, str] | None = None, *,
               post: bool = False) -> None:
        """A redirect answer to a POST is pushback (#327): Workday answered its list POST with 303 in bursts."""
        trip = Trip(status, url, _retry_after(headers or {}) if status == 429 else None, _reason(status))
        if status == 429:
            self._failed(bucket, trip, at_once=True)
        elif status == 403 or status >= 500 or (post and status in _REDIRECTS):
            self._failed(bucket, trip)
        elif status < 400 or status in (404, 410):
            self._reset(bucket)
        # any other 4xx says nothing about the host: the count stays where it is

    def _failed_fetch(self, bucket: str, url: str, e: FetchError) -> None:
        """Count a FetchError. A too_large body is the page's size, not the host's health. A status carried in the
        message (a failed download) counts as the same status on get."""
        if e.kind == "too_large":
            return
        status = _status_of(e)
        if status is not None:
            self._judge(bucket, status, url)
        else:
            self._failed(bucket, Trip(None, url, None, _reason(None, e.kind)))

    def _note(self, url: str, method: str, r: Response | None = None, e: FetchError | None = None) -> None:
        """Keep a Workday request in `workday_log` (any other host is not kept)."""
        if workday_dc(_host(url)) is None:
            return
        at = self._wall().astimezone(timezone.utc).strftime(ISO_FMT)
        who = (getattr(_gate, "pass_", None) or ("", "crawler"))[1]
        self.workday_log.note(url, method, at=at, who=who, status=None if r is None else r.status,
                              headers=None if r is None else r.headers, error="" if e is None else str(e))

    def _get_once(self, url: str, headers: Mapping[str, str] | None, max_bytes: int | None = None) -> Response:
        bucket = self._begin(url)
        extra = {} if max_bytes is None else {"max_bytes": max_bytes}
        try:
            r = self.inner.get(url, self._headers(headers), **extra)
        except FetchError as e:
            self._note(url, "GET", e=e)
            self._failed_fetch(bucket, url, e)
            raise
        self._note(url, "GET", r)
        self._judge(bucket, r.status, url, r.headers)
        return r

    def get(self, url: str, headers: Mapping[str, str] | None = None, *, follow_redirects: bool = False,
            max_bytes: int | None = None) -> Response:
        """Redirects are followed here, never by the inner client, so each hop is spaced and counted in its own
        host's bucket. A hop to another host does not carry the caller's headers (the User-Agent is added again).
        `max_bytes` caps each response of this call only (#153); None keeps the inner client's own cap."""
        r = self._get_once(url, headers, max_bytes)
        hops = 0
        while follow_redirects and r.status in _REDIRECTS and r.headers.get("location") and hops < self.cfg.max_redirects:
            hops += 1
            target = urllib.parse.urljoin(url, r.headers["location"])
            if _host(target) != _host(url):
                headers = {}
            url = target
            r = self._get_once(url, headers, max_bytes)
        return r

    def post(self, url: str, body: bytes, headers: Mapping[str, str] | None = None) -> Response:
        bucket = self._begin(url)
        try:
            r = self.inner.post(url, body, self._headers(headers))
        except FetchError as e:
            self._note(url, "POST", e=e)
            self._failed_fetch(bucket, url, e)
            raise
        self._note(url, "POST", r)
        self._judge(bucket, r.status, url, r.headers, post=True)
        return r

    def download(self, url: str, dest: Path, headers: Mapping[str, str] | None = None) -> int:
        bucket = self._begin(url)
        try:
            n = self.inner.download(url, dest, self._headers(headers))
        except FetchError as e:
            self._failed_fetch(bucket, url, e)
            raise
        self._reset(bucket)
        return n
