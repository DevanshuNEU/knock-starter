"""The job list (#156): open engineering postings at his level, newest posted first, with the facts he checks.

One read, no score: he reads every posting himself. The current decision is joined by its key with the current
ruleset (never through the `current_decision` view, which SQLite materializes and scans per row), company facts come
from the `company_fact` view for the company the posting belongs to after any merge, and every filter is in SQL, so a
page costs one pass over the open postings and one count, never a query per row.

The list reads the decision's columns:

- Listed at all: open, lane `engineering`, `us <> 'no'`, no citizenship rule, eligibility `ok`, tier not `senior`, the
  company not an active no-go, and the posting neither passed (`passed_posting_ids`) nor applied to
  (`applied_posting_ids`, #218).
- Big (#172): a company is big when its size is over 300, or its size is unknown and either it has more than 50 open
  postings read as US (counted over the company and every company merged into it) or it has an active Workday or
  Oracle board (`ENTERPRISE_ATS`). The guess is made once per company, in `co`; the row's `size` stays null for it.
- Large (2026-12-21, big companies seen): more than 1,000 people on record, or on the big employer list (a
  `big_employer` row, or a name on the giants list, `outreach/ranking/giants.toml`), across the company's merged family.
- Tiny (2026-12-21): a size on record of 10 or fewer people. Unknown size is never tiny.
- Your level (#154, #172): `level_state = 'fit'`, or `uncertain` at a company that is not big; and at a big company
  (known or guessed) the posting's US read must also be `yes`. At a large company an `uncertain` posting whose US read
  is `yes` is at his level too, unless its title reads senior or lead (`outreach.rules.list_level.reads_senior`: senior,
  staff, principal, lead, manager and similar). A posting that fits at a tiny company is set aside instead (the Set aside tab). Higher
  levels: every other listed software posting (`uncertain` at a big company that is not large or whose title reads
  senior, `fit` or `uncertain` at a big company with no US read of yes, `reject`).
- Nothing a filter takes out of Your level is dropped (his rule, 2026-12-21: "we don't miss anything"): it stays in
  Higher levels or Set aside, and the row says why (`aside`). A row from before migration 0007
  that the rebuild has not reached has no state yet: it falls back to the v1 rule (`fit` when `level_ok = 1`, else
  `uncertain` for tier `not_stated` or `open`, else `reject`), so such a row is listed as it was before #154 and
  changes only when the rebuild gives it a real state.
- The level tag: `fit` and `reject` show the tier (new grad, early career, SDE 1, SDE 2); `uncertain` shows "level not
  stated", whatever its tier; a `fit` posting whose tier is `not_stated` or `open` shows "entry level".
- List time (#193, design 4.4): `posting.list_at`, written once by the crawler (`outreach.crawl.row_clock.list_at`).
  NULL means the date is not known: such a row is in the Date unknown group, after every dated row in every window
  and never filtered out by one. The row also carries the board's own time (`posted_at`), the first sighting, the
  seen gap, `first_read` (no seen gap: the board's first read, or a row from before the gap was kept) and, for a
  repost, the first sighting of the posting it repeats (`reposted_from`).
- Reached (#195): `contacted_on` is the newest day he reached the company, a person contacted there (every channel)
  or his own Done mark (`outreach.pipeline.reached`); the not contacted filter hides every company that has one.
- Windows: a dated row is in the 7, 30, 60 or 90 day window when its list time is at or after 00:00 New York that
  many days before today.
- H-1B chip (#309): `has` keeps the companies whose name the H-1B list holds with approvals (any trend), `none` the
  rest, `any` all. It reads the row tag's own lookup (`outreach.h1b.lookup.tag_for`, as an SQL function), so a chip and
  a tag never disagree. With no list built `has` and `none` are a ValueError, never an empty page.
- One per company (#309): each company is shown once per tab, by its newest posting under every other filter, and the
  row says how many more it has there (`more_roles`). The counts and the total count companies. `company_id` lists one
  company's postings (the survivor of any merge), the rows behind a "N more roles".
- Order: list time newest first, then the smaller company (known small sizes by size, then unknown, then guessed big,
  then known big by size), then posting id; the Date unknown group last, newest first sighting first, then the same.
  `after` is a keyset cursor of `(group, time, size_rank, posting_id)`, the group `dated` or `unknown` (the time is
  the list time, or the first sighting in the unknown group), so a write between two pages never repeats a row.

Reads only; the clock comes in as `now`.
"""
from __future__ import annotations

import base64
import functools
import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo

