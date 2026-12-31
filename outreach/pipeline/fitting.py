"""The companies with an open job that fits him: the sender mails the Apollo list there first (#9 sending order ruling,
2026-12-28).

A job counts when it is in the job list's Your level tab, any date (`outreach.pipeline.joblist`, so every rule of that
tab holds), and is not one that is probably gone (`outreach.drafts.fresh.maybe_closed`: no board, and unseen for 30
days). A job he applied to leaves that tab but still counts while it is open: he judged that it fits.

Reading the tab takes about a second, too long for every sender tick, and jobs only open and close when the crawler
runs. So the crawler writes the answer to `fitting_company` at the end of each tick and the sender reads that table.
"""
from __future__ import annotations

import json
import sqlite3
from collections import Counter

from outreach.drafts.fresh import maybe_closed
from outreach.pipeline.joblist import JobFilters, _today, applied_posting_ids, query
from outreach.ranking.common import canonical_ids
from outreach.store.atomic import atomic

__all__ = ["fitting_companies", "refresh"]

_ALL = 1_000_000  # one page holds the whole tab
# Two companies in Knock that hire as one: the second one's jobs count for the first too (#9 AWS ruling, 2026-12-28).
# Only here, so only in the sending order. They are not merged: a merge would give them one daily limit and one reply
# hold. By name, as in `company.name`. Another pair needs the owner's yes.
_JOBS_AT = {"Amazon Web Services (AWS)": "Amazon"}


def fitting_companies(conn: sqlite3.Connection, now: str) -> dict[int, int]:
    """Each surviving company with an open job that fits him, and how many it has. Reads only."""
    today = _today(now)
    canon = canonical_ids(conn)
    ids = {row.posting_id for row in query(conn, now, JobFilters(window_days=0), None, _ALL).rows}
    ids |= applied_posting_ids(conn)
    out: Counter[int] = Counter()
    for company, board, seen in conn.execute(
            "SELECT company_id, board_id, last_seen_at FROM posting WHERE closed_at IS NULL "
            "AND posting_id IN (SELECT value FROM json_each(?))", (json.dumps(sorted(ids)),)):
        if not maybe_closed(board, seen, today):
            out[canon.get(company, company)] += 1
    own = dict(out)
    named = dict(conn.execute("SELECT name, company_id FROM company WHERE merged_into IS NULL AND name IN "
                              "(SELECT value FROM json_each(?))", (json.dumps([*_JOBS_AT, *_JOBS_AT.values()]),)))
    for name, parent in _JOBS_AT.items():
        if name in named and own.get(named.get(parent), 0):
            out[named[name]] += own[named[parent]]
    return dict(out)


def refresh(conn: sqlite3.Connection, now: str) -> int:
    """Make `fitting_company` say what is true now, writing only what changed. Returns how many companies it holds."""
    want = fitting_companies(conn, now)
    have = dict(conn.execute("SELECT company_id, jobs FROM fitting_company").fetchall())
    if want != have:
        with atomic(conn, "fitting_company"):
            conn.executemany("DELETE FROM fitting_company WHERE company_id = ?", [(c,) for c in have if c not in want])
            conn.executemany("INSERT INTO fitting_company(company_id, jobs) VALUES (?, ?) "
                             "ON CONFLICT(company_id) DO UPDATE SET jobs = excluded.jobs",
                             [(c, n) for c, n in want.items() if have.get(c) != n])
    return len(want)
