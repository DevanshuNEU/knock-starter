"""Board health on Today (job plan step 8, his rule of 2026-12-21: "nothing gets missed: late is fine, but everything
must come through"): every job source failing more than a day, grouped by what it is, with what it costs.

A board is out when it is active, its company is live (not closed, removed or merged), its latest read failed, and it
has had no good read for more than `OUT_AFTER_S` (a day): out since its last good read, else since its error streak
began. A board a reader still reads well (a Workday board its sitemap read today) is not out: that read wrote `ok`.
Two failing boards are not out yet (2026-12-22):

- one whose only failure in a row is a site that did not answer (`stopped`: a DNS error, a timeout, a 502), on a
  board the crawler reads. A board read every few days whose one read failed in a network blip has had no good read
  for days, but nothing says it is broken: it is out once it fails again on its own (the tick defers the boards of a
  blip itself, `tick.py`; this covers a lone failure it could not tell from one). Daily readers keep their own retry
  days and count from the first failure, as before;
- one awaiting its re-check after a reader change (`outreach.crawl.recheck`): its error came from a reader that is
  gone, and the crawler reads it again first.

Each out source says when its boards went out (`out_since`, the oldest last good read) and when they began failing
(`failing_since`, the oldest start of an error streak), so "last read well more than a day ago" and "failing for more
than a day" read apart.

Each out board belongs to one source, keyed by what failed (`cause` reads the error):

- `refused`: the site answered 401, 403 or 429, or showed a challenge. A Workday board is keyed by its data center
  (`wd5.myworkdayjobs.com`), since one data center serves many companies and refuses them together.
- `stopped`: the site did not answer (a timeout, no connection, a server error, an outage page, or Workday's weekend
  maintenance, which answers 303: all 80 such answers from October to Dec 26, 2026 came on a Saturday).
- `dead`: the board's address is gone (404, 410, 422, a redirect off the board, a token the site does not know, or a
  Greenhouse board missing on both the US and the EU host).
- `unreadable`: the site answered, but Knock cannot read the answer yet (a list over a cap, a count that moved during
  the read, a sitemap with no titles).
- `paused` (2026-12-26): a pause Knock planned, so not a failure: a Workday board whose last read failed (refused, no
  answer or unreadable) while its host is in a `[quiet_until]` period, or on a gated data center whose slow test has
  not ended (`outreach.crawl.sweep`). Nothing is sent, so nothing can say it reads again. `until` is when the pause
  ends, None while the test runs. A `dead` address stays dead: a pause does not bring it back. When the test gives up
  on the data center, its failing boards are failures again. When it opens it, the boards come back one at a time, so
  each stays on hold until the sweep has read it once, for at most the sweep's longest round (`tier_b_days`); the
  boards outside the gate stay on hold for `READ_AGAIN_S` after the quiet period, the time their first read takes.
- `off`: the board's reader is switched off in config (`[ats_off]`, or `[off]` of the daily readers) while its
  boards were failing: an outage turned off by hand, which still hides jobs (iCIMS since 2026-12-17). While its owner
  has named a date before which it will not be back (`[ats_back]`), it is `paused` with that date (`vendor_back`):
  nothing Knock does can bring it back sooner. Once the date passes it is `off`, and a failure, again; `until` keeps
  the date that passed. A system with a daily test that turns it back on (`[ats_test]`, `outreach.crawl.comeback`)
  stays `paused` until the test passes, and each board then until its first read, for at most a day after the last one
  is due.

`next_try_at` is when Knock asks a failing source again: the soonest of its boards' own next reads (`board.next_read_at`,
or `source_read.next_try_at` and its `source_stop` for a daily reader), the times the crawler goes by. A read already
due is due now, never a time gone by.

A company careers site (`careers_site`) is keyed by its host, every other board by its careers system. A reader
switched off whose boards were not failing (robots.txt said no from the start) is off on purpose: one quiet line,
never a failure. So is a site whose own robots.txt keeps Knock out.

What it costs: the fitting postings each out board listed in the `WINDOW_DAYS` days before it went out, summed per
source, which is about a month's worth. One job two boards of a source both list (JPMorgan's two Oracle sites) counts
once. A board whose company Knock also reads somewhere else costs nothing (2026-12-26): NVIDIA's Workday board is
paused, but the same jobs come in from NVIDIA's own careers site. That other board is on another careers system, read
well in the last `COVERED_S`, and lists at least a `COVER_SHARE` of the jobs the board out still holds open (a side
board with four jobs covers nothing). The fitting jobs freehire.me brings for a board come off that board's number, never
below zero (2026-12-27, `from_freehire`): they are in Knock, so they are not hidden. Fitting is the job list's own predicate for a software role at his level
(`outreach.pipeline.joblist`: engineering lane, US or unknown, no citizenship rule, eligible, not senior), with a level
state of fit, or not stated with a US read of yes. The job list's company size rules are left out: this is a rate, not
a list.

Reads only; the clock comes in as `now`.
"""
from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal

from outreach.crawl.cadence import add_seconds
from outreach.crawl.comeback import SPREAD_S, live_config, load_comebacks
from outreach.crawl.config import CrawlConfig, load_crawl_config
from outreach.crawl.daily.config import READER_OF, DailyConfig, load_daily_config
from outreach.crawl.recheck import awaiting_recheck
from outreach.crawl.sweep import Gate, gate_state, load_gates
from outreach.pipeline.joblist import STATE_SQL
from outreach.store.timefmt import ISO_FMT, iso_utc

__all__ = ["OUT_AFTER_S", "WINDOW_DAYS", "Kind", "Next", "OutBoard", "OutSource", "OffSource", "SourceHealth", "cause",
           "out_boards", "covered", "fitting_before", "from_freehire", "open_and_fitting", "source_health"]

OUT_AFTER_S = 86400  # failing longer than this is out
COVERED_S = 3 * 86400  # a company's other board read well this recently brings its jobs in (daily readers skip a day or two)
COVER_SHARE = 0.25  # of the open jobs on the board that is out: closed ones pile up there, since nothing closes them
READ_AGAIN_S = 86400  # after a quiet period, how long a board may wait for its first read before it is a failure
WINDOW_DAYS = 30  # the history read for the cost: the days before the board went out

Kind = Literal["refused", "stopped", "dead", "unreadable", "off", "paused"]
# What happens next, for the screen to word: `daily` a board read backs off to once a day; `retry_days` a daily
# reader waits 1 to 3 days between tries; `off_until_answers` switched off until its servers answer; `off` switched off
# for another reason; `new_address` the board needs a new address; `reader_fix` Knock's reader needs a change;
# `test` a paused data center gets its slow test; `read_again` a paused host is read as before once the pause ends;
# `vendor_back` the careers system's owner took it down and named the earliest day it is back.
Next = Literal["daily", "retry_days", "off_until_answers", "off", "new_address", "reader_fix", "test", "read_again",
               "vendor_back"]


@dataclass(frozen=True)
class OutBoard:
    """One board that is out, as `source_health` groups it."""
    board_id: int
    company_id: int
    company: str
    ats: str
    token: str
    error: str  # the board's last error, as the read wrote it
    out_since: str  # its last good read, else when its error streak began (canonical UTC)
    failing_since: str  # when its error streak began: since when it has failed every read (canonical UTC)
    kind: Kind
    site: str
    until: str | None = None  # when the pause ends, or the owner's earliest day back (canonical UTC); else None
    next_try_at: str | None = None  # when the crawler asks it again (canonical UTC); None when it does not


@dataclass(frozen=True)
class OutSource:
    kind: Kind
    ats: str  # the boards' careers system (`board.ats`)
    site: str  # what failed: the careers system, a Workday data center or a careers site's host
    next: Next
    boards: int
    out_since: str  # the oldest board's outage start: its last good read, else its error streak's start (canonical UTC)
    failing_since: str  # the oldest board's error streak start: since when it has failed every read (canonical UTC)
    fitting_per_month: int
    companies: list[tuple[int, str]]  # (company_id, name), by name
    until: str | None = None  # for `paused`: when it ends (canonical UTC), None while the test runs; for `off`: the
    #                           owner's earliest day back, now past
    next_try_at: str | None = None  # the soonest of its boards' next tries (canonical UTC); None when none is planned


@dataclass(frozen=True)
class OffSource:
    # The switched-off ATS, the daily reader's name (`workday_sitemap`, `careers_site`, `jobvite`), or the host of a
    # site whose own robots.txt keeps Knock out.
    site: str
    reason: str
    boards: int  # active boards of live companies it would read


@dataclass(frozen=True)
class SourceHealth:
    failing: list[OutSource]
    off: list[OffSource]