from outreach.h1b import lookup as h1b_lookup
from outreach.pipeline import reached
from outreach.pipeline.config import StaffingConfig, load_pipeline_config
from outreach.plan.outbound import load_outbound
from outreach.ranking.common import canonical_ids
from outreach.ranking.giants import default_giants
from outreach.rules.config import phrases
from outreach.rules.list_level import reads_senior
from outreach.store.timefmt import ISO_FMT, iso_utc
from outreach.store.writes import NAME_ALIAS_SOURCES, name_key

__all__ = ["JobFilters", "JobRow", "JobPage", "query", "passed_posting_ids", "applied_posting_ids", "explain",
           "WINDOWS", "BIG_OVER", "BIG_BY_POSTINGS", "ENTERPRISE_ATS", "STATE_SQL", "LISTED_SQL", "listed_params",
           "LARGE_OVER", "TINY_AT_MOST", "ASIDE", "big_list_ids"]

WINDOWS = (7, 30, 60, 90, 0)  # days back from today, 0 for any
WINDOW_HOURS = (1, 6, 24, 48)  # hours back (#213; 48 is Apply today's, not a chip); a Date unknown row is in none
# The level chips (#213), by the key a row's level tag comes from (`level_key`): several may be on at once.
LEVELS = ("new_grad", "early_career", "swe1", "swe2", "entry", "not_stated")
BIG_OVER = 300  # a company is big above this many people
BIG_BY_POSTINGS = 50  # a company of unknown size is big above this many open postings read as US
ENTERPRISE_ATS = ("workday", "oracle_orc")  # an active board on one of these makes a company of unknown size big
LARGE_OVER = 1000  # a company is large above this many people (or on the big employer list)
TINY_AT_MOST = 10  # a company with this many people or fewer on record is set aside
# Why a row is not in Your level, by the key the query gives (`aside`): every row a filter keeps out says so.
ASIDE = {
    "tiny": f"Set aside: {TINY_AT_MOST} or fewer people on record",
    "above": "Above your level",
    "senior_title": "Level not stated, and the title reads senior or lead",
    "big_not_stated": f"Level not stated at a company over {BIG_OVER} people",
    "us_unconfirmed": "Big company, and the posting is not confirmed as US",
}
_VIEWS = ("your_level", "higher", "other", "set_aside")  # a row's group is its index (`grp`)
_SIZES = ("any", "small", "big", "unknown")
_H1B = ("any", "has", "none")
_TZ = "America/New_York"
_NY = ZoneInfo(_TZ)
# Size ranks: a small company by its size, then unknown, then guessed big, then known big by its size.
_UNKNOWN_RANK = 10_000_000
_BIG_RANK = 20_000_000
_NOT_STATED = "level not stated"
_LEVEL_TAGS = {"new_grad": "new grad", "early_career": "early career", "swe1": "SDE 1", "swe2": "SDE 2",
               "not_stated": _NOT_STATED, "open": _NOT_STATED}
_ENTRY_TAG = "entry level"  # a `fit` posting whose tier names no level (fit by years or entry wording)
_PASS_REASON = "role"
# A decision's level state, with the v1 job list rule for a row the 0007 rebuild has not reached (alerts use it too).
STATE_SQL = ("COALESCE(d.level_state, CASE WHEN d.level_ok = 1 THEN 'fit' "
             "WHEN d.level_tier IN ('not_stated', 'open') THEN 'uncertain' ELSE 'reject' END)")
# A row's level chip key (#213), over the `cand` row `c`: the same split as `_level_tag`, so a chip keeps exactly the
# rows whose tag it names. Uncertain is "level not stated" whatever the tier; a fit with no level tier is "entry level".
LEVEL_KEY_SQL = ("(CASE WHEN c.state = 'uncertain' THEN 'not_stated' "
                 "WHEN c.level_tier IN ('not_stated', 'open') THEN (CASE WHEN c.state = 'fit' THEN 'entry' "
                 "ELSE 'not_stated' END) ELSE c.level_tier END)")
# Listed at all (the first rule above), over `p` (the posting) and `d` (its current decision). `:nogo` and `:passed`
# are JSON lists of ids (`listed_params`). The list's one predicate: Check now's new count reads it too (#194).
LISTED_SQL = ("p.closed_at IS NULL AND d.lane = 'engineering' AND d.us <> 'no' AND d.citizenship = 0 "
              "AND d.eligibility = 'ok' AND d.level_tier <> 'senior' "
              "AND p.company_id NOT IN (SELECT value FROM json_each(:nogo)) "
              "AND p.posting_id NOT IN (SELECT value FROM json_each(:passed)) "
              "AND p.company_id NOT IN (SELECT value FROM json_each(:staffing))")
# A software role (#250): what the two level tabs and Check now's new count read. A row stored before 0014 and not yet
# rebuilt has no role and counts as software, so the list never empties in between.
SOFTWARE_SQL = "COALESCE(d.role, 'software') = 'software'"


