"""Interview records (migration 0027): the companies he interviewed at, how each first call came and where it stands.

Two things say a company had an interview: his close with reason interview, and a row in `interview_record` (written
from his private outcomes file by `python -m outreach.interviews record`, never by a click or a job). A company counts
once whichever says it, and every read follows `merged_into` to the surviving company, so a merged duplicate never
counts twice. Reads only; this package never imports the API.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass

__all__ = ["CHANNELS", "STAGES", "NOT_RECORDED", "Record", "DoneCompanyRow", "ChannelCalls", "survivor_map",
           "read_records", "done_companies", "interview_companies", "calls_by_channel"]

# Stored code: what a person reads. The order is the order Today and Done show them in.
CHANNELS = {"inbound": "Inbound", "note_or_referral": "Note or referral", "application": "Application",
            "cold_email": "Cold email"}
STAGES = {"first_call": "First call", "past_first_call": "Past the first call", "offer": "Offer",
          "rejected": "Rejected", "closed_by_him": "Closed by you", "ghosted": "Ghosted"}
# A company closed as interview with no record says nothing about its channel.
NOT_RECORDED = ("not_recorded", "Channel not recorded")
DONE_REASONS = ("interview", "referral")


@dataclass(frozen=True)
class Record:
    company_id: int  # the row's own company, which may have been merged away since
    channel: str
    stage: str
    outcome: str
    source: str
    first_call_on: str | None
    recorded_at: str
    revision: int


@dataclass(frozen=True)
class DoneCompanyRow:
    """One surviving company on the Done page: closed with an interview or a referral, or holding a record."""
    company_id: int
    name: str
    close_reason: str | None  # interview or referral when closed as done, else None
    status_at: str
    status_note: str
    record: Record | None

    @property
    def interviewed(self) -> bool:
        return self.close_reason == "interview" or self.record is not None


@dataclass(frozen=True)
class ChannelCalls:
    channel: str
    label: str
    week: int
    all_time: int


def survivor_map(conn: sqlite3.Connection) -> Callable[[int], int]:
    """A function from any company id to the company it was merged into at the end of the chain."""
    parent = dict(conn.execute("SELECT company_id, merged_into FROM company WHERE merged_into IS NOT NULL"))

    def survivor(company_id: int) -> int:
        seen = {company_id}
        while company_id in parent:
            company_id = parent[company_id]
            if company_id in seen:
                raise ValueError(f"company {company_id} is merged into itself through a loop")
            seen.add(company_id)
        return company_id

    return survivor


def read_records(conn: sqlite3.Connection, survivor: Callable[[int], int] | None = None) -> dict[int, Record]:
    """Every record by its surviving company. Two records that end on one company (a merge after both were written)
    keep the newest, then the one on the survivor itself."""
    survivor = survivor or survivor_map(conn)
    out: dict[int, Record] = {}
    rows = conn.execute("SELECT company_id, channel, stage, outcome, source, first_call_on, recorded_at, revision "
                        "FROM interview_record ORDER BY recorded_at, company_id").fetchall()
    for r in rows:
        rec = Record(*r)
        owner = survivor(rec.company_id)
        held = out.get(owner)
        if held is None or (rec.recorded_at, rec.company_id == owner) >= (held.recorded_at, held.company_id == owner):
            out[owner] = rec
    return out


def done_companies(conn: sqlite3.Connection) -> list[DoneCompanyRow]:
    """The Done page's companies: every surviving company closed with an interview or a referral, newest close
    first, then every other surviving company with a record, newest first call first (no date last), by name."""
    survivor = survivor_map(conn)
    records = read_records(conn, survivor)
    marks = ",".join("?" * len(DONE_REASONS))
    closed = conn.execute(
        f"SELECT company_id, name, close_reason, status_at, status_note FROM company WHERE status = 'closed' "
        f"AND close_reason IN ({marks}) AND merged_into IS NULL ORDER BY status_at DESC, company_id DESC",
        DONE_REASONS).fetchall()
    rows = [DoneCompanyRow(r[0], r[1], r[2], r[3], r[4], records.get(r[0])) for r in closed]
    listed = {r.company_id for r in rows}
    extra = [cid for cid in records if cid not in listed]
    if extra:
        found = {r[0]: r for r in conn.execute(
            f"SELECT company_id, name, status_at, status_note FROM company WHERE company_id IN "
            f"({','.join('?' * len(extra))})", extra)}
        more = [DoneCompanyRow(cid, found[cid][1], None, found[cid][2], "", records[cid]) for cid in extra]
        more.sort(key=lambda r: r.name.lower())
        more.sort(key=lambda r: r.record.first_call_on or "", reverse=True)
        rows += more
    return rows


def interview_companies(conn: sqlite3.Connection) -> list[DoneCompanyRow]:
    """The companies he interviewed at: closed as interview, or with a record. Each surviving company once."""
    return [r for r in done_companies(conn) if r.interviewed]


def calls_by_channel(companies: list[DoneCompanyRow], week_start: str, week_end: str) -> list[ChannelCalls]:
    """First calls by channel, one per company: this week (a first call dated from `week_start` to `week_end`, New
    York dates, both included) and all time. Every channel is listed; companies with no record are counted under
    "Channel not recorded", listed only when there is one."""
    week = dict.fromkeys(CHANNELS, 0)
    total = dict.fromkeys(CHANNELS, 0)
    unknown = 0
    for c in companies:
        if c.record is None:
            unknown += 1
            continue
        total[c.record.channel] += 1
        on = c.record.first_call_on
        if on is not None and week_start <= on <= week_end:
            week[c.record.channel] += 1
    out = [ChannelCalls(code, label, week[code], total[code]) for code, label in CHANNELS.items()]
    if unknown:
        out.append(ChannelCalls(NOT_RECORDED[0], NOT_RECORDED[1], 0, unknown))
    return out
