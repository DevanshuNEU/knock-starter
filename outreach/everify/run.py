"""E-Verify by lookup for the jobs he is about to apply to (job plan step 7, his ruling of Dec 21).

Which companies (`due`): those on Apply today, in the list's order, then those he marked applied, newest first; each
once, by the survivor of any merge, and only while it has no E-Verify fact and no earlier lookup (`everify_lookup`).
Knock never looks a company up twice, whatever the answer was.

How (`run`): one search per company in the public E-Verify Employer Search (`outreach.everify.search`), at least
`LOOKUP_GAP_S` between two lookups and at most `DAY_CAP` lookups a New York day. The first refusal (a 429, a 403, a
challenge page, a server error, no answer, or robots.txt saying no) stops the day: `everify_stop` holds that day and no
request goes out again before the next one. A refused lookup stores nothing, so the company is due again tomorrow.

What it stores, one write unit per company: the `everify_lookup` row, and for `enrolled` or `not_enrolled` one
`everify` evidence row (confidence estimate, since the match is by name; source `everify`, the search page as its
source, the matching record as its quote, today as observed_on). Apply today reads facts live, so the row re-ranks on
its next read. A hand fact he records later is locked and wins over this one.
"""
from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from outreach.everify.match import Verdict, judge, query_for
from outreach.everify.search import PAGE, Refused
from outreach.outcomes.windows import ny_day
from outreach.pipeline.apply_today import apply_today
from outreach.ranking.common import canonical_ids
from outreach.rules.facts import EvidenceDraft
from outreach.rules.rebuild import record_evidence
from outreach.store import append_event, utcnow
from outreach.store.atomic import atomic

__all__ = ["DAY_CAP", "LOOKUP_GAP_S", "Lookup", "Report", "due", "looked_today", "stopped_today", "run"]

DAY_CAP = 20  # lookups a New York day, at most
LOOKUP_GAP_S = 30.0  # seconds between two lookups, at least (each lookup is one request after the session opens)


class Finder(Protocol):
    """What `run` needs from the search: `find(name)` gives the rows or raises `Refused`."""

    def find(self, name: str) -> list[dict] | str:
        ...


@dataclass(frozen=True)
class Lookup:
    company_id: int
    name: str
    query: str
    result: str
    detail: str


@dataclass
class Report:
    looked: list[Lookup] = field(default_factory=list)
    stopped: str | None = None  # why the day stopped, when it did
    skipped: str | None = None  # why nothing was asked: the day's cap reached, or the day already stopped
    waiting: int = 0  # companies still due after this run

    def lines(self) -> list[str]:
        out = [f"{x.name}: {x.result} ({x.detail})" for x in self.looked]
        if self.stopped:
            out.append(f"Stopped for the day: {self.stopped}")
        if self.skipped:
            out.append(self.skipped)
        out.append(f"{len(self.looked)} looked up, {self.waiting} still due")
        return out


def _has_fact_or_lookup(conn: sqlite3.Connection, ids: list[int]) -> set[int]:
    if not ids:
        return set()
    return {cid for (cid,) in conn.execute(
        "SELECT company_id FROM company_fact WHERE fact = 'everify' AND company_id IN (SELECT value FROM json_each(?)) "
        "UNION SELECT company_id FROM everify_lookup WHERE company_id IN (SELECT value FROM json_each(?))",
        (json.dumps(ids), json.dumps(ids)))}


def due(conn: sqlite3.Connection, now: str, staffing: frozenset[int] | None = None) -> list[tuple[int, str]]:
    """(company_id, name) still to look up, Apply today's companies first, then the ones he applied to."""
    canon = canonical_ids(conn)
    order: list[int] = []
    for r in apply_today(conn, now, staffing).rows:
        if r.company_id not in order:
            order.append(r.company_id)
    for (cid,) in conn.execute(
            "SELECT company_id FROM outreach_touch WHERE channel = 'application' AND undone_at IS NULL "
            "GROUP BY company_id ORDER BY max(sent_at) DESC, company_id"):
        c = canon.get(cid, cid)
        if c not in order:
            order.append(c)
    done = _has_fact_or_lookup(conn, order)
    names = dict(conn.execute("SELECT company_id, name FROM company WHERE company_id IN (SELECT value FROM json_each(?))",
                              (json.dumps(order),)).fetchall())
    return [(cid, names[cid]) for cid in order if cid not in done and cid in names]


