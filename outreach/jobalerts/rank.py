"""The Workday boards worth a job alert: the ones Knock cannot read, ranked by the fitting jobs they listed.

A board qualifies when it is a Workday board of a live company (active, the company not closed, removed or merged)
whose latest read failed for any reason but a gone address (`source_health.cause` says `dead`: an alert cannot help
a board that no longer exists). Its worth is the fitting postings it listed (`source_health`'s predicate, the job
list's own) in the `window_days` before its last good read, turned into a month's worth over the days that window
really covers: a board first read 20 days before its last good read covers those 20 days plus the 30 a first read
looks back (Workday dates a job up to "30+ days ago"), never more than the window. Ties go to the board read well
most recently. Boards that listed no fitting job are left out.

Reads only.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from outreach.pipeline.source_health import _FITS, _LIVE, cause
from outreach.store.timefmt import ISO_FMT

__all__ = ["AlertBoard", "ranked_boards", "careers_url", "FIRST_READ_BACK_DAYS"]

FIRST_READ_BACK_DAYS = 30  # how far back a board's first read dates its jobs


@dataclass(frozen=True)
class AlertBoard:
    board_id: int
    company_id: int
    company: str
    token: str
    careers_url: str
    fitting: int  # fitting postings in the window
    per_month: float  # those, as a month's worth
    last_good_read_at: str


def careers_url(token: str) -> str:
    """The board's careers site, for him to open in his own browser: `https://<tenant>.<wdN>.myworkdayjobs.com/<site>`."""
    host, _, site = token.partition("/")
    return f"https://{host}.myworkdayjobs.com/{site}"


def _parse(ts: str) -> datetime:
    return datetime.strptime(ts, ISO_FMT).replace(tzinfo=timezone.utc)


def ranked_boards(conn: sqlite3.Connection, *, top: int, window_days: int) -> list[AlertBoard]:
    """The `top` boards by fitting jobs a month, then by the latest good read."""
    rows = conn.execute(
        f"SELECT b.board_id, b.company_id, c.name, b.token, b.last_error, b.last_good_read_at, b.created_at "
        f"FROM board b JOIN company c ON c.company_id = b.company_id "
        f"WHERE {_LIVE} AND b.ats = 'workday' AND b.last_read = 'error' AND b.last_good_read_at IS NOT NULL "
        f"ORDER BY b.board_id").fetchall()
    boards = {r[0]: r for r in rows if cause(r[4]) != "dead"}
    if not boards:
        return []
    spans, covered = [], {}
    for board_id, _, _, _, _, good, created in boards.values():
        since = _parse(good)
        start = since - timedelta(days=window_days)
        first = _parse(created) - timedelta(days=FIRST_READ_BACK_DAYS)
        covered[board_id] = max(1.0, (since - max(start, first)).total_seconds() / 86400)
        spans.append([board_id, max(start, first).strftime(ISO_FMT), good])
    counts = dict(conn.execute(
        f"WITH o AS (SELECT value ->> 0 AS board_id, value ->> 1 AS start, value ->> 2 AS since "
        f"FROM json_each(?)) "
        f"SELECT o.board_id, COUNT(d.posting_id) FROM o "
        f"CROSS JOIN posting p ON p.board_id = o.board_id "
        f"AND COALESCE(p.list_at, p.first_seen_at) >= o.start AND COALESCE(p.list_at, p.first_seen_at) < o.since "
        f"CROSS JOIN decision d ON d.posting_id = p.posting_id "
        f"AND d.ruleset_version = (SELECT ruleset_version FROM ruleset WHERE is_current = 1) AND {_FITS} "
        f"GROUP BY o.board_id", (json.dumps(spans),)).fetchall())
    out = []
    for board_id, n in counts.items():
        if n <= 0:
            continue
        _, company_id, name, token, _, good, _ = boards[board_id]
        days = covered[board_id]
        out.append(AlertBoard(board_id=board_id, company_id=company_id, company=name, token=token,
                              careers_url=careers_url(token), fitting=n,
                              per_month=n * 30 / max(days, 30.0), last_good_read_at=good))
    out.sort(key=lambda b: (-b.per_month, -_parse(b.last_good_read_at).timestamp(), b.board_id))
    return out[:top]