@dataclass(frozen=True)
class JobFilters:
    view: Literal["your_level", "higher", "other", "set_aside"] = "your_level"
    window_days: int = 30
    size: Literal["any", "small", "big", "unknown"] = "any"
    not_contacted: bool = False
    q: str = ""
    window_hours: int = 0  # one of WINDOW_HOURS, with window_days 0; 0: the day window decides
    levels: frozenset[str] = frozenset()  # keys of LEVELS; empty: any level
    h1b: Literal["any", "has", "none"] = "any"  # the H-1B chips (#309)
    one_per_company: bool = False  # each company once per tab, by its newest posting (#309)
    company_id: int | None = None  # one company's postings only (its survivor after a merge): a row's "more roles"


@dataclass(frozen=True)
class JobRow:
    posting_id: int
    title: str
    url: str
    location: str
    level_tag: str
    list_at: str | None  # the time the list sorts by (canonical UTC); None: Date unknown
    posted_at: str | None  # the board's own posting time, when it gives one Knock trusts
    first_seen_at: str  # Knock's first sighting
    seen_gap_s: int | None  # seconds since the board's last good read when Knock first saw it
    first_read: bool  # no seen gap: found on the board's first read
    reposted_from: str | None  # a repost: the first sighting of the posting it repeats
    company_id: int  # the survivor of any merge
    company_name: str
    size: int | None
    big: bool  # known size over 300, or guessed big; size stays null then
    says_no_sponsorship: bool
    everify: bool
    yc: bool
    contacted_on: str | None  # the newest day he reached it: a person contacted there, or his own Done mark
    maybe_staffing: bool = False  # work tier 3 (staffing-flagged by the LCA rules), not promoted (#257)
    for_client: bool = False  # the posting opens with client wording, a recruiter's (#257)
    more_roles: int = 0  # One per company: the company's other postings in this tab under the same filters (#309)
    aside: str | None = None  # why the row is not in Your level (`ASIDE`), None in Your level and Other roles
    freehire_seen_at: str | None = None  # from freehire.me: when it last saw the job open; None for every other source


@dataclass(frozen=True)
class JobPage:
    rows: list[JobRow]
    total: int  # postings in the view, under every filter
    next_after: str | None
    counts: dict[str, int]  # `your_level`, `higher`, `other` and `set_aside` under every filter but the view


def passed_posting_ids(conn: sqlite3.Connection) -> frozenset[int]:
    """The postings he turned down: a `posting_passed` event (Pass on the job list), or a `pick_passed` event whose
    reason is `role` and that names its posting (Not now, role not for me)."""
    out = set()
    for entity_id, detail in conn.execute(
            "SELECT entity_id, json_extract(detail, '$.posting_id') FROM event "
            "WHERE entity = 'posting' AND kind = 'posting_passed'"):
        pid = detail if detail is not None else entity_id
        if pid is not None:
            out.add(int(pid))
    for (pid,) in conn.execute(
            "SELECT json_extract(detail, '$.posting_id') FROM event WHERE kind = 'pick_passed' "
            "AND entity = 'company' AND json_extract(detail, '$.reason') = ? "
            "AND json_extract(detail, '$.posting_id') IS NOT NULL", (_PASS_REASON,)):
        out.add(int(pid))
    return frozenset(out)


def applied_posting_ids(conn: sqlite3.Connection) -> frozenset[int]:
    """The postings he applied to (#218): a live `application` touch that names its posting. An undone touch hides
    nothing."""
    return frozenset(r[0] for r in conn.execute(
        "SELECT DISTINCT posting_id FROM outreach_touch WHERE channel = 'application' AND undone_at IS NULL "
        "AND posting_id IS NOT NULL"))


