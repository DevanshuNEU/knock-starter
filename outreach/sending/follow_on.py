"""When a sender run goes again by itself (#9 school account 175 ruling, 2026-12-28).

launchd starts the sender 120 seconds after the last run ended, and a run that sends takes 30 to 60 seconds. So two
sends from one account were about 3 minutes apart at best, and each random gap then waited for the next start: about a
minute lost on every email. From `faster_from` a run that ended well waits for the moment the next email may go and
runs again: a full tick each time, with its own sign-in checks, mail reads, limits and gaps. Nothing is skipped to go
faster. The mail is read in the `LEAD_S` seconds before the moment, and the tick then holds until it (`TickDeps.hold`).

A run never waits longer than launchd would (`MAX_WAIT_S`), so replies are read and a Send now click is seen as often as
before. It ends when nothing more is due within `faster_run_minutes` of its start, and launchd starts the next one, so
a deploy is picked up within that time.

A Mac on battery falls asleep after an idle minute, sooner than launchd starts the next run. So a waiting run holds that
off, and one that ends holds it off until the next one starts while an email is due within `AWAKE_AHEAD` (`due_soon`).
This part holds before `faster_from` too.
"""
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from outreach.sending import accounts, queue
from outreach.sending import calendar as cal
from outreach.sending.config import SendConfig

__all__ = ["AWAKE_AHEAD", "LEAD_S", "MAX_WAIT_S", "NextRun", "due_soon", "next_moment", "next_run"]

MAX_WAIT_S = 120  # launchd's own StartInterval
# The reads before a send take 12 seconds as a rule and 25 at their slowest tenth (Dec 2 to 16, 2026).
LEAD_S = 20
AWAKE_AHEAD = timedelta(hours=1)  # so never all night for the emails of the morning


@dataclass(frozen=True)
class NextRun:
    wait_s: float  # before the next tick starts
    moment: datetime | None  # what that tick holds for after its reads; None: a tick to read mail, holding nothing


def next_moment(conn: sqlite3.Connection, now: datetime, cfg: SendConfig) -> datetime | None:
    """Read only: the first moment an account may send an approved email (`now` when one is ready), or None. An
    email's own wait (its company's gap, the window) is named before its account's gap, so the later of the two counts."""
    rows = accounts.in_play(conn, cfg)
    free = {}
    for row in accounts.sending(rows):
        at = row.next_send_at
        free[row.cfg.address] = datetime.fromisoformat(at).astimezone(timezone.utc) if at else now
    moments = []
    for v in queue.verdicts(conn, now, cfg, rows, day=None, gate=None, plan=False):
        if v.account not in free:
            continue
        if v.reason == "ready":
            return now
        if v.reason in queue.TIME_REASONS and v.earliest_at is not None:
            moments.append(max(v.earliest_at, free[v.account]))
    return min(moments, default=None)


def next_run(conn: sqlite3.Connection, cfg: SendConfig, *, now: datetime, began: datetime,
             sent: bool) -> NextRun | None:
    """When the run that began at `began` ticks again, or None to end it: before `faster_from`, with nothing due before
    its time is up, or with an email that is ready though the last tick sent nothing (going again at once would only
    spin). `sent` is whether that tick sent one."""
    if cal.ny_date(now, cfg) < cfg.faster_from:
        return None
    moment = next_moment(conn, now, cfg)
    if moment is None or moment > began + timedelta(minutes=cfg.faster_run_minutes):
        return None
    if moment <= now:
        return NextRun(0, None) if sent else None
    wait = max((moment - now).total_seconds() - LEAD_S, 0)
    return NextRun(MAX_WAIT_S, None) if wait > MAX_WAIT_S else NextRun(wait, moment)


def due_soon(conn: sqlite3.Connection, now: datetime, cfg: SendConfig) -> bool:
    """Whether the Mac should stay awake for the next run: an email may go within `AWAKE_AHEAD`. It does not wait for
    `faster_from` (#9 audit fixes ruling, 2026-12-29). Read only."""
    moment = next_moment(conn, now, cfg)
    return moment is not None and moment <= now + AWAKE_AHEAD
