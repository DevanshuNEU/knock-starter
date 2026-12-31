"""Apply today (job plan step 4, his ruling of 2026-12-21): the fitting jobs of the last 48 hours, ranked for applying.

Why: about 135 postings a week fit his level, and since mid-November about 2 or 3 a week got an application. Big
companies hire through a steady process, so they come first.

Which postings: the job list's Your level tab (`outreach.pipeline.joblist.query`, so every rule of that tab holds: open,
engineering, US or unknown, no citizenship rule, eligible, not senior, at his level, not at a no-go or staffing company,
not passed, not applied to, not at a company of 10 or fewer people), listed in the last `HOURS` hours (a posting with no
known date is not in it), and not at a company he closed or removed (`company.status`).

Order, by rank and then newest first:

1. `big`: a large company, more than `LARGE_OVER` (1,000) people on record or on the big employer list
   (`joblist.big_list_ids`), as the job list reads it.
2. `big`: any other big company, more than `BIG_OVER` (300) people, or guessed big as the job list guesses it.
3. `everify` or `h1b`, one place: E-Verify enrolled on record, else H-1B approvals on the H-1B list
   (`outreach.h1b.lookup`). With no list built nothing ranks on H-1B and `h1b_known` is False, so the page can say so.
4. `other`: the rest.

Each row also carries its company's E-Verify fact (`everify`: enrolled, not_enrolled, or None with no fact yet), so the
page can offer the public search and his own answer where Knock has none (job plan step 7). Facts are read live: a fact
stored by the lookup job or by his click re-ranks the row on the next read.

Each row carries the one fact that ranked it, in plain words; a size from an open band ("10000+") says "10,000 or more
people". Its time says what it is (`time_kind`): `posted`, the board's own time; `date`, a board that gives only the
day; `found`, Knock's first sighting (the job list's three kinds, `postedLabel` on the page). `applied_today` counts
the postings whose application day (the Applied list's own day) is today in New York; `TARGET` is the recommended
number a day.

Reads only; the clock comes in as `now`.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Literal

from outreach.h1b import lookup as h1b_lookup
from outreach.outcomes.windows import ny_day
from outreach.pipeline.joblist import BIG_OVER, LARGE_OVER, JobFilters, JobRow, big_list_ids, query
from outreach.ranking.common import canonical_ids

__all__ = ["HOURS", "TARGET", "ApplyRow", "ApplyToday", "apply_today", "applied_today"]

HOURS = 48  # how far back a posting counts as new
TARGET = 5  # applications a day he aims for (recommended, his call)
_LIMIT = 1000  # the most rows read from the job list: far above any 48 hours seen
_CLOSED = ("closed", "removed")

Rank = Literal["big", "everify", "h1b", "other"]
TimeKind = Literal["posted", "date", "found"]
EVerify = Literal["enrolled", "not_enrolled"]


@dataclass(frozen=True)
class ApplyRow:
    posting_id: int
    title: str
    url: str
    company_id: int  # the survivor of any merge
    company_name: str
    list_at: str  # when it was posted (canonical UTC)
    time_kind: TimeKind  # what `list_at` is: the board's time, the board's day, or Knock's first sighting
    rank: Rank
    fact: str  # the one fact that ranked it: "Big company, 12,000 people", "E-Verify enrolled", "14 H-1B approvals"
    everify: EVerify | None = None  # the company's E-Verify fact; None: none on record yet
    freehire_seen_at: str | None = None  # from freehire.me: when it last saw the job open; None for every other source


@dataclass(frozen=True)
class ApplyToday:
    rows: list[ApplyRow]
    applied_today: int
    target: int
    h1b_known: bool  # an H-1B list is built, so H-1B history ranked the list


def _people(n: int, open_band: bool) -> str:
    return f"{n:,} or more people" if open_band else f"{n:,} {'person' if n == 1 else 'people'}"


def _time_kind(r: JobRow) -> TimeKind:
    if r.posted_at is not None:
        return "posted" if r.posted_at == r.list_at else "found"
    return "found" if r.list_at == r.first_seen_at else "date"


def _ranked(r: JobRow, large: frozenset[int], open_band: bool) -> tuple[int, Rank, str]:
    """The row's place (0 first), its rank and the fact that put it there. `open_band`: its size is a band's floor."""
    if r.company_id in large or (r.size or 0) > LARGE_OVER:
        return 0, "big", f"Big company, {_people(r.size, open_band)}" if r.size else "Big company"
    if r.big:
        return 1, "big", f"Big company, {_people(r.size, open_band)}" if r.size else "Big company, size not known"
    if r.everify:
        return 2, "everify", "E-Verify enrolled"
    tag = h1b_lookup.tag_for(r.company_name)
    if tag is not None and tag.total > 0:
        return 2, "h1b", f"{tag.total:,} H-1B {'approval' if tag.total == 1 else 'approvals'}"
    return 3, "other", _people(r.size, open_band) if r.size else "Size not known"


def applied_today(conn: sqlite3.Connection, now: str) -> int:
    """Postings he applied to today in New York: one per posting, on the Applied list's day (the application row's
    day, else its first live touch's New York day)."""
    today = ny_day(now)
    n = 0
    for applied_on, sent_at in conn.execute(
            "SELECT (SELECT a.applied_on FROM application a WHERE a.posting_id = t.posting_id "
            "ORDER BY a.application_id LIMIT 1), min(t.sent_at) FROM outreach_touch t "
            "WHERE t.channel = 'application' AND t.undone_at IS NULL AND t.posting_id IS NOT NULL "
            "GROUP BY t.posting_id"):
        if (applied_on or ny_day(sent_at)) == today:
            n += 1
    return n


