"""One once-a-day reader's own client: its breaker, its spacing, robots.txt and the declared User-Agent (#7B).

Every request a reader sends goes through `DailyClient.get`, which keeps the politeness rules in code:

- it sends the declared User-Agent and no other header, the same on every request (no rotation, no browser headers);
- it asks for robots.txt first (once a day per host, `RobotsStore`) and refuses a path the file disallows
  (`Disallowed`) without sending it;
- it waits `page_gap_s` between two requests to one host, and `group_gap_s` between two requests to one stop key (a
  Workday data center serves many tenants);
- its breaker is its own: the first 429, 403, challenge page, 5xx, timeout or network failure from a stop key stops
  that key for the rest of the day (`Refused`, a `HostTripped`, so an ingest ends its fetches and never writes it
  as a finding about one board). Nothing more goes to that key from this client; the pass keeps the stop in the store
  so the next run does not ask either. Redirects are followed by hand, each hop checked and spaced the same way.
"""
from __future__ import annotations

import re
import time
import urllib.parse
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from outreach.crawl.daily.robots import Robots, from_answer
from outreach.crawl.polite import HostTripped
from outreach.net import FetchError, HttpClient, Response

__all__ = ["Refused", "Disallowed", "RobotsStore", "DailyClient", "refusal", "host_of"]

_REDIRECTS = (301, 302, 303, 307, 308)
# Pages a bot wall shows instead of the answer: Cloudflare's "Just a moment..." and "Attention Required!", its
# challenge scripts, Akamai's "Access Denied" with a reference number, Imperva's resource and PerimeterX's captcha.
_CHALLENGE = re.compile(
    rb"<title>\s*(?:just a moment|attention required|access denied|pardon our interruption|request rejected)"
    rb"|/cdn-cgi/challenge-platform/|cf-chl-|_Incapsula_Resource|px-captcha|captcha-delivery\.com",
    re.I)


def host_of(url: str) -> str:
    return (urllib.parse.urlsplit(url).hostname or "").lower()


def refusal(resp: Response) -> str | None:
    """Why the answer means the host is refusing the reader, or None when it is an answer to read."""
    if resp.status == 429:
        return "HTTP 429"
    if resp.status == 403:
        return "HTTP 403"
    if resp.status >= 500:
        return f"HTTP {resp.status}"
    if _CHALLENGE.search(resp.body[:32768]):
        return "a challenge page"
    return None


class Refused(HostTripped):
    """The stop key refused the reader (or already did today): nothing more is sent to it from this client."""

    def __init__(self, reader: str, stop_key: str, why: str):
        Exception.__init__(self, f"{stop_key} stopped for the day: {why}")
        self.bucket, self.reader, self.stop_key, self.why = stop_key, reader, stop_key, why


class Disallowed(Exception):
    """robots.txt does not let this crawler fetch the path, so it was not sent."""


class RobotsStore(Protocol):
    """Where robots.txt answers are kept between runs: `load(host)` gives `(status, body)` while fresh, else None."""

    def load(self, host: str) -> tuple[int, str] | None:
        ...

    def save(self, host: str, status: int, body: str) -> None:
        ...


@dataclass
class _Memory:
    """A RobotsStore that forgets when the process ends (tests, and a pass with no store)."""
    kept: dict

    def load(self, host):
        return self.kept.get(host)

    def save(self, host, status, body):
        self.kept[host] = (status, body)