_REFUSED = re.compile(r"\bhttp (401|403|429)\b|challenge")
_DEAD = re.compile(r"\bhttp (404|410|422)\b|^redirect|is not a valid \S+ token|career page is inactive|boards-api\.eu\.greenhouse\.io")
_MAINTENANCE = re.compile(r"^redirect 303 from https://\S+\.myworkdayjobs\.com/")  # Workday's weekend maintenance
_STOPPED = re.compile(r"timeout|fetch failed: network|no answer|\bhttp 5\d\d\b")
_ROBOTS = re.compile(r"robots\.txt .*does not allow")
_NO_ANSWER = ("stopped",)


def cause(error: str) -> Literal["refused", "stopped", "dead", "unreadable"]:
    """What a board's last error says failed. An address that is gone wins over the rest, then a refusal, then no
    answer; anything else is an answer Knock cannot read."""
    text = " ".join((error or "").lower().split())
    if "too_large" in text:
        return "unreadable"
    if _MAINTENANCE.search(text):
        return "stopped"
    if _DEAD.search(text):
        return "dead"
    if _REFUSED.search(text):
        return "refused"
    if _STOPPED.search(text):
        return "stopped"
    return "unreadable"


def _workday_host(token: str) -> str:
    return f"{token.split('/')[0].lower()}.myworkdayjobs.com"


def _pauses(conn: sqlite3.Connection, now: str, cfg: CrawlConfig):
    """`paused(board's token, its last read) -> (yes or no, until)` for Workday boards (see `paused` in the module docstring)."""
    at, gate = _parse(now), cfg.workday_gate
    gates = load_gates(conn) if gate.gated else {}

    def back_soon(since: str | None, last_read_at: str | None, wait_s: int) -> bool:
        """Its host came back at `since` and the board has not been read since, with time left to."""
        return (since is not None and since <= now < add_seconds(since, wait_s)
                and (last_read_at is None or last_read_at < since))

    def paused(token: str, last_read_at: str | None) -> tuple[bool, str | None]:
        host = _workday_host(token)
        quiet = cfg.quiet_host(host, at)
        ends = [] if quiet is None else [_fmt(quiet[1].astimezone(timezone.utc))]
        dc = cfg.gated_dc(host)
        state, until = (None, None) if dc is None else gate_state(gates.get(dc, Gate()), gate, now)
        testing = state in ("closed", "canary", "shut")
        if testing and until is not None:
            ends.append(until)
        if quiet is not None or testing:
            return True, max(ends, default=None)
        if dc is not None:
            opened = gates.get(dc, Gate()).opened_at if state == "open" else None
            return back_soon(opened, last_read_at, gate.tier_b_days * 86400), None
        ended = max((_fmt(end.astimezone(timezone.utc)) for suffix, end in cfg.quiet_until.items()
                     if end <= at and host.endswith("." + suffix)), default=None)
        return back_soon(ended, last_read_at, READ_AGAIN_S), None

    return paused


def _site(kind: str, ats: str, token: str) -> str:
    if ats == "careers_site":
        return token.lower()
    if ats == "workday" and kind in ("refused", "paused"):
        return _workday_host(token).split(".", 1)[1]
    return ats


_NEXT: dict[str, Next] = {"refused": "daily", "stopped": "daily", "dead": "new_address", "unreadable": "reader_fix"}
_DAILY_ONLY = frozenset(a for a, r in READER_OF.items() if a != "workday")  # careers_site, jobvite: read once a day


def _parse(ts: str) -> datetime:
    return datetime.strptime(ts, ISO_FMT).replace(tzinfo=timezone.utc)


def _fmt(at: datetime) -> str:
    return at.strftime(ISO_FMT)


_LIVE = "b.active = 1 AND c.status NOT IN ('closed', 'removed') AND c.merged_into IS NULL"
# Fitting, as the job list reads a software role at his level, open or closed (see the module docstring).
FITS_SQL = _FITS = (f"d.lane = 'engineering' AND d.us <> 'no' AND d.citizenship = 0 AND d.eligibility = 'ok' "
         f"AND d.level_tier <> 'senior' AND COALESCE(d.role, 'software') = 'software' "
         f"AND ({STATE_SQL} = 'fit' OR ({STATE_SQL} = 'uncertain' AND d.us = 'yes'))")


