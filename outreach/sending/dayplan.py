"""First emails before follow-ups: the day plan (#9 first emails first ruling, 2026-11-27, #324).

An account's day has room for its limit, and first emails get that room first. Picking a ready first email over a
ready follow-up (`queue.pick`) is not enough on its own: most of the day nothing but a follow-up is ready (first emails
wait out their company's gap and its two a day), so a follow-up sent at 09:30 could take the slot a first email needs
at 14:30. So before a follow-up may go, the sender plans the rest of the day for the emails that outrank it
(`plan_day`): every first email, every follow-up he clicked Send now or Send next on, and the day's floor. The plan
says, for each account, which of them are expected to still go today, and, for each company, when.

The floor: so follow-ups never wait forever behind a long line of first emails, each account's first
`followup_floor_per_day` follow-ups of the day (less those it already sent today) rank with the first emails. They are
the oldest in queue order that can still go today (`DayPlan.floor`).

Every other ready follow-up of normal priority still waits, as `firsts_first`, when:
- sent now, it would hold its company for the company's gap past the planned moment of an outranking email there:
  it waits for that email, so it never pushes a first email back; or
- the account's room left today (its limit less what it sent) is not more than the outranking emails it still plans
  to send today: it waits for the next sending day.

The plan is made again at every decision (each tick, each read of the queue), from the store as it stands, so a send
that went early or late corrects it. `walk` is the projection's walk on a virtual clock, which asks for a day plan as
it reaches each day. Pure: nothing here reads the store or the clock.

`plan_new` is the same plan of the new first emails alone (`queue.NEW`): what a first email of the Apollo list yields to
(`queue._yield_to_new`, #9 sending order ruling, 2026-12-28).
"""
import heapq
from bisect import insort
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from itertools import islice

from outreach.sending import calendar as cal
from outreach.sending import human, pace, queue
from outreach.sending.config import SendConfig

__all__ = ["DayPlan", "plan_day", "plan_new", "plan_with", "walk", "outranks"]


@dataclass(frozen=True)
class DayPlan:
    """The emails that outrank a follow-up and are expected to still go today, by account (address) and by company
    (the surviving company, to each email's expected moment), and the follow-ups the day's floor lets through."""
    day: date
    by_account: Mapping[str, frozenset[int]]
    by_company: Mapping[int, Mapping[int, datetime]]
    floor: frozenset[int] = frozenset()


PlanFor = Callable[..., "DayPlan | None"]


def outranks(q: queue.Queued, now: datetime, cfg: SendConfig) -> bool:
    """A first email, or a follow-up he clicked Send now or Send next on: what a follow-up of normal priority waits
    behind."""
    return q.seq == 0 or queue.priority_on(q.priority, q.urgent_at, now, cfg) != "normal"