def looked_today(conn: sqlite3.Connection, now: str) -> int:
    """Lookups made on `now`'s New York day (the last two UTC days hold every one of them)."""
    today = ny_day(now)
    return sum(1 for (at,) in conn.execute(
        "SELECT looked_at FROM everify_lookup WHERE looked_at >= date(?, '-2 days')", (now,)) if ny_day(at) == today)


def stopped_today(conn: sqlite3.Connection, now: str) -> str | None:
    row = conn.execute("SELECT why FROM everify_stop WHERE day = ?", (ny_day(now),)).fetchone()
    return None if row is None else (row[0] or "refused")


def _store(conn: sqlite3.Connection, cid: int, query: str, v: Verdict, at: str) -> None:
    with atomic(conn, "everify_lookup"):
        conn.execute("INSERT INTO everify_lookup(company_id, looked_at, query, result, detail) VALUES (?, ?, ?, ?, ?)",
                     (cid, at, query, v.result, v.detail))
        if v.result in ("enrolled", "not_enrolled"):
            draft = EvidenceDraft("everify", v.result, "estimate", "everify", source_ref=PAGE,
                                  quote=f"Searched {query!r}: {v.detail}", observed_on=ny_day(at))
            record_evidence(conn, cid, [draft], actor="source", at=at)


def _stop(conn: sqlite3.Connection, now: str, why: str) -> None:
    with atomic(conn, "everify_stop"):
        conn.execute("INSERT INTO everify_stop(day, stopped_at, why) VALUES (?, ?, ?) ON CONFLICT(day) DO NOTHING",
                     (ny_day(now), now, why))
        append_event(conn, entity="source", kind="everify_stopped", actor="source", at=now,
                     detail={"why": why}, idempotency_key=f"everify-stop:{ny_day(now)}")


def run(conn: sqlite3.Connection, finder_factory: Callable[[], Finder], *, clock: Callable[[], str] = utcnow,
        sleep: Callable[[float], None] = time.sleep, cap: int = DAY_CAP, gap_s: float = LOOKUP_GAP_S) -> Report:
    """Look up what is due, within today's cap, until a refusal. `finder_factory` opens the search only when needed.
    `cap` may lower the day's limit for one run, never raise it past `DAY_CAP`."""
    now = clock()
    report = Report()
    todo = due(conn, now)
    report.waiting = len(todo)
    why = stopped_today(conn, now)
    if why is not None:
        report.skipped = f"Nothing asked: the search refused Knock earlier today ({why})."
        return report
    left = max(0, min(cap, DAY_CAP) - looked_today(conn, now))
    if left == 0 and todo:
        report.skipped = f"Nothing asked: {DAY_CAP} lookups already made today."
        return report
    finder = None
    asked: dict[str, list[dict] | str] = {}  # one request per name in a run: two companies of one name share it
    for cid, name in todo[:left]:
        query = query_for(name)
        if query not in asked:
            if finder is not None:
                sleep(gap_s)
            finder = finder or finder_factory()
            try:
                asked[query] = finder.find(query)
            except Refused as e:
                _stop(conn, clock(), e.why)
                report.stopped = e.why
                break
        rows = asked[query]
        at = clock()
        v = judge(name, rows)
        _store(conn, cid, query, v, at)
        report.looked.append(Lookup(cid, name, query, v.result, v.detail))
    report.waiting = len(todo) - len(report.looked)
    return report