# The facts are read once per company (not per posting): `company_fact` is the one view that picks a company's value.
# `cand` walks the current ruleset's engineering decisions (`decision_engineering`, which holds every decision column
# read here) and probes `posting_open` (company and list time), so the decision filters, a closed posting, a no-go or
# staffing company and the time window all cost index reads; only a posting that passes them is read in full. Walking
# every current decision and reading each one's posting took most of a first load (#156).
_SQL = """
WITH canon(src, dst) AS (SELECT key, value FROM json_each(:canon)),
cand AS MATERIALIZED (
  SELECT p.posting_id, p.title, p.url, p.location, COALESCE(cn.dst, p.company_id) AS cid,
         d.level_tier, {state} AS state, d.sponsorship, d.us, {software} AS software,
         COALESCE(d.for_client, 0) AS for_client,
         p.list_at, p.posted_at, p.first_seen_at, p.seen_gap_s, rp.first_seen_at AS reposted_from,
         CASE WHEN p.list_at IS NULL THEN 1 ELSE 0 END AS unk, COALESCE(p.list_at, p.first_seen_at) AS at
  FROM decision d INDEXED BY decision_engineering
  CROSS JOIN posting p INDEXED BY posting_open ON p.posting_id = d.posting_id
  LEFT JOIN canon cn ON cn.src = p.company_id
  LEFT JOIN posting rp ON rp.posting_id = p.repost_of
  WHERE d.ruleset_version = (SELECT ruleset_version FROM ruleset WHERE is_current = 1)
    AND ((p.list_at IS NULL AND :hour_window = 0) OR p.list_at >= :cutoff)
    AND {listed}
),
-- Companies with an active enterprise board (Workday, Oracle), merged companies counted into their survivor.
ent AS MATERIALIZED (
  SELECT DISTINCT COALESCE(cn.dst, b.company_id) AS cid
  FROM board b LEFT JOIN canon cn ON cn.src = b.company_id
  WHERE b.active = 1 AND b.ats IN (SELECT value FROM json_each(:enterprise))
),
co0 AS MATERIALIZED (
  SELECT x.cid, c.name,
         (SELECT COALESCE(f.num_high, f.num_low) FROM company_fact f
           WHERE f.company_id = x.cid AND f.fact = 'size') AS size,
         EXISTS (SELECT 1 FROM company_fact f WHERE f.company_id = x.cid AND f.fact = 'everify'
                  AND f.value = 'enrolled') AS everify,
         EXISTS (SELECT 1 FROM company_fact f WHERE f.company_id = x.cid AND f.fact = 'stage'
                  AND f.value = 'yc') AS yc,
         EXISTS (SELECT 1 FROM work_tier w WHERE w.company_id = x.cid AND w.tier = 3
                  AND w.promoted = 0) AS maybe_staffing
  FROM (SELECT DISTINCT cid FROM cand) x JOIN company c ON c.company_id = x.cid
  WHERE x.cid NOT IN (SELECT value FROM json_each(:nogo))
),
-- big_guess: no size on file and either an enterprise board or many open US postings (once per company). The count
-- reads the company's own open postings and those of every company merged into it (`posting_company_open`), probes
-- `decision_us_yes` by the decision's key (CROSS JOIN keeps that order; the index answers without reading a decision
-- row) and stops at the first one over the line. Counting every open US posting in the store instead walked the
-- current ruleset's whole slice of `decision`: most of a first load.
co1 AS MATERIALIZED (
  SELECT co0.*,
         CASE WHEN co0.size IS NULL AND (co0.cid IN (SELECT cid FROM ent) OR (
                SELECT COUNT(*) FROM (
                  SELECT 1 FROM (SELECT co0.cid AS src UNION ALL SELECT src FROM canon WHERE dst = co0.cid) fam
                  CROSS JOIN posting p ON p.company_id = fam.src AND p.closed_at IS NULL
                  CROSS JOIN decision d INDEXED BY decision_us_yes ON d.posting_id = p.posting_id
                   AND d.ruleset_version = (SELECT ruleset_version FROM ruleset WHERE is_current = 1)
                  WHERE d.us = 'yes'
                  LIMIT :big_postings + 1)) > :big_postings) THEN 1 ELSE 0 END AS big_guess
  FROM co0
),
-- big: over 300 people, or guessed big. large: over 1,000 people, or on the big employer list.
-- tiny: 10 or fewer people on record.
co AS (
  SELECT co1.*, CASE WHEN co1.size > :big OR co1.big_guess = 1 THEN 1 ELSE 0 END AS big,
         CASE WHEN co1.size > :large OR co1.cid IN (SELECT value FROM json_each(:big_list)) THEN 1 ELSE 0 END AS large,
         CASE WHEN co1.size <= :tiny THEN 1 ELSE 0 END AS tiny
  FROM co1
),
-- fits: the Your level rule above, before a tiny company is set aside.
graded AS (
  SELECT c.*, co.name, co.size, co.everify, co.yc, co.maybe_staffing, co.big, co.large, co.tiny, co.big_guess,
         CASE WHEN ((c.state = 'fit' OR (c.state = 'uncertain' AND NOT co.big)) AND (c.us = 'yes' OR NOT co.big))
                   OR (c.state = 'uncertain' AND co.large AND c.us = 'yes' AND NOT senior_title(c.title))
              THEN 1 ELSE 0 END AS fits
  FROM cand c JOIN co ON co.cid = c.cid
),
rows AS (
  SELECT c.posting_id, c.title, c.url, c.location, c.cid, c.name, c.size, c.everify, c.yc, c.maybe_staffing,
         c.for_client,
         c.list_at, c.posted_at, c.first_seen_at, c.seen_gap_s, c.reposted_from, c.unk, c.at,
         c.level_tier, c.state, c.sponsorship,
         c.big,
         CASE WHEN NOT c.software THEN 2 WHEN c.fits AND c.tiny THEN 3 WHEN c.fits THEN 0 ELSE 1 END AS grp,
         CASE WHEN NOT c.software THEN NULL
              WHEN c.fits THEN (CASE WHEN c.tiny THEN 'tiny' END)
              WHEN c.state = 'reject' THEN 'above'
              WHEN c.state = 'uncertain' AND c.large AND c.us = 'yes' THEN 'senior_title'
              WHEN c.us <> 'yes' THEN 'us_unconfirmed'
              ELSE 'big_not_stated' END AS aside,
         CASE WHEN c.size IS NULL THEN (CASE WHEN c.big_guess = 1 THEN :big_rank ELSE :unknown_rank END)
              WHEN c.size <= :big THEN c.size ELSE :big_rank + c.size END AS rank
  FROM graded c
  WHERE (:q = '' OR lower(c.name) LIKE :like ESCAPE '\\')
    AND (:any_level = 1 OR {level_key} IN (SELECT value FROM json_each(:levels)))
    AND CASE :size WHEN 'small' THEN c.size <= :big WHEN 'big' THEN c.big
                   WHEN 'unknown' THEN (c.size IS NULL AND c.big_guess = 0) ELSE 1 END
    AND (:not_contacted = 0 OR c.cid NOT IN (SELECT value FROM json_each(:contacted)))
    AND CASE :h1b WHEN 'has' THEN h1b_has(c.name) WHEN 'none' THEN NOT h1b_has(c.name) ELSE 1 END
    AND (:company = 0 OR c.cid = :company)
){shown}
"""
# One per company (#309): the posting that leads each company in a tab (the order the page uses), and how many more it
# has there. Off, the extra CTE is a pass-through and the plan is the one the list always had.
_SHOWN_ALL = ",\nshown AS (SELECT rows.*, 0 AS n_roles FROM rows)"
_SHOWN_ONE = (",\nshown AS (SELECT * FROM (SELECT rows.*, "
              "ROW_NUMBER() OVER (PARTITION BY cid, grp ORDER BY unk, at DESC, rank, posting_id) AS rn, "
              "COUNT(*) OVER (PARTITION BY cid, grp) - 1 AS n_roles FROM rows) WHERE rn = 1)")


