"""When each approved email is expected to go out (#145).

A walk down the approved queue on a virtual clock. At each moment it asks the sender's own rule
(`queue.decide_all`, the code the tick uses) which message goes first, places it there, counts that send against its
company and the day, and moves on: to the next moment a wait ends when nothing can go. So the business days, the
recipient's hours, the per-company limit and gap and the daily limit are the sender's, not a second copy of them.

Each sending account (`Prepared.senders`) places its own messages with its own daily limit and spacing; the company
counts and gaps are shared, as in the sender. Two things are estimates. Spacing between sends is random (`human.spread_gap`), so the walk uses its expected
gap (`human.expected_gap_minutes`: the formula, with its full-day floor, at factor 1.0); the first send of a day
and each company's gap use their fixed offsets. Later days
use today's limit as it stands (the ramp may allow more, so mail can only come earlier than shown). First emails go
first as in the sender: each day the walk reaches gets its day plan (`dayplan.plan_day`) from the walk's own state. Read only: the
store is read once, by `queue.prepare`. Projected times can run up to about 15 minutes early over a day (before
`faster_from` each gap lands on the next tick), and a claim in doubt (`sending`, `send_unknown`) counts as a send.

A queue can hold thousands of approved emails (approve all, 2026-12-28), months of sending. Only the days he can use
get times: the walk stops at the end of the day on which it has placed `ENOUGH`, and every email after that is `later`.
"""
import dataclasses
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from outreach.sending import calendar as cal
from outreach.sending import dayplan, queue
from outreach.sending.config import SendConfig

__all__ = ["ENOUGH", "MAX_DAYS", "NONE", "Projection", "project"]

MAX_DAYS = 30  # calendar days the walk looks ahead; an email that cannot go within them has no projection
ENOUGH = 300  # emails given a time before the walk stops, at the end of that day: the rest are only "later"


@dataclass(frozen=True)
class Projection:
    """`times`: message id to the moment it is expected to send. A message the sender will never send as it stands (a
    stop, a paused or held company, no address, no thread, an earlier follow-up still waiting, a bad time zone) or one
    that cannot go within `MAX_DAYS` days is not in it. `later`: the messages that go after `through`, the last day
    with times, when the queue is too long to give every one a time (none, and None, when it is not)."""
    times: Mapping[int, datetime]
    later: frozenset[int] = frozenset()
    through: date | None = None


NONE = Projection(times={})


def project(p: queue.Prepared, now: datetime, cfg: SendConfig) -> Projection:
    """When each approved message is expected to go out, from `now`."""
    now = now.astimezone(timezone.utc)
    # A pause (his, or an account's hard block) is not a reason to show nothing: the walk runs as if he resumed now.
    p = dataclasses.replace(p, paused=False,
                            days={a: dataclasses.replace(d, paused=False) for a, d in p.days.items()})
    pending = list(p.queue)
    today = cal.ny_date(now, cfg)
    times = dayplan.walk(p, now, now + timedelta(days=MAX_DAYS), cfg, pending=pending,
                         sends={company: list(sent) for company, sent in p.sends.items()},
                         sent_by_day={a: {today: d.sent_today} for a, d in p.days.items()},
                         next_send={a: d.next_send for a, d in p.days.items()},
                         plan_for=dayplan.plan_with(p, cfg), enough=ENOUGH)
    if len(times) < ENOUGH or not pending:
        return Projection(times)
    return Projection(times, frozenset(q.message_id for q in pending),
                      max(cal.ny_date(at, cfg) for at in times.values()))