def _fitting_jobs(conn: sqlite3.Connection, outs: list[tuple[int, str]]) -> list[tuple[int, str, str]]:
    """`(board_id, source_key, title)` of each fitting posting a board listed in the `WINDOW_DAYS` days before `since`.
    A posting freehire.me brought is not one the board listed to Knock. The boards travel as JSON, so a long list never meets SQLite's variable limit and the read writes nothing, not even
    a temp table."""
    if not outs:
        return []
    spans = json.dumps([[b, _fmt(_parse(since) - timedelta(days=WINDOW_DAYS)), since] for b, since in outs])
    return [tuple(r) for r in conn.execute(
        f"WITH o AS (SELECT value ->> 0 AS board_id, value ->> 1 AS start, value ->> 2 AS since "
        f"FROM json_each(?)) "
        f"SELECT o.board_id, p.source_key, p.title FROM o "
        f"CROSS JOIN posting p ON p.board_id = o.board_id "
        f"AND COALESCE(p.list_at, p.first_seen_at) >= o.start AND COALESCE(p.list_at, p.first_seen_at) < o.since "
        f"CROSS JOIN decision d ON d.posting_id = p.posting_id "
        f"AND d.ruleset_version = (SELECT ruleset_version FROM ruleset WHERE is_current = 1) AND {_FITS} "
        f"WHERE NOT EXISTS (SELECT 1 FROM freehire_job f WHERE f.posting_id = p.posting_id)",
        (spans,))]


def fitting_before(conn: sqlite3.Connection, outs: list[tuple[int, str]]) -> dict[int, int]:
    """Fitting postings each board listed in the `WINDOW_DAYS` days before `since`, by board id."""
    return dict(Counter(board_id for board_id, _, _ in _fitting_jobs(conn, outs)))


def from_freehire(conn: sqlite3.Connection, now: str) -> dict[int, int]:
    """Fitting jobs freehire.me brings for each board now, by board id: open, listed in the last `WINDOW_DAYS` days, and
    not listed by the board itself since Knock added them (then they are the board's own again)."""
    return dict(conn.execute(
        f"SELECT p.board_id, COUNT(*) FROM freehire_job f CROSS JOIN posting p ON p.posting_id = f.posting_id "
        f"CROSS JOIN decision d ON d.posting_id = p.posting_id "
        f"AND d.ruleset_version = (SELECT ruleset_version FROM ruleset WHERE is_current = 1) AND {_FITS} "
        f"WHERE p.closed_at IS NULL AND p.last_seen_at <= f.added_at "
        f"AND COALESCE(p.list_at, p.first_seen_at) >= ? GROUP BY p.board_id",
        (_fmt(_parse(now) - timedelta(days=WINDOW_DAYS)),)).fetchall())


def covered(conn: sqlite3.Connection, board_ids: Iterable[int], now: str) -> set[int]:
    """The boards whose company Knock reads on another careers system (see the module docstring)."""
    ids = json.dumps(sorted(set(board_ids)))
    since = _fmt(_parse(now) - timedelta(seconds=COVERED_S))
    return {r[0] for r in conn.execute(
        f"WITH n AS (SELECT board_id, COUNT(*) AS jobs FROM posting WHERE closed_at IS NULL GROUP BY board_id) "
        f"SELECT o.board_id FROM json_each(?) j JOIN board o ON o.board_id = j.value "
        f"JOIN board b ON b.company_id = o.company_id AND b.ats <> o.ats AND b.active = 1 AND b.last_read <> 'error' "
        f"AND b.last_good_read_at >= ? JOIN n AS theirs ON theirs.board_id = b.board_id "
        f"LEFT JOIN n AS mine ON mine.board_id = o.board_id "
        f"WHERE theirs.jobs >= {COVER_SHARE} * COALESCE(mine.jobs, 0)", (ids, since))}


def open_and_fitting(conn: sqlite3.Connection, board_ids: Iterable[int]) -> dict[int, tuple[int, int]]:
    """(open postings, open postings that fit him) per board, by the same fitting predicate as the cost. A board with no
    open posting is left out. Reads only."""
    ids = sorted(set(board_ids))
    if not ids:
        return {}
    rows = conn.execute(
        f"SELECT p.board_id, COUNT(*), COUNT(CASE WHEN {_FITS} THEN 1 END) FROM posting p "
        f"LEFT JOIN decision d ON d.posting_id = p.posting_id "
        f"AND d.ruleset_version = (SELECT ruleset_version FROM ruleset WHERE is_current = 1) "
        f"WHERE p.closed_at IS NULL AND p.board_id IN (SELECT value FROM json_each(?)) GROUP BY p.board_id",
        (json.dumps(ids),)).fetchall()
    return {b: (n, f) for b, n, f in rows}