class _Lines:
    """The emails a walk still has to place, kept so that a step decides only the ones that could go next. First
    emails of normal priority to one company, in one time zone and from one account wait for the same things, so they
    go one after another in queue order: only the first two of such a line are ever decided (`front`; the second
    because, once the first is placed, it still says how long the account's day has). Every other email is its own."""

    def __init__(self, p: queue.Prepared, pending: list[queue.Queued], cfg: SendConfig):
        self.p, self.cfg = p, cfg
        self.still = {q.message_id for q in pending}  # not placed and not dropped
        self.front: list[queue.Queued] = []  # in queue order
        self._order = {q.message_id: n for n, q in enumerate(pending)}
        self._others: list[queue.Queued] = []
        self._line: dict[int, tuple] = {}  # message id to its line
        self._lines: dict[tuple, deque[queue.Queued]] = {}  # each line behind its front two, in queue order
        by_id: dict[tuple, list[queue.Queued]] = {}
        for q in pending:
            if q.seq != 0 or q.priority != "normal":
                self._others.append(q)
                self.front.append(q)
                continue
            key = (q.company_id, q.tz, p.routes[q.message_id].account)
            self._line[q.message_id] = key
            by_id.setdefault(key, []).append(q)
            line = self._lines.setdefault(key, deque())
            if len(by_id[key]) <= 2:
                self.front.append(q)
            else:
                line.append(q)
        self._whole = by_id  # each line whole, in queue order
        self.new = [q for q in pending if q.turn == queue.NEW and q.seq == 0]

    def _leave(self, message_id: int) -> None:
        self.still.discard(message_id)
        self.front = [q for q in self.front if q.message_id != message_id]

    def placed(self, message_id: int) -> None:
        """The email went: the next of its line comes to the front."""
        self._leave(message_id)
        line = self._lines.get(self._line.get(message_id))
        if line:
            insort(self.front, line.popleft(), key=lambda q: self._order[q.message_id])

    def drop(self, message_ids: set[int]) -> None:
        """These never go in the walk, nor does anyone behind them in their lines."""
        for message_id in message_ids:
            self._leave(message_id)
            key = self._line.get(message_id)
            if key is not None:
                self.still -= {q.message_id for q in self._lines[key]}
                self._lines[key].clear()

    def for_plan(self) -> list[queue.Queued]:
        """What a day plan needs of the queue, in queue order: every other email, and of each line the first ones, as
        many as its company can get in a day."""
        out = [q for q in self._others if q.message_id in self.still]
        for (company, _, _), line in self._whole.items():
            most = (self.p.paces.get(company) or pace.default_pace(self.cfg)).daily
            out += islice((q for q in line if q.message_id in self.still), max(most, 1))
        return sorted(out, key=lambda q: self._order[q.message_id])

    def new_left(self) -> list[queue.Queued]:
        """The new first emails not placed yet."""
        self.new = [q for q in self.new if q.message_id in self.still]
        return self.new