@functools.cache
def _sql(one: bool) -> tuple[str, str]:
    """The count query and the page query, for One per company on or off."""
    base = (_SQL.replace("{state}", STATE_SQL).replace("{listed}", LISTED_SQL).replace("{level_key}", LEVEL_KEY_SQL)
            .replace("{software}", SOFTWARE_SQL).replace("{shown}", _SHOWN_ONE if one else _SHOWN_ALL))
    count = (base + "SELECT COALESCE(SUM(grp = 0), 0) AS g0, COALESCE(SUM(grp = 1), 0) AS g1, "
             "COALESCE(SUM(grp = 2), 0) AS g2, COALESCE(SUM(grp = 3), 0) AS g3 FROM shown")
    # The page and both counts in one pass: the window functions run over every row of the filters, before the view
    # and the cursor narrow it to the page.
    page = base + """
SELECT * FROM (SELECT shown.*, SUM(grp = 0) OVER () AS g0, SUM(grp = 1) OVER () AS g1, SUM(grp = 2) OVER () AS g2,
                      SUM(grp = 3) OVER () AS g3
               FROM shown)
WHERE grp = :grp AND (:has_after = 0 OR unk > :a_unk OR (unk = :a_unk AND (at < :a_at OR (at = :a_at
      AND (rank > :a_rank OR (rank = :a_rank AND posting_id > :a_id))))))
ORDER BY unk, at DESC, rank, posting_id LIMIT :limit
"""
    return count, page


_GROUPS = ("dated", "unknown")  # the cursor's group segment, by `unk`


def _encode(unk: int, at: str, rank: int, posting_id: int) -> str:
    return base64.urlsafe_b64encode(json.dumps([_GROUPS[unk], at, rank, posting_id]).encode()).decode().rstrip("=")


def _decode(cursor: str) -> tuple[int, str, int, int]:
    try:
        group, at, rank, posting_id = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        if not (group in _GROUPS and isinstance(at, str) and type(rank) is int and type(posting_id) is int):
            raise ValueError
        datetime.strptime(at, ISO_FMT)
        return _GROUPS.index(group), at, rank, posting_id
    except (ValueError, TypeError, json.JSONDecodeError):  # binascii.Error and UnicodeDecodeError are ValueErrors
        raise ValueError(f"{cursor!r} is not a job list cursor") from None