def _boards_of(conn: sqlite3.Connection, ats: Iterable[str]) -> dict[str, int]:
    names = sorted(set(ats))
    if not names:
        return {}
    rows = conn.execute(
        f"SELECT b.ats, COUNT(*) FROM board b JOIN company c ON c.company_id = b.company_id "
        f"WHERE {_LIVE} AND b.ats IN ({','.join('?' * len(names))}) GROUP BY b.ats", names).fetchall()
    return {a: n for a, n in rows}


def _off_daily(daily: DailyConfig) -> dict[str, str]:
    """A daily reader switched off: careers sites and Jobvite have no other reader, so their boards are off with it.
    The Workday sitemap reader is only a fallback (the list API still reads those boards): a quiet line only."""
    return {a: daily.off[r] for a, r in READER_OF.items() if a in _DAILY_ONLY and r in daily.off}


def out_boards(conn: sqlite3.Connection, now: str, cfg: CrawlConfig | None = None,
               daily: DailyConfig | None = None) -> list[OutBoard]:
    """Every board out for more than a day (see the module docstring), by board id, each with its kind and site. The
    Needs-you sweep reads the `dead` ones: a board address that is gone asks him for the new link."""
    cfg = live_config(conn, load_crawl_config() if cfg is None else cfg)
    daily = load_daily_config() if daily is None else daily
    stamp = iso_utc(now)
    if stamp is None:
        raise ValueError("board health needs a time")
    cut = _fmt(_parse(stamp) - timedelta(seconds=OUT_AFTER_S))
    off_ats = dict(cfg.ats_off)
    off_daily = _off_daily(daily)
    rows = conn.execute(
        f"SELECT b.board_id, b.ats, b.token, b.last_error, COALESCE(b.last_good_read_at, b.streak_since) AS since, "
        f"c.company_id, c.name, b.error_streak, b.streak_since, b.last_read_at, "
        f"b.next_read_at, s.next_try_at, t.ends_at "
        f"FROM board b JOIN company c ON c.company_id = b.company_id "
        f"LEFT JOIN source_read s ON s.board_id = b.board_id "
        f"LEFT JOIN source_stop t ON t.reader = s.reader AND t.stop_key = s.stop_key "
        f"WHERE {_LIVE} AND b.last_read = 'error' "
        f"AND COALESCE(b.last_good_read_at, b.streak_since) <= ? "
        f"ORDER BY b.board_id", (cut,)).fetchall()
    rows = [r for r in rows if not _not_out_yet(r[1], r[3], r[7], r[9], off_ats, off_daily, stamp)]
    paused = _pauses(conn, stamp, cfg)
    passed = {ats: s.passed_at for ats, s in load_comebacks(conn).items() if s.passed_at and ats in cfg.ats_test}
    outs = []
    for board_id, ats, token, error, since, company_id, name, _streak, failing, read_at, next_read, daily_try, stop_ends in rows:
        why = cause(error)
        off = ats in off_ats or ats in off_daily
        until = None
        back = cfg.ats_back.get(ats)
        if off and back is not None:
            until = _fmt(back.astimezone(timezone.utc))
        if until is not None and (stamp < until or ats in cfg.ats_test):
            off, why = False, "paused"
        elif (not off and ats in passed and read_at < passed[ats]
              and stamp < add_seconds(passed[ats], SPREAD_S + READ_AGAIN_S)):
            why = "paused"  # its test passed, and its first read is still to come
        elif ats == "workday" and not off and why != "dead":
            waits, until = paused(token, read_at)
            why = "paused" if waits else why
        tries = [t for t in ((daily_try, stop_ends) if ats in _DAILY_ONLY else (next_read,)) if t is not None]
        outs.append(OutBoard(board_id=board_id, company_id=company_id, company=name, ats=ats, token=token,
                             error=error, out_since=since, failing_since=failing, kind="off" if off else why,
                             site=ats if off else _site(why, ats, token), until=until,
                             next_try_at=None if off or why == "paused" else max([stamp, *tries])))
    return outs