def walk(p: queue.Prepared, start: datetime, end: datetime, cfg: SendConfig, *, pending: list[queue.Queued],
         sends: dict, sent_by_day: dict, next_send: dict, plan_for: PlanFor | None = None,
         enough: int | None = None) -> dict[int, datetime]:
    """Message id to the moment it is expected to send, walking from `start` to `end` on a virtual clock. At each
    moment the sender's own rule (`queue.decide_all`) says what may go, each account (`p.senders`, in order) places
    its pick (`queue.pick`), the send is counted against its company and its day, and the walk moves to the next
    moment a wait ends when nothing can go. `pending`, `sends`, `sent_by_day` and `next_send` are the walk's state and
    are changed in place. `plan_for` gives the day plan of the day a moment falls on (asked when the walk reaches a
    day, and again whenever a follow-up would wait on it, with the walk's state then); without it no follow-up yields
    to first emails.

    With `enough`, the walk stops when it reaches a new day with at least that many placed. `pending` is left with the
    emails it did not get to.

    Spacing is the expected gap (`human.expected_gap_minutes`), not a random one. A message that cannot go in the
    walk (a wait no clock ends, or one that ends past `end`) is dropped from `pending` when it is first seen."""
    placed: dict[int, datetime] = {}
    plans: dict[date, DayPlan | None] = {}

    def never(found: list[queue.Verdict]) -> set[int]:
        """A message whose wait no clock can end (a stop, a hold, a pause: the walk changes none of them), or that
        ends past `end`, never goes in this walk."""
        return {v.message_id for v in found if v.reason != "ready" and (
            v.reason not in queue.TIME_REASONS or v.earliest_at is None or v.earliest_at > end)}

    # Once over the whole queue, so no line starts behind an email that never goes.
    out = never(queue.decide_all(p, start, cfg, gate=None, pending=pending, sends=sends, sent_by_day=sent_by_day,
                                 next_send=next_send))
    lines = _Lines(p, [q for q in pending if q.message_id not in out], cfg)
    at = start
    while lines.front and at <= end:
        day = cal.ny_date(at, cfg)
        if day not in plans:
            if enough is not None and len(placed) >= enough:
                break
            plans[day] = plan_for(at, lines.for_plan(), sends, sent_by_day, next_send) if plan_for else None
        plan = plans[day]
        found = queue.decide_all(p, at, cfg, gate=None, pending=lines.front, sends=sends, sent_by_day=sent_by_day,
                                 next_send=next_send, plan=plan, still=lines.still)
        new = plan_new(p, at, cfg, pending=lines.new_left(), ready=lines.front, sends=sends, sent_by_day=sent_by_day,
                       next_send=next_send, decided={v.message_id: v for v in found}) if lines.new_left() else None
        if new is not None:
            found = queue.decide_all(p, at, cfg, gate=None, pending=lines.front, sends=sends, sent_by_day=sent_by_day,
                                     next_send=next_send, plan=plan, still=lines.still, new=new)
        if plan is not None and ({v.account for v in found if v.reason == "firsts_first" and not v.ahead}
                                 - {v.account for v in found if v.reason == "ready" and v.ahead}):
            # A plan made earlier in the day can still count first emails that no longer fit it. Before a follow-up
            # waits on one, plan again at this moment, as the sender does at every decision. An account with an
            # outranking email ready needs no new plan: that one goes first whatever the plan says (`queue.pick`).
            plan = plans[day] = plan_for(at, lines.for_plan(), sends, sent_by_day, next_send,
                                         {v.message_id: v for v in found})
            found = queue.decide_all(p, at, cfg, gate=None, pending=lines.front, sends=sends, sent_by_day=sent_by_day,
                                     next_send=next_send, plan=plan, still=lines.still, new=new)
        gone = never(found)
        if gone:
            lines.drop(gone)
            found = [v for v in found if v.message_id not in gone]
        # The sender's pick for each account. After one placement the queue is decided again at the same moment, so
        # the next account sees that send at its company.
        account = q = None
        for account in p.senders:
            q = queue.pick(found, lines.front, now=at, cfg=cfg, account=account)
            if q is not None:
                break
        if q is not None:
            placed[q.message_id] = at
            sends.setdefault(q.company_id, []).append((at, q.seq == 0, p.days[account].account_id))
            per_day = sent_by_day.setdefault(account, {})
            per_day[day] = per_day.get(day, 0) + 1
            # The sender's rule: minutes left in the window of the account's recipients that can still go today (as
            # decided at `at`, before this placement) over the account's sends left, never below its full window
            # today over its limit (a late start sends fewer, not faster).
            limit = p.days[account].limit
            left = max(limit - per_day[day], 0)
            others = [v for v in found if v.message_id != q.message_id]
            minutes_left = queue.minutes_left_for(others, lines.front, at, cfg, account)
            day_minutes = queue.day_minutes_for(others, lines.front, at, cfg, account)
            next_send[account] = at + timedelta(minutes=human.expected_gap_minutes(
                minutes_left, left, cfg.on(day), day_minutes=day_minutes, limit=limit))
            lines.placed(q.message_id)
            continue
        # A wait that ends before the email's account is free again changes nothing yet, so the walk goes on to the
        # moment the account is (Send now does not wait for that).
        hurry = {q.message_id for q in lines.front if q.priority == "now"}
        later = [v.earliest_at if v.message_id in hurry else max(v.earliest_at, next_send.get(v.account) or at)
                 for v in found if v.reason in queue.TIME_REASONS and v.earliest_at is not None and v.earliest_at > at]
        if not later:
            break
        at = min(later)
    pending[:] = [q for q in pending if q.message_id in lines.still]
    return placed


# The waits that can still end today, so a follow-up held by one of them may use the day's floor.
_TODAY_WAITS = frozenset({"spacing", "per_company_gap", "window", "followup_not_due"})