def _ny_midnight(day: date) -> str:
    """00:00 New York on `day`, as canonical UTC: the first moment of a window."""
    return datetime.combine(day, time(0, 0), tzinfo=_NY).astimezone(timezone.utc).strftime(ISO_FMT)


def _today(now: str) -> date:
    stamp = iso_utc(now)
    if stamp is None:
        raise ValueError("the job list needs a time")
    return datetime.strptime(stamp, ISO_FMT).replace(tzinfo=timezone.utc).astimezone(_NY).date()


def _like(q: str) -> str:
    return "%" + re.sub(r"([\\%_])", r"\\\1", q.strip().lower()) + "%"


def _check(f: JobFilters, limit: int) -> None:
    if f.view not in _VIEWS:
        raise ValueError(f"view must be one of {_VIEWS}, got {f.view!r}")
    if f.window_days not in WINDOWS:
        raise ValueError(f"window_days must be one of {WINDOWS}, got {f.window_days!r}")
    if f.window_hours and (f.window_hours not in WINDOW_HOURS or f.window_days):
        raise ValueError(f"window_hours must be one of {WINDOW_HOURS} with window_days 0, got {f.window_hours!r} "
                         f"and {f.window_days!r}")
    unknown = sorted(set(f.levels) - set(LEVELS))
    if unknown:
        raise ValueError(f"levels must be among {LEVELS}, got {unknown}")
    if f.size not in _SIZES:
        raise ValueError(f"size must be one of {_SIZES}, got {f.size!r}")
    if f.h1b not in _H1B:
        raise ValueError(f"h1b must be one of {_H1B}, got {f.h1b!r}")
    if f.h1b != "any" and not h1b_lookup.has_list():
        raise ValueError("The H-1B list is not built, so the H-1B chips cannot filter. Run the H-1B build first.")
    if limit < 1:
        raise ValueError("limit must be at least 1")


# Open engineering postings per company under the current ruleset, and how many open with client wording (#257). Both
# sides are read from their indexes alone (`decision_engineering`, `posting_open`): reading each decision's posting row
# made this about 2 s of every first load of the job list.
_CLIENT_SQL = ("SELECT p.company_id, COUNT(*) AS n, SUM(COALESCE(d.for_client, 0)) AS k "
               "FROM decision d INDEXED BY decision_engineering "
               "CROSS JOIN posting p INDEXED BY posting_open ON p.posting_id = d.posting_id "
               "WHERE d.ruleset_version = (SELECT ruleset_version FROM ruleset WHERE is_current = 1) "
               "AND p.closed_at IS NULL AND d.lane = 'engineering' GROUP BY p.company_id")


def staffing_ids(conn: sqlite3.Connection, canon: dict[int, int] | None = None,
                 cfg: StaffingConfig | None = None) -> frozenset[int]:
    """The companies that are known staffing firms (#257): a name on `cfg.known` (case blind), a name with one of
    `cfg.name_words`, or at least `cfg.client_min` open engineering postings with client wording making up at least
    `cfg.client_share` of them, counted over the company after any merge. Every company merged into one is one too."""
    canon = canonical_ids(conn) if canon is None else canon
    cfg = load_pipeline_config().staffing if cfg is None else cfg
    known = {n.casefold() for n in cfg.known}
    words = phrases(list(cfg.name_words))
    # Names are judged on the surviving company only: an alias's name never hides what it was merged into.
    firms = {cid for cid, name in conn.execute("SELECT company_id, name FROM company")
             if canon.get(cid, cid) == cid and (name.strip().casefold() in known or words.search(name))}
    totals: dict[int, list[int]] = {}
    for cid, n, k in conn.execute(_CLIENT_SQL):
        t = totals.setdefault(canon.get(cid, cid), [0, 0])
        t[0], t[1] = t[0] + n, t[1] + k
    firms |= {cid for cid, (n, k) in totals.items() if k >= cfg.client_min and k >= cfg.client_share * n}
    heads = {canon.get(cid, cid) for cid in firms}
    return frozenset(firms | heads | {src for src, dst in canon.items() if dst in heads})


def listed_params(conn: sqlite3.Connection, canon: dict[int, int] | None = None,
                  staffing: frozenset[int] | None = None) -> dict:
    """The `:nogo`, `:passed` and `:staffing` parameters of `LISTED_SQL`. `canon` defaults to `canonical_ids(conn)`;
    `staffing` to `staffing_ids(conn, canon)` (a caller that already holds it for this store passes it in)."""
    canon = canonical_ids(conn) if canon is None else canon
    held = {r[0] for r in conn.execute(
        "SELECT company_id FROM no_go WHERE company_id IS NOT NULL AND lifted_at IS NULL")}
    # A company merged into a no-go company is a no-go company too, and so is a merged-away one with its own row.
    nogo = sorted(held | {src for src, dst in canon.items() if dst in held})
    # `:passed` is every posting he took off the list: passed or applied to.
    hidden = passed_posting_ids(conn) | applied_posting_ids(conn)
    return {"nogo": json.dumps(nogo), "passed": json.dumps(sorted(hidden)),
            "staffing": json.dumps(sorted(staffing_ids(conn, canon) if staffing is None else staffing))}