class DailyClient:
    def __init__(self, inner: HttpClient, reader: str, *, user_agent: str, page_gap_s: float, group_gap_s: float,
                 stop_key_of: Callable[[str], str], robots: RobotsStore | None = None,
                 stopped: dict[str, str] | None = None, max_redirects: int = 3,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 quiet: Callable[[str], str | None] = lambda host: None,
                 note: Callable[[str, Response | None, str], None] = lambda url, resp, error: None):
        if "@" in user_agent:
            raise ValueError("the User-Agent must not carry an email address")
        self.inner, self.reader, self.user_agent = inner, reader, user_agent
        self.page_gap_s, self.group_gap_s = page_gap_s, group_gap_s
        self.stop_key_of = stop_key_of
        self.robots_store = robots if robots is not None else _Memory({})
        self.stopped: dict[str, str] = dict(stopped or {})  # stop key -> why, those stopped before this run included
        self.new_stops: dict[str, str] = {}  # the keys this client stopped
        self.max_redirects = max_redirects
        self._clock, self._sleep = clock, sleep
        self.quiet = quiet  # host -> why it is quiet or gated (`[quiet_until]`, `[workday_sweep]`), else None
        self.note = note  # told of every request sent: (url, answer or None, error text), for the Workday log
        self._next: dict[str, float] = {}
        self._robots: dict[str, Robots] = {}
        self.requests: Counter[str] = Counter()  # requests sent, per host
        self.kinds: Counter[str] = Counter()  # requests sent, per kind: robots, sitemap, list, page

    # The one request path. Returns the answer or raises Refused or Disallowed (or FetchError for a body too large).
    def get(self, url: str, *, kind: str = "page", max_bytes: int | None = None) -> Response:
        hops = 0
        while True:
            resp = self._get(url, kind, max_bytes, check_robots=True)
            target = resp.headers.get("location")
            if resp.status not in _REDIRECTS or not target or hops >= self.max_redirects:
                return resp
            hops += 1
            url = urllib.parse.urljoin(url, target)

    def robots(self, host: str) -> Robots:
        """The host's rules: kept in memory for this run, else from the store while fresh, else asked once."""
        host = host.lower()
        if host in self._robots:
            return self._robots[host]
        stored = self.robots_store.load(host)
        if stored is None:
            resp = self._get(f"https://{host}/robots.txt", "robots", 2_000_000, check_robots=False)
            stored = (resp.status, resp.text() if resp.status == 200 else "")
            if resp.status in _REDIRECTS:  # a moved robots.txt: RFC 9309 follows up to five; one is plenty here
                target = urllib.parse.urljoin(f"https://{host}/robots.txt", resp.headers.get("location", ""))
                if host_of(target) == host:
                    again = self._get(target, "robots", 2_000_000, check_robots=False)
                    stored = (again.status, again.text() if again.status == 200 else "")
                else:
                    stored = (404, "")  # robots.txt moved to another host: no rules for this one
            self.robots_store.save(host, *stored)
        status, body = stored
        rules = from_answer(status, body) if status == 200 or 400 <= status < 500 else from_answer(404, "")
        self._robots[host] = rules
        return rules

    def _stop(self, key: str, why: str) -> Refused:
        if key not in self.stopped:
            self.stopped[key] = why
            self.new_stops[key] = why
        return Refused(self.reader, key, self.stopped[key])

    def _wait(self, host: str, key: str) -> None:
        now = self._clock()
        due = max(self._next.get("h:" + host, now), self._next.get("k:" + key, now))
        start = max(now, due)
        self._next["h:" + host] = start + self.page_gap_s
        self._next["k:" + key] = start + self.group_gap_s
        if start > now:
            self._sleep(start - now)

    def _get(self, url: str, kind: str, max_bytes: int | None, *, check_robots: bool) -> Response:
        host = host_of(url)
        if not host or urllib.parse.urlsplit(url).scheme not in ("http", "https"):
            raise Disallowed(f"{url!r} is not a web address")
        key = self.stop_key_of(host)
        if key in self.stopped:
            raise Refused(self.reader, key, self.stopped[key])
        why = self.quiet(host)
        if why is not None:  # not a stop: nothing was refused, and nothing is written for it
            raise Refused(self.reader, key, why)
        if check_robots and not self.robots(host).allows(url):
            raise Disallowed(f"robots.txt on {host} does not allow {urllib.parse.urlsplit(url).path}")
        self._wait(host, key)
        extra = {} if max_bytes is None else {"max_bytes": max_bytes}
        try:
            resp = self.inner.get(url, {"User-Agent": self.user_agent}, **extra)
        except FetchError as e:
            self.note(url, None, str(e))
            self.requests[host] += 1
            self.kinds[kind] += 1
            if e.kind == "too_large":
                raise
            raise self._stop(key, f"no answer ({e.kind})") from e
        self.note(url, resp, "")
        self.requests[host] += 1
        self.kinds[kind] += 1
        why = refusal(resp)
        if why:
            raise self._stop(key, why)
        return resp
