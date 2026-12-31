"""`job_search` (read), and the `interview` block the other tools put on a company: where each interview stands.

Every word comes from `outreach.interviews.standing`, so `job_search`, `company`, `person`, `contact_check`,
`ranked_companies` and `knock_status` can never disagree. It writes nothing: the owner's outcomes are recorded only by the owner's
own file and the owner's clicks on Today.
"""
from __future__ import annotations

import sqlite3

from outreach.interviews.ahead import describe_time
from outreach.interviews.standing import OUTCOMES, Standing, job_search as read_job_search, standings
from outreach.mcp.tools import Ctx, Input, ToolSpec

__all__ = ["TOOLS", "interview_of", "job_search_view"]


def _block(s: Standing) -> dict:
    call = s.next_call
    return {"outcome": s.outcome, "outcome_from": s.outcome_from, "outcome_on": s.outcome_on,
            "outcome_on_from": s.outcome_on_from, "stage": s.stage, "first_call_on": s.first_call_on,
            "next_call": None if call is None else {"on": call.on, "when": call.when, "at_utc": call.at_utc,
                                                    "change_waiting": call.change_waiting},
            "note": s.note}


def interview_of(conn: sqlite3.Connection, now: str) -> dict[int, dict]:
    """The `interview` block of every company the owner interviewed at, by surviving company id."""
    return {cid: _block(s) for cid, s in standings(conn, now).items()}


def job_search_view(conn: sqlite3.Connection, now: str, today: str) -> dict:
    found = read_job_search(conn, now)

    def rows(items: list[Standing]) -> list[dict]:
        return [{"company_id": s.company_id, "company": s.company, **_block(s)} for s in items]

    return {
        "today": today,
        "counts": {"companies": len(found.everyone),
                   **{word: sum(1 for s in found.everyone if s.outcome == word) for word in OUTCOMES}},
        "live": rows(found.live), "upcoming_calls": rows(found.upcoming), "recent_outcomes": rows(found.recent),
        "unconfirmed_calls": [{"company_id": r.company_id, "company": r.company,
                               "when": f"{describe_time(r.call_at)} ET" if r.call_at else None, "at_utc": r.call_at}
                              for r in found.unconfirmed],
    }


class JobSearchInput(Input):
    pass


def job_search(ctx: Ctx, args: JobSearchInput) -> dict:
    return job_search_view(ctx.conn, ctx.now, ctx.today.isoformat())


TOOLS = (
    ToolSpec("job_search",
             "Where the owner's job search stands, in one call: live interviews, upcoming calls (soonest first), outcomes of "
             "the last 30 days (rejected, offer, withdrawn, ghosted, with the date) and calls read from the owner's mail that "
             "the owner has not confirmed. Ask this before saying anything about an interview. Only 'live' is live; "
             "no_result means Knock was never told how it ended. outcome_on_from 'recorded' is the day it was "
             "written down, maybe later than it happened. The note may hold a call's time. Read only.",
             JobSearchInput, job_search),
)
