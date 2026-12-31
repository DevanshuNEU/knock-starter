"""Progress, read from `outreach_touch` (an undone touch is no touch, so every read filters `undone_at IS NULL`).

The counting rules are Task 9's (`outreach.outcomes`): `funnel`, `base_rates`, `is_quiet` and the New York windows.
This module loads rows and adds the words and the dates the page shows.

A funnel row is a count with its denominator (`from`), never a rate: accepts and replies of every channel are counted
against the period's `linkedin_request` requests, so a rate made from one row would mix channels. `base` is the
honest all-time rate and the page makes it from counts.
"""
import sqlite3

from outreach.api.config import ApiConfig
from outreach.api.models.progress import (
    BaseRates, EffortLine, FunnelFrom, FunnelStage, ProgressPeriod, ProgressView, TodayProgress,
)
from outreach.outcomes import report
from outreach.outcomes.windows import month_bounds, ny_day, week_bounds

STAGE_LABELS = {"requests": "Requests", "accepts": "Accepts", "replies": "Replies", "referrals": "Referrals",
                "interviews": "Interviews"}


def live_touches(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Every touch that counts, oldest first."""
    return conn.execute("SELECT * FROM outreach_touch WHERE undone_at IS NULL ORDER BY sent_at, touch_id").fetchall()


def _since(rows: list[sqlite3.Row], now: str) -> str:
    """The New York date of the first touch, else today."""
    return ny_day(min(r["sent_at"] for r in rows)) if rows else ny_day(now)


def _on(stamp: str | None, day: str) -> bool:
    return stamp is not None and ny_day(stamp) == day


# ---------------------------------------------------------------------------------------------- the plan's counts

def plan_counts(conn: sqlite3.Connection, today: str) -> tuple[int, int]:
    """Count stored rows for the New York day, including skips and excluding removed rows."""
    from outreach.api.queries import plan
    from outreach.plan.config import default_plan_config

    rows = plan.plan_rows(conn, today, default_plan_config()) or []
    return len(rows), sum(1 for r in rows if r.state == "done")


# ---------------------------------------------------------------------------------------------- progress

def _period(label: str, bounds: tuple[str, str], rows: list[sqlite3.Row], cfg: ApiConfig) -> ProgressPeriod:
    counts = report.funnel(rows, bounds)
    by_stage = {c.stage: c.count for c in counts}
    stages = [FunnelStage(stage=c.stage, label=STAGE_LABELS[c.stage], count=c.count,
                          from_=None if c.of_stage is None else FunnelFrom(stage=c.of_stage, count=c.of or 0))
              for c in counts]

    def sent(channel: str) -> int:
        return sum(1 for r in rows if r["channel"] == channel and report.in_period(r["sent_at"], bounds))

    effort = [EffortLine(label="Requests sent", count=by_stage["requests"]),
              EffortLine(label="Applications sent", count=sent("application")),
              EffortLine(label="Emails sent", count=sent("email"))]
    return ProgressPeriod(label=label, from_=bounds[0], to=bounds[1], stages=stages, effort=effort,
                          enough=by_stage["requests"] >= cfg.min_requests, quiet=report.is_quiet(rows, bounds))


def progress_view(conn: sqlite3.Connection, now: str, cfg: ApiConfig) -> ProgressView:
    rows = live_touches(conn)
    today = ny_day(now)
    planned, done = plan_counts(conn, today)
    base = report.base_rates(rows, cfg)
    return ProgressView(
        as_of=now,
        today=TodayProgress(
            planned=planned, done=done,
            requests=sum(1 for r in rows if r["channel"] == "linkedin_request" and _on(r["sent_at"], today)),
            applications=sum(1 for r in rows if r["channel"] == "application" and _on(r["sent_at"], today)),
            accepted=sum(1 for r in rows if _on(r["accepted_at"], today)),
            replied=sum(1 for r in rows if _on(r["replied_at"], today))),
        week=_period("This week", week_bounds(now), rows, cfg),
        month=_period("This month", month_bounds(now), rows, cfg),
        base=BaseRates(since=_since(rows, now), requests=base.requests, accepts=base.accepts, replies=base.replies,
                       median_days_to_reply=base.median_days_to_reply, enough=base.enough,
                       min_requests=cfg.min_requests),
    )