def apply_today(conn: sqlite3.Connection, now: str, staffing: frozenset[int] | None = None) -> ApplyToday:
    """The list, ranked. `staffing` is `joblist.staffing_ids(conn)` when the caller already holds it for this store."""
    page = query(conn, now, JobFilters(view="your_level", window_days=0, window_hours=HOURS), None, _LIMIT, staffing)
    ids = sorted({r.company_id for r in page.rows})
    closed = {cid for (cid,) in conn.execute(
        "SELECT company_id FROM company WHERE company_id IN (SELECT value FROM json_each(?)) "
        "AND status IN (SELECT value FROM json_each(?))", (json.dumps(ids), json.dumps(_CLOSED)))}
    # A size read from an open band ("10000+" has no top): the company and the band's floor.
    open_bands = {(cid, low) for cid, low in conn.execute(
        "SELECT company_id, num_low FROM company_fact WHERE fact = 'size' AND num_high IS NULL "
        "AND company_id IN (SELECT value FROM json_each(?))", (json.dumps(ids),))}
    everify = dict(conn.execute(
        "SELECT company_id, value FROM company_fact WHERE fact = 'everify' "
        "AND company_id IN (SELECT value FROM json_each(?))", (json.dumps(ids),)).fetchall())
    large = big_list_ids(conn, canonical_ids(conn))
    ranked = []
    for r in page.rows:
        if r.company_id in closed or r.list_at is None:
            continue
        place, rank, fact = _ranked(r, large, (r.company_id, r.size) in open_bands)
        ranked.append((place, r.list_at, r.posting_id, ApplyRow(
            posting_id=r.posting_id, title=r.title, url=r.url, company_id=r.company_id, company_name=r.company_name,
            list_at=r.list_at, time_kind=_time_kind(r), rank=rank, fact=fact, everify=everify.get(r.company_id),
            freehire_seen_at=r.freehire_seen_at)))
    # Newest first inside each place: sort by posting id, then time descending, then place (each sort is stable).
    ranked.sort(key=lambda x: x[2])
    ranked.sort(key=lambda x: x[1], reverse=True)
    ranked.sort(key=lambda x: x[0])
    return ApplyToday(rows=[x[3] for x in ranked], applied_today=applied_today(conn, now), target=TARGET,
                      h1b_known=h1b_lookup.has_list())
