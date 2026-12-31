"""The calls Knock holds, read back: the ones waiting for his click, the kept ones ahead and each company's next date,
with the New York words for a moment or a day. `calls` and `changes` write them; this module only reads, and it never
imports the sender, so the MCP server may use it (tests/test_mcp_boundary.py).
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from outreach.interviews.records import read_records, survivor_map
from outreach.store.timefmt import ISO_FMT

__all__ = ["CallRow", "call_day", "describe_day", "describe_time", "pending", "kept_ahead", "next_dates"]

NY = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class CallRow:
    call_id: int
    company_id: int  # the survivor
    company: str
    status: str
    call_at: str | None
    minutes: int | None
    channel: str
    stage: str
    signal: str
    found_at: str
    revision: int
    subjects: tuple[str, ...] = field(default=())


def _stamp(at: datetime) -> str:
    return at.astimezone(timezone.utc).strftime(ISO_FMT)


def call_day(at: str) -> str:
    return datetime.strptime(at, ISO_FMT).replace(tzinfo=timezone.utc).astimezone(NY).date().isoformat()


def describe_time(call_at: str | None) -> str:
    """'Mon Dec 28 11:30am' in New York time, or 'no date in the mail'."""
    if call_at is None:
        return "no date in the mail"
    at = datetime.strptime(call_at, ISO_FMT).replace(tzinfo=timezone.utc).astimezone(NY)
    clock = f"{at:%-I}{'' if at.minute == 0 else at.strftime(':%M')}{'am' if at.hour < 12 else 'pm'}"
    return f"{at:%a %b} {at.day} {clock}"


def describe_day(day: str) -> str:
    """'Tue Dec 22' for a New York date."""
    on = datetime.strptime(day, "%Y-%m-%d")
    return f"{on:%a %b} {on.day}"


def _rows(conn: sqlite3.Connection, where: str, args: tuple) -> list[CallRow]:
    survivor = survivor_map(conn)
    names = dict(conn.execute("SELECT company_id, name FROM company"))
    out = []
    for r in conn.execute(f"SELECT * FROM interview_call WHERE {where}", args):
        subjects = tuple(x[0] for x in conn.execute(
            "SELECT subject FROM interview_signal WHERE call_id = ? ORDER BY mail_at", (r["call_id"],)))
        owner = survivor(r["company_id"])
        out.append(CallRow(r["call_id"], owner, names.get(owner, ""), r["status"], r["call_at"], r["minutes"],
                           r["channel"], r["stage"], r["signal"], r["found_at"], r["revision"], subjects))
    return out


def pending(conn: sqlite3.Connection) -> list[CallRow]:
    """Calls waiting for his click, soonest call first (no date last)."""
    rows = _rows(conn, "status = 'new'", ())
    rows.sort(key=lambda r: (r.call_at is None, r.call_at or "", r.call_id))
    return rows


def kept_ahead(conn: sqlite3.Connection, now: str) -> list[CallRow]:
    """Kept calls from the start of today (New York) on, soonest first."""
    today = datetime.strptime(now, ISO_FMT).replace(tzinfo=timezone.utc).astimezone(NY).replace(
        hour=0, minute=0, second=0)
    rows = _rows(conn, "status = 'kept' AND call_at >= ?", (_stamp(today),))
    rows.sort(key=lambda r: (r.call_at, r.call_id))
    return rows


def next_dates(conn: sqlite3.Connection, now: str) -> dict[int, tuple[str, str | None]]:
    """Each surviving company's next call from today on: (New York date, the moment when known). From a kept call, or
    his interview record's first call date when it is today or later."""
    today = call_day(now)
    out: dict[int, tuple[str, str | None]] = {}
    survivor = survivor_map(conn)
    for cid, rec in read_records(conn, survivor).items():
        if rec.first_call_on and rec.first_call_on >= today:
            out[cid] = (rec.first_call_on, None)
    for r in kept_ahead(conn, now):
        day = call_day(r.call_at)
        held = out.get(r.company_id)
        if held is None or day < held[0] or (day == held[0] and held[1] is None):
            out[r.company_id] = (day, r.call_at)
    return out