def _floor(p: queue.Prepared, now: datetime, cfg: SendConfig, rest: list[queue.Queued], sends: dict,
           sent_by_day: dict, next_send: dict, decided: dict | None = None) -> frozenset[int]:
    """Each account's floor follow-ups today: of `rest` (follow-ups of normal priority, in queue order), the first
    `followup_floor_per_day` less the follow-ups it sent today, among those that can still go today (ready, or a wait
    that ends before the day does)."""
    if cfg.followup_floor_per_day <= 0 or not rest:
        return frozenset()
    today = cal.ny_date(now, cfg)
    begins = queue.day_start(today, cfg)
    end = queue.day_end(today, cfg)
    found = _decided(p, now, cfg, rest, sends, sent_by_day, next_send, decided)
    # A follow-up a plan already holds (`firsts_first`) was ready: it may still use the floor.
    open_today = {v.message_id: v.account for v in found if v.account is not None and (
        v.reason in ("ready", "firsts_first")
        or (v.reason in _TODAY_WAITS and v.earliest_at is not None and v.earliest_at <= end))}
    out: set[int] = set()
    for address, d in p.days.items():
        left = cfg.followup_floor_per_day - sum(1 for company in sends.values() for at, first, aid in company
                                                if not first and aid == d.account_id and at >= begins)
        for q in rest:
            if left <= 0:
                break
            if open_today.get(q.message_id) == address:
                out.add(q.message_id)
                left -= 1
    return frozenset(out)


def _decided(p: queue.Prepared, now: datetime, cfg: SendConfig, items: list[queue.Queued], sends: dict,
             sent_by_day: dict, next_send: dict, decided: dict | None) -> list[queue.Verdict]:
    """The verdicts of `items` at `now`: from `decided` (message id to a verdict already made at `now` on the same
    state) when the caller has them, else decided here."""
    if decided is not None and all(q.message_id in decided for q in items):
        return [decided[q.message_id] for q in items]
    return queue.decide_all(p, now, cfg, gate=None, pending=items, sends=sends, sent_by_day=sent_by_day,
                            next_send=next_send)