def _params(conn: sqlite3.Connection, now: str, today: date, f: JobFilters, canon: dict[int, int],
            contacted: dict[int, date], staffing: frozenset[int] | None = None) -> dict:
    if f.window_hours:
        moment = datetime.strptime(iso_utc(now), ISO_FMT).replace(tzinfo=timezone.utc)
        cutoff = (moment - timedelta(hours=f.window_hours)).strftime(ISO_FMT)
    else:
        cutoff = _ny_midnight(today - timedelta(days=f.window_days)) if f.window_days else ""
    return {
        "canon": json.dumps({str(src): dst for src, dst in canon.items() if src != dst}),
        **listed_params(conn, canon, staffing),
        "big": BIG_OVER, "big_postings": BIG_BY_POSTINGS, "enterprise": json.dumps(ENTERPRISE_ATS),
        "large": LARGE_OVER, "tiny": TINY_AT_MOST, "big_list": json.dumps(sorted(big_list_ids(conn, canon))),
        "unknown_rank": _UNKNOWN_RANK, "big_rank": _BIG_RANK, "cutoff": cutoff,
        "q": f.q.strip(), "like": _like(f.q), "size": f.size, "not_contacted": int(f.not_contacted),
        "contacted": json.dumps(sorted(contacted)),
        "hour_window": int(bool(f.window_hours)), "any_level": int(not f.levels),
        "levels": json.dumps(sorted(f.levels)),
        "h1b": f.h1b, "company": f.company_id or 0,
    }


def _contacted(conn: sqlite3.Connection, canon: dict[int, int]) -> dict[int, date]:
    """Each survivor's newest day he reached it: a person reached (every channel, once; `Outbound.reached`, so a sent
    email counts while its follow-ups wait and a first email still in the Outbox does not) or his own mark
    (`reached.marks`), whichever is later."""
    out: dict[int, date] = {}
    for o in load_outbound(conn, canon, tz=_TZ):
        if o.reached and (o.company_id not in out or o.sent_on > out[o.company_id]):
            out[o.company_id] = o.sent_on
    for company, day in reached.marks(conn, canon).items():
        on = date.fromisoformat(day)
        if company not in out or on > out[company]:
            out[company] = on
    return out


def _h1b_has(name: str | None) -> int:
    """1 when the H-1B list holds approvals for this company name: the test the row's tag makes (#309)."""
    tag = h1b_lookup.tag_for(name)
    return int(tag is not None and tag.total > 0)


def _senior_title(title: str | None) -> int:
    """1 when a title reads above his level (`outreach.rules.list_level.reads_senior`)."""
    return int(reads_senior(title))


def big_list_ids(conn: sqlite3.Connection, canon: dict[int, int] | None = None) -> frozenset[int]:
    """The survivors on the big employer list: a `big_employer` row (`outreach.sources.big_list`) or a name, name alias
    or name key on the giants list (`outreach.ranking.giants`), each counted for the company it was merged into. A store
    from before migration 0028 has no `big_employer` table: only the giants list counts then."""
    canon = canonical_ids(conn) if canon is None else canon
    out: set[int] = set()
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'big_employer'").fetchone():
        out |= {canon.get(cid, cid) for (cid,) in conn.execute("SELECT company_id FROM big_employer")}
    giants = default_giants()
    keys: dict[int, set[str]] = {}
    for cid, name in conn.execute("SELECT company_id, name FROM company"):
        keys.setdefault(canon.get(cid, cid), set()).add(name_key(name))
    marks = ", ".join("?" for _ in NAME_ALIAS_SOURCES)
    for cid, alias in conn.execute(f"SELECT company_id, alias FROM company_alias WHERE source IN ({marks})",
                                   NAME_ALIAS_SOURCES):
        keys.setdefault(canon.get(cid, cid), set()).add(name_key(alias))
    for cid, key in conn.execute("SELECT company_id, name_key FROM company_name_key"):
        keys.setdefault(canon.get(cid, cid), set()).add(key)
    out |= {cid for cid, names in keys.items() if giants.match(names - {""}) is not None}
    return frozenset(out)