def source_health(conn: sqlite3.Connection, now: str, cfg: CrawlConfig | None = None,
                  daily: DailyConfig | None = None) -> SourceHealth:
    """Every source out for more than a day, the costliest first, and the readers off on purpose."""
    cfg = live_config(conn, load_crawl_config() if cfg is None else cfg)
    daily = load_daily_config() if daily is None else daily
    stamp = iso_utc(now)
    if stamp is None:
        raise ValueError("board health needs a time")
    off_ats = dict(cfg.ats_off)
    off_daily = _off_daily(daily)
    outs = out_boards(conn, stamp, cfg, daily)
    robots = [b for b in outs if b.kind == "unreadable" and _ROBOTS.search(" ".join(b.error.lower().split()))]
    kept_out = {b.board_id for b in robots}
    outs = [b for b in outs if b.board_id not in kept_out]
    prefix_of = {b.board_id: f"{b.ats}:{b.token}:" for b in outs}
    fitting: dict[int, set[tuple[str, str]]] = {}
    elsewhere = covered(conn, [b.board_id for b in outs], stamp)
    for board_id, key, title in _fitting_jobs(conn, [(b.board_id, b.out_since) for b in outs
                                                     if b.board_id not in elsewhere]):
        fitting.setdefault(board_id, set()).add((key.removeprefix(prefix_of[board_id]), title.casefold()))
    brought = from_freehire(conn, stamp)
    groups: dict[tuple[str, str, str], dict] = {}
    for b in outs:
        g = groups.setdefault((b.kind, b.ats, b.site), {"boards": 0, "since": b.out_since,
                                                        "failing": b.failing_since, "jobs": set(), "hidden": 0,
                                                        "companies": {}, "causes": [], "until": b.until,
                                                        "tries": []})
        g["boards"] += 1
        g["since"] = min(g["since"], b.out_since)
        g["failing"] = min(g["failing"], b.failing_since)
        own = fitting.get(b.board_id, set()) - g["jobs"]  # a job two boards of a source list counts once
        g["jobs"] |= own
        g["hidden"] += max(0, len(own) - brought.get(b.board_id, 0))
        g["companies"][b.company_id] = b.company
        g["causes"].append((cause(b.error), b.error))
        g["tries"] += [b.next_try_at] if b.next_try_at else []
    failing = []
    for (kind, ats, site), g in groups.items():
        failing.append(OutSource(
            kind=kind, ats=ats, site=site, next=_next_of(kind, ats, site, g["causes"], cfg), boards=g["boards"],
            out_since=g["since"], failing_since=g["failing"], fitting_per_month=g["hidden"], until=g["until"],
            next_try_at=min(g["tries"], default=None),
            companies=sorted(g["companies"].items(), key=lambda kv: (kv[1].casefold(), kv[0]))))
    failing.sort(key=lambda s: (-s.fitting_per_month, -s.boards, s.out_since, s.site))
    failing_off = {s.ats for s in failing if s.kind == "off" or s.next == "vendor_back"}
    quiet = {**off_ats, **off_daily}
    if "workday_sitemap" in daily.off:
        quiet["workday_sitemap"] = daily.off["workday_sitemap"]
    counts = _boards_of(conn, [*quiet, "workday"])
    counts["workday_sitemap"] = counts.get("workday", 0)
    off = [OffSource(site=ats, reason=why, boards=counts.get(ats, 0))
           for ats, why in sorted(quiet.items()) if ats not in failing_off]
    off += [OffSource(site=site, reason=error, boards=n)
            for (site, error), n in sorted(Counter((b.site, b.error) for b in robots).items())]
    return SourceHealth(failing=failing, off=off)


def _not_out_yet(ats: str, error: str, error_streak: int, last_read_at: str | None, off_ats: dict[str, str],
                 off_daily: dict[str, str], now: str) -> bool:
    """A failing board that is not out yet (see the module docstring): a lone `stopped` failure on a board the crawler
    reads, or a board awaiting its re-check after a reader change. A reader switched off reads nothing, so its boards
    are counted as they are."""
    if ats in off_ats or ats in off_daily:
        return False
    if awaiting_recheck(ats, "error", last_read_at, now=now):
        return True
    if ats in _DAILY_ONLY:
        return False
    return error_streak < 2 and cause(error) == "stopped"


def _next_of(kind: str, ats: str, site: str, causes: list[tuple[str, str]], cfg: CrawlConfig) -> Next:
    if kind == "paused":
        if ats in cfg.ats_off:
            return "vendor_back"
        return "test" if cfg.gated_dc(f"any.{site}") else "read_again"
    if kind == "off":
        stopped = sum(1 for why, _ in causes if why in _NO_ANSWER)
        return "off_until_answers" if 2 * stopped > len(causes) else "off"
    if kind in ("refused", "stopped") and ats in _DAILY_ONLY:
        return "retry_days"
    return _NEXT[kind]
