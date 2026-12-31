"""Where each interview stands, for the agent tools (Dec 23: an agent called a company that had said no his "best live"
interview, because the tools listed it as interviewing with no result).

One `Standing` per company he interviewed at (`records.interview_companies`). Its outcome is one word:

- `rejected`, `offer`, `withdrawn` (he closed it) and `ghosted`: his record's stage says so. A record left at a call
  stage whose note says no ("then declined to put him forward") is rejected too: a no is never live.
- `live`: still at a call stage, with a call ahead, or a last call in the last `LIVE_DAYS` days and a note that does
  not say it stopped.
- `no_result`: still at a call stage with neither. Nobody told Knock how it ended, so it is not called live.

`outcome_from` says whether the stage or the note gave the word. The record holds no outcome date, so `outcome_on` is
the date the note or its source puts beside the outcome (`outcome_on_from` note), else the day the record was written
(`recorded`), which may be later than the day it happened. Reads only, and never imports the sender.
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

from outreach.interviews.ahead import CallRow, call_day, describe_day, describe_time, next_dates, pending
from outreach.interviews.records import CHANNELS, STAGES, interview_companies, survivor_map

__all__ = ["LIVE_DAYS", "RECENT_DAYS", "OUTCOMES", "NextCall", "Standing", "JobSearch", "standings", "job_search"]

LIVE_DAYS = 30
RECENT_DAYS = 30
OUTCOMES = ("live", "offer", "rejected", "withdrawn", "ghosted", "no_result")
_ENDED = {"offer": "offer", "rejected": "rejected", "closed_by_him": "withdrawn", "ghosted": "ghosted"}

_NO = (r"(?:(?<!not )rejected|declined to (?:put|move|proceed|continue)|said no|turned him down|"
       r"(?:a|final|their) no(?![- ]show))")
_SAYS_NO = re.compile(rf"\b{_NO}\b", re.I)
_STOPPED = re.compile(r"\b(?:stalled|no next step|outcome unknown)\b", re.I)
_OUTCOME_WORDS = {"rejected": _NO, "offer": r"offer", "withdrawn": r"(?:withdrew|withdrawn|closed it|declined)"}
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_DAY = r"(?:\s+(?:on|about|around))?\s+(?P<mon>" + "|".join(_MONTHS) + r")[a-z]*\.?\s+(?P<day>\d{1,2})\b"


@dataclass(frozen=True)
class NextCall:
    on: str  # New York date
    when: str  # "Mon Dec 28 11:30am ET", or the day alone when only the note may hold the time
    at_utc: str | None
    change_waiting: str | None  # cancel or move: his mail says so and it waits for his click on Today


@dataclass(frozen=True)
class Standing:
    company_id: int
    company: str
    outcome: str
    outcome_from: str | None  # stage or note; None while nothing is decided
    outcome_on: str | None
    outcome_on_from: str | None  # note or recorded
    stage: str | None
    channel: str | None
    first_call_on: str | None
    next_call: NextCall | None
    note: str


@dataclass(frozen=True)
class JobSearch:
    everyone: list[Standing]
    live: list[Standing]  # the soonest call first, then the newest first call
    upcoming: list[Standing]  # every company with a call ahead, soonest first, whatever its outcome
    recent: list[Standing]  # decided in the last RECENT_DAYS days, newest first; an offer stays whatever its age
    unconfirmed: list[CallRow]  # read from his mail, waiting for his Keep on Today


def _dated(outcome: str, texts: tuple[str, ...], recorded_on: str) -> tuple[str, str]:
    """The date written right after the outcome's word, in the year that puts it on or before the record's day."""
    words = _OUTCOME_WORDS.get(outcome)
    limit = date.fromisoformat(recorded_on)
    for text in texts if words else ():
        for m in reversed(list(re.finditer(rf"\b{words}{_DAY}", text, re.I))):  # the last: an earlier loop ended first
            for year in (limit.year, limit.year - 1):
                try:
                    day = date(year, _MONTHS.index(m["mon"].lower()) + 1, int(m["day"]))
                except ValueError:
                    continue
                if day <= limit:
                    return day.isoformat(), "note"
    return recorded_on, "recorded"


def _next_calls(conn: sqlite3.Connection, now: str) -> dict[int, NextCall]:
    """Each surviving company's next call from today on: a kept call, his record's first call date or the date he
    saved on Jobs, the soonest of them."""
    today, survivor = call_day(now), survivor_map(conn)
    dates = next_dates(conn, now)
    for cid, on in conn.execute("SELECT company_id, next_on FROM interview_answer WHERE answer = 'yes' "
                                "AND next_on >= ?", (today,)):
        owner = survivor(cid)
        if owner not in dates or on < dates[owner][0]:
            dates[owner] = (on, None)
    waiting = {(survivor(cid), on): kind for cid, on, kind in conn.execute(
        "SELECT company_id, old_on, kind FROM call_change WHERE status = 'new'")}
    return {cid: NextCall(on, f"{describe_time(at)} ET" if at else describe_day(on), at, waiting.get((cid, on)))
            for cid, (on, at) in dates.items()}


def standings(conn: sqlite3.Connection, now: str) -> dict[int, Standing]:
    """Every company he interviewed at, by surviving company id."""
    since = (date.fromisoformat(call_day(now)) - timedelta(days=LIVE_DAYS)).isoformat()
    calls, kept, survivor = _next_calls(conn, now), {}, survivor_map(conn)
    for cid, at in conn.execute("SELECT company_id, max(call_at) FROM interview_call WHERE status = 'kept' "
                                "AND call_at IS NOT NULL GROUP BY company_id"):
        kept[survivor(cid)] = max(kept.get(survivor(cid), ""), call_day(at))
    out = {}
    for row in interview_companies(conn):
        rec, call = row.record, calls.get(row.company_id)
        stage = rec.stage if rec else None
        note = rec.outcome if rec else row.status_note
        outcome, origin = _ENDED.get(stage), "stage"
        if outcome is None and _SAYS_NO.search(note):
            outcome, origin = "rejected", "note"
        on = on_from = None
        if outcome is not None:
            on, on_from = _dated(outcome, (note, rec.source if rec else ""),
                                 call_day(rec.recorded_at if rec else row.status_at))
        else:
            origin = None
            first = rec.first_call_on if rec else call_day(row.status_at)  # no record: his close is the only date
            last = max(first or "", kept.get(row.company_id, ""))
            fresh = last >= since and not _STOPPED.search(note)
            outcome = "live" if call is not None or fresh else "no_result"
        out[row.company_id] = Standing(
            row.company_id, row.name, outcome, origin, on, on_from, STAGES[stage] if stage else None,
            CHANNELS[rec.channel] if rec else None, rec.first_call_on if rec else None, call, note)
    return out


def job_search(conn: sqlite3.Connection, now: str) -> JobSearch:
    everyone = sorted(standings(conn, now).values(), key=lambda s: s.company.lower())
    since = (date.fromisoformat(call_day(now)) - timedelta(days=RECENT_DAYS)).isoformat()

    def soonest(s: Standing) -> str:
        return (s.next_call.at_utc or s.next_call.on) if s.next_call else "9999"

    live = sorted((s for s in everyone if s.outcome == "live"), key=lambda s: s.first_call_on or "", reverse=True)
    recent = [s for s in everyone if s.outcome_on and (s.outcome_on >= since or s.outcome == "offer")]
    return JobSearch(everyone, sorted(live, key=soonest), sorted((s for s in everyone if s.next_call), key=soonest),
                     sorted(recent, key=lambda s: s.outcome_on, reverse=True), pending(conn))