def _prepare(conn: sqlite3.Connection, now: str, f: JobFilters, after: str | None, limit: int,
             staffing: frozenset[int] | None = None):
    _check(f, limit)
    conn.create_function("h1b_has", 1, _h1b_has, deterministic=True)
    conn.create_function("senior_title", 1, _senior_title, deterministic=True)
    cursor = _decode(after) if after is not None else None
    today = _today(now)
    canon = canonical_ids(conn)
    contacted = _contacted(conn, canon)
    params = _params(conn, now, today, f, canon, contacted, staffing)
    page = {**params, "grp": _VIEWS.index(f.view), "has_after": int(cursor is not None),
            "a_unk": cursor[0] if cursor else 0, "a_at": cursor[1] if cursor else "",
            "a_rank": cursor[2] if cursor else 0, "a_id": cursor[3] if cursor else 0, "limit": limit + 1}
    return contacted, params, page


def query(conn: sqlite3.Connection, now: str, f: JobFilters, after: str | None, limit: int = 50,
          staffing: frozenset[int] | None = None) -> JobPage:
    """One page of the list. `after` is the cursor of the last row seen (None for the first page); `counts` ignore the
    view, so both tabs can show their number. A bad filter or cursor is a ValueError. `staffing` is
    `staffing_ids(conn)` when the caller already holds it for this store (the API shares it across filters)."""
    contacted, params, page = _prepare(conn, now, f, after, limit, staffing)
    cur = conn.cursor()
    cur.row_factory = sqlite3.Row
    count_sql, page_sql = _sql(f.one_per_company)
    found = cur.execute(page_sql, page).fetchall()
    counted = found[0] if found else cur.execute(count_sql, params).fetchone()  # an empty page carries no count
    counts = {view: counted[f"g{i}"] for i, view in enumerate(_VIEWS)}
    more = len(found) > limit
    freehire = freehire_seen(conn, [r["posting_id"] for r in found[:limit]])
    rows = [_row(r, contacted, freehire) for r in found[:limit]]
    last = found[limit - 1] if more else None
    return JobPage(rows, counts[f.view],
                   _encode(last["unk"], last["at"], last["rank"], last["posting_id"]) if last else None, counts)


def _level_tag(state: str, tier: str) -> str:
    if state == "uncertain":
        return _NOT_STATED
    if state == "fit" and tier in ("not_stated", "open"):
        return _ENTRY_TAG
    return _LEVEL_TAGS[tier]


def freehire_seen(conn: sqlite3.Connection, posting_ids: list[int]) -> dict[int, str]:
    """`posting_id -> when freehire.me last saw it open`, for each posting that is still freehire's
    (`outreach.sources.freehire_jobs`): its own board has not listed it since it was added. When Knock added it, for one
    freehire gave no such time."""
    return dict(conn.execute(
        "SELECT f.posting_id, COALESCE(f.seen_at, f.added_at) FROM freehire_job f JOIN posting p "
        "ON p.posting_id = f.posting_id WHERE p.last_seen_at <= f.added_at "
        "AND f.posting_id IN (SELECT value FROM json_each(?))", (json.dumps(posting_ids),)).fetchall())


def _row(r: sqlite3.Row, contacted: dict[int, date], freehire: dict[int, str]) -> JobRow:
    size = r["size"]
    when = contacted.get(r["cid"])
    return JobRow(
        posting_id=r["posting_id"], title=r["title"], url=r["url"], location=r["location"],
        level_tag=_level_tag(r["state"], r["level_tier"]), list_at=r["list_at"], posted_at=r["posted_at"],
        first_seen_at=r["first_seen_at"], seen_gap_s=r["seen_gap_s"], first_read=r["seen_gap_s"] is None,
        reposted_from=r["reposted_from"], company_id=r["cid"], company_name=r["name"],
        size=size, big=bool(r["big"]), says_no_sponsorship=r["sponsorship"] == "no",
        everify=bool(r["everify"]), yc=bool(r["yc"]), contacted_on=when.isoformat() if when else None,
        maybe_staffing=bool(r["maybe_staffing"]), for_client=bool(r["for_client"]), more_roles=r["n_roles"],
        aside=ASIDE[r["aside"]] if r["aside"] else None, freehire_seen_at=freehire.get(r["posting_id"]))


def explain(conn: sqlite3.Connection, now: str, f: JobFilters, after: str | None, limit: int = 50) -> list[str]:
    """SQLite's query plan lines for the page query and the count query (for the plan test and for timing work)."""
    _, params, page = _prepare(conn, now, f, after, limit)
    count_sql, page_sql = _sql(f.one_per_company)
    return ([r[3] for r in conn.execute("EXPLAIN QUERY PLAN " + page_sql, page)]
            + [r[3] for r in conn.execute("EXPLAIN QUERY PLAN " + count_sql, params)])