def plan_day(p: queue.Prepared, now: datetime, cfg: SendConfig, *, pending: list[queue.Queued] | None = None,
             sends: dict | None = None, sent_by_day: dict | None = None,
             next_send: dict | None = None, decided: dict | None = None) -> DayPlan:
    """The day plan at `now`: the day's floor follow-ups (`_floor`), then the outranking emails of `pending` (default
    the whole queue: first emails, his clicks and the floor) placed on the rest of the day. One pass of the sender's
    own verdicts says which can still go today and from when; a small event loop then places them, each account at its
    expected pace (`human.expected_gap_minutes`, as the projection uses) from its next free moment, each company with
    its gap and its first email allowance left today (its size band's limit less the first emails it got today). One
    that no longer fits its recipient's hours today is left out. Unlike `walk`, nothing is decided again as it goes,
    so a plan costs one pass of the queue, or none when the caller hands over `decided` (message id to its verdict at
    `now` on the same state; a plan changes only the verdicts of follow-ups it holds). The state (each default what
    `p` read) is read, never changed."""
    now = now.astimezone(timezone.utc)
    today = cal.ny_date(now, cfg)
    pending = p.queue if pending is None else pending
    sends = p.sends if sends is None else sends
    if sent_by_day is None:
        sent_by_day = {a: {today: d.sent_today} for a, d in p.days.items()}
    if next_send is None:
        next_send = {a: d.next_send for a, d in p.days.items()}
    floor = _floor(p, now, cfg, [q for q in pending if not outranks(q, now, cfg)], sends, sent_by_day, next_send,
                   decided)
    ahead = [q for q in pending if outranks(q, now, cfg) or q.message_id in floor]
    if not ahead:
        return DayPlan(day=today, by_account={}, by_company={}, floor=floor)
    begins, end = queue.day_start(today, cfg), queue.day_end(today, cfg)
    found = _decided(p, now, cfg, ahead, sends, sent_by_day, next_send, decided)
    place = {q.message_id: n for n, q in enumerate(ahead)}  # queue order: who goes first when several can
    heap: list[tuple[datetime, int, str]] = []
    for v in found:
        if v.account is None or v.account not in p.days:
            continue
        if v.reason in ("ready", "firsts_first"):  # one an earlier plan held was ready
            heapq.heappush(heap, (now, place[v.message_id], v.account))
        elif v.reason in _TODAY_WAITS and v.earliest_at is not None and v.earliest_at <= end:
            heapq.heappush(heap, (v.earliest_at, place[v.message_id], v.account))
    # Each account sends at its expected pace from its next free moment; each company keeps its gap and its first
    # email allowance left today. An email that cannot go at its moment goes back in line at the moment it can.
    free, pace_gap = {}, {}
    for address, d in p.days.items():
        used = sent_by_day.get(address, {}).get(today, 0)
        minutes_left = queue.minutes_left_for(found, ahead, now, cfg, address)
        day_minutes = queue.day_minutes_for(found, ahead, now, cfg, address)
        pace_gap[address] = timedelta(minutes=human.expected_gap_minutes(
            minutes_left, max(d.limit - used, 0), cfg.on(today), day_minutes=day_minutes, limit=d.limit))
        free[address] = max(now, next_send.get(address) or now)
    firsts_left: dict[int, int] = {}
    company_free: dict[int, datetime] = {}  # when each company's gap after its last placed email ends
    closes: dict[str, datetime] = {}  # each time zone's window close today
    by_account: dict[str, set[int]] = {}
    by_company: dict[int, dict[int, datetime]] = {}
    while heap:
        at, n, account = heapq.heappop(heap)
        q = ahead[n]
        company_pace = p.paces.get(q.company_id) or pace.default_pace(cfg)
        if q.seq == 0:
            if q.company_id not in firsts_left:
                firsts_left[q.company_id] = company_pace.daily - sum(
                    1 for sent_at, first, _ in sends.get(q.company_id, []) if first and sent_at >= begins)
            if firsts_left[q.company_id] <= 0:
                continue
        can = max(at, free[account])
        if q.company_id in company_free:
            can = max(can, company_free[q.company_id])
        if q.tz not in closes:
            closes[q.tz] = queue.window_close(now, cal.recipient_zone(q.tz), cfg)
        if can > closes[q.tz]:
            continue  # it no longer fits the recipient's hours today
        if can > at:
            heapq.heappush(heap, (can, n, account))
            continue
        if q.seq == 0:
            firsts_left[q.company_id] -= 1
        free[account] = at + pace_gap[account]
        company_free[q.company_id] = at + human.company_gap(q.company_id, at, cfg, company_pace)
        by_account.setdefault(account, set()).add(q.message_id)
        by_company.setdefault(q.company_id, {})[q.message_id] = at
    return DayPlan(day=today, by_account={a: frozenset(ids) for a, ids in by_account.items()},
                   by_company=by_company, floor=floor)


def plan_new(p: queue.Prepared, now: datetime, cfg: SendConfig, *, pending: list[queue.Queued],
             decided: Mapping[int, queue.Verdict], ready: list[queue.Queued] | None = None, sends: dict | None = None,
             sent_by_day: dict | None = None, next_send: dict | None = None) -> DayPlan | None:
    """The day plan of the new first emails of `pending` alone, as if nothing else were sent: when each could go today.
    None when there is none, or when no first email of the Apollo list among `ready` (default `pending`) is ready, so
    nothing could take their place. `decided`: the verdicts at `now`, of every message or of those looked at."""
    listed = {q.message_id for q in (pending if ready is None else ready) if q.turn in (queue.LIST_FITS, queue.LIST_REST)}
    if not any(m in decided and decided[m].reason == "ready" for m in listed):
        return None
    new = [q for q in pending if q.turn == queue.NEW and q.seq == 0]
    return plan_day(p, now, cfg, pending=new, sends=sends, sent_by_day=sent_by_day, next_send=next_send,
                    decided=decided) if new else None


def plan_with(p: queue.Prepared, cfg: SendConfig) -> PlanFor:
    """A `plan_for` for `walk`: the day plan from the walk's own state when it reaches a new day."""
    def plan_for(at: datetime, pending: list, sends: dict, sent_by_day: dict, next_send: dict,
                 decided: dict | None = None) -> DayPlan:
        return plan_day(p, at, cfg, pending=pending, sends=sends, sent_by_day=sent_by_day, next_send=next_send,
                        decided=decided)
    return plan_for

