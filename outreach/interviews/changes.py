"""Calls that get cancelled or moved (Dec 22, migration 0032). The acme.example recruiter cancelled the Dec 22 call in
the thread where he had picked it, and Knock kept the date until it was fixed by hand.

`observe_change` takes one message `change_signals.detect_change` read as a cancel or a move, ties it to one company the
way `calls.match_company` does (or, for a calendar or booking cancel that names no company, to the one kept call at the
exact moment it cancels), and to the date Knock holds for that company from today on (`held`): a kept call, his
interview record's first call date, or his saved interview answer's next date. It then keeps a proposal for his click:
a new `call_change` for that company, or the one already waiting updated with the newer mail. Nothing else changes.

His Keep (`keep`) clears that date everywhere it is held (a cancel, or a move with no new time in the mail) or moves it
there (a move): the kept call's moment, his record's first call date, his saved answer's next date. So Today's next date
and `/api/summary`'s `next_on` follow. His Not right (`dismiss`) puts it away and changes nothing.

Refused, never guessed: no single company, no date held there from today on, a cancel naming a day Knock holds no call
on, or two dates held and the mail naming neither. A calendar update that keeps the time says nothing new. A message
that moves a call while nothing is held there goes back to `calls` and is read as a call coming, as before.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

from outreach.interviews import calls
from outreach.interviews import change_signals as cs
from outreach.interviews import signals as sig
from outreach.interviews.ahead import describe_day
from outreach.interviews.records import read_records, survivor_map
from outreach.sending.mail import MessageMeta
from outreach.store.writes import append_event

__all__ = ["Held", "ChangeRow", "SOURCE_WORDS", "held", "observe_change", "keep", "dismiss", "pending",
           "describe_day"]

SOURCE_WORDS = {"their_reply": "their reply", "calendar": "a calendar notice", "booking": "a booking notice",
                "his_reply": "his reply proposing a new time"}


@dataclass(frozen=True)
class Held:
    day: str  # New York date
    at: str | None  # the moment, when a kept call states it


@dataclass(frozen=True)
class ChangeRow:
    change_id: int
    company_id: int  # the survivor
    company: str
    kind: str
    old_on: str
    old_at: str | None
    new_at: str | None
    minutes: int | None
    signal: str
    found_at: str
    revision: int


def held(conn: sqlite3.Connection, ix, company_id: int, since_day: str) -> list[Held]:
    """The dates Knock holds for `company_id` (its merged family included) on or after `since_day`, soonest first."""
    family = calls._family(conn, ix, company_id)
    marks = ",".join("?" * len(family))
    out: dict[str, str | None] = {}
    for (at,) in conn.execute(f"SELECT call_at FROM interview_call WHERE company_id IN ({marks}) AND status = 'kept' "
                              "AND call_at IS NOT NULL ORDER BY call_at", family):
        day = calls.call_day(at)
        if day >= since_day and out.get(day) is None:
            out[day] = at
    record = read_records(conn, ix.survivor).get(company_id)
    if record is not None and record.first_call_on and record.first_call_on >= since_day:
        out.setdefault(record.first_call_on, None)
    for (on,) in conn.execute(f"SELECT next_on FROM interview_answer WHERE answer = 'yes' AND company_id IN ({marks}) "
                              "AND next_on IS NOT NULL", family):
        if on >= since_day:
            out.setdefault(on, None)
    return [Held(day, out[day]) for day in sorted(out)]


def _match_signal(ch: cs.Change) -> sig.Signal:
    """The change as `calls.match_company` reads a call: his reply only through its thread."""
    kind = "slot_picked" if ch.source == "his_reply" else "ats_next_steps" if sig.is_ats(ch.domain) else \
        "calendar_invite"
    return sig.Signal(kind, None, ch.domain, ch.hints, ch.slugs, ch.named_hiring)


def _by_time(conn: sqlite3.Connection, ix, ch: cs.Change) -> calls.Match | None:
    """A calendar or booking cancel that names no company: the one company with a kept call at the moment it
    cancels."""
    if ch.kind != "cancel" or ch.source not in ("calendar", "booking") or not ch.times:
        return None
    moments = sorted({calls._stamp(t.at) for t in ch.times})
    marks = ",".join("?" * len(moments))
    found = ix.live(r[0] for r in conn.execute(
        f"SELECT company_id FROM interview_call WHERE status = 'kept' AND call_at IN ({marks})", moments))
    return calls.Match(found.pop(), "time") if len(found) == 1 else None


def _same(t: sig.CallTime, h: Held) -> bool:
    if h.at is not None:
        return calls._stamp(t.at) == h.at
    return calls.call_day(calls._stamp(t.at)) == h.day


def _resolve(ch: cs.Change, dates: list[Held]) -> tuple[str, Held | None, sig.CallTime | None]:
    """What the message does to the dates held: (`cancel`, `move`, `same` or `pass`, the date it changes, the new
    time), or (`refused: why`, None, None). `pass` hands the message back to `calls`."""
    days = {calls.call_day(calls._stamp(t.at)) for t in ch.times}
    named = [h for h in dates if h.day in days]
    if len(named) == 1:
        target = named[0]
    elif len(dates) == 1 and not (ch.kind == "cancel" and ch.source in ("calendar", "booking") and ch.times):
        target = dates[0]
    elif ch.kind == "cancel" and ch.times and not named:
        return "refused: it cancels a day Knock holds no call on", None, None
    elif ch.source == "his_reply" and not ch.move_words:
        return "pass", None, None
    else:
        return "refused: more than one call is ahead there and the mail names neither", None, None
    if ch.kind == "cancel":
        return "cancel", target, None
    others = [t for t in ch.times if not _same(t, target)]
    if ch.source in ("calendar", "booking"):
        return ("move", target, others[0]) if others else ("same", target, None)
    if len(others) == 1:
        return "move", target, others[0]
    if not ch.move_words:
        return "pass", None, None
    return "move", target, None  # moved, with no new time or several offered


def observe_change(conn: sqlite3.Connection, account_id: int, meta: MessageMeta, ch: cs.Change, *, key: str,
                   touch_id: int | None, now: str, apply: bool, actor: str, ix) -> calls.Outcome | None:
    """Read one change message. None hands it back to `calls` (a move while nothing is held there). With `apply`, a
    proposal or a message that says nothing new is written (the caller's transaction)."""
    mail_at = calls._stamp(datetime.fromtimestamp(meta.internal_ms / 1000, tz=timezone.utc))
    subject = (meta.subject or "")[:300]
    m = calls.match_company(conn, _match_signal(ch), touch_id=touch_id, now=now, subject=meta.subject or "", index=ix)
    if m.company_id is None:
        m = _by_time(conn, ix, ch) or m
    if m.company_id is None:
        return None if ch.kind == "move" else calls.Outcome("refused", None, m, mail_at=mail_at, subject=subject,
                                                             change=ch)
    company = ix.names.get(m.company_id, "")
    since = max(calls.call_day(now), calls.call_day(mail_at))
    dates = held(conn, ix, m.company_id, since)
    if not dates:
        if ch.kind == "move":
            return None
        return calls.Outcome("refused", None, calls.Match(None, "no call is ahead there to cancel", (m.company_id,)),
                             company, mail_at=mail_at, subject=subject, change=ch)
    record = read_records(conn, ix.survivor).get(m.company_id)
    what, target, new = _resolve(ch, dates)
    if what == "pass":
        return None
    if what.startswith("refused"):
        return calls.Outcome("refused", None, calls.Match(None, what.split(": ", 1)[1], (m.company_id,)), company,
                             mail_at=mail_at, subject=subject, change=ch)
    new_at = calls._stamp(new.at) if new is not None else None
    covered = record is not None and mail_at <= record.recorded_at  # he wrote his record knowing this mail
    family = calls._family(conn, ix, m.company_id)
    marks = ",".join("?" * len(family))
    waiting = conn.execute(f"SELECT * FROM call_change WHERE company_id IN ({marks}) AND status = 'new' "
                           "ORDER BY change_id", family).fetchone()
    if what == "same" or covered:
        result, change_id = "known", None
    elif waiting is not None:
        result, change_id = "updated", waiting["change_id"]
    else:
        result, change_id = "new", None
    out = calls.Outcome(result, None, m, company, None, mail_at, subject, change=ch, change_id=change_id,
                        change_kind=what if result != "known" else "", old_on=target.day, new_at=new_at)
    if not apply:
        return out
    minutes = new.minutes if new is not None else None
    if result == "new":
        change_id = conn.execute(
            "INSERT INTO call_change(company_id, kind, old_on, old_at, new_at, minutes, signal, found_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (m.company_id, what, target.day, target.at, new_at, minutes, ch.source, now)).lastrowid
        append_event(conn, entity="company", entity_id=m.company_id, company_id=m.company_id, kind="call_change_found",
                     actor=actor, at=now, idempotency_key=f"call-change-found:{change_id}",
                     detail={"change_id": change_id, "kind": what, "signal": ch.source, "old_on": target.day,
                             "new_at": new_at, "matched_by": m.matched_by,
                             "text": f"{_headline(what, target.day, new_at)} read from mail"})
        out = calls.Outcome(result, None, m, company, None, mail_at, subject, change=ch, change_id=change_id,
                            change_kind=what, old_on=target.day, new_at=new_at)
    elif result == "updated":
        newest = conn.execute("SELECT max(mail_at) FROM call_change_signal WHERE change_id = ?",
                              (change_id,)).fetchone()[0]
        if newest is None or mail_at >= newest:
            conn.execute("UPDATE call_change SET kind = ?, old_on = ?, old_at = ?, new_at = ?, minutes = ?, signal = ?, "
                         "revision = revision + 1 WHERE change_id = ?",
                         (what, target.day, target.at, new_at, minutes, ch.source, change_id))
    conn.execute("INSERT INTO call_change_signal(signal_key, account_id, company_id, change_id, kind, signal, "
                 "matched_by, domain, subject, mail_at, new_at, found_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (key, account_id, m.company_id, change_id, ch.kind, ch.source, m.matched_by, ch.domain, subject,
                  mail_at, new_at, now))
    return out


def _headline(kind: str, old_on: str, new_at: str | None) -> str:
    if kind == "cancel":
        return f"Call cancelled: {describe_day(old_on)}"
    if new_at is None:
        return f"Call moved: {describe_day(old_on)}, no new time yet"
    return f"Call moved: {describe_day(old_on)} to {calls.describe_time(new_at)}"


# ------------------------------------------------------------------------------------------------- his clicks


def _decide(conn: sqlite3.Connection, change_id: int, revision: int, status: str, now: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM call_change WHERE change_id = ?", (change_id,)).fetchone()
    if row is None:
        raise calls.CallError("not_found", f"There is no call change {change_id}.")
    if row["status"] != "new":
        raise calls.CallError("conflict", f"That change was already {'kept' if row['status'] == 'kept' else 'put away'}.")
    if row["revision"] != revision:
        raise calls.CallError("conflict", "That change was updated since Today loaded it. Reload Today and choose again.")
    conn.execute("UPDATE call_change SET status = ?, decided_at = ?, revision = revision + 1 WHERE change_id = ? "
                 "AND revision = ?", (status, now, change_id, revision))
    return row


def keep(conn: sqlite3.Connection, change_id: int, revision: int, *, now: str) -> None:
    """His Keep: the date the change names is cleared (a cancel, or a move with no new time) or moved, wherever Knock
    holds it for that company: its kept calls, his interview record's first call date, his saved answer's next date.
    Runs in the caller's transaction."""
    row = _decide(conn, change_id, revision, "kept", now)
    survivor = survivor_map(conn)
    company_id = survivor(row["company_id"])
    family = [r[0] for r in conn.execute("SELECT company_id FROM company") if survivor(r[0]) == company_id]
    marks = ",".join("?" * len(family))
    old_on, new_at = row["old_on"], row["new_at"]
    new_on = calls.call_day(new_at) if new_at else None
    changed: dict[str, int] = {"calls": 0, "record": 0, "answers": 0}
    for call in conn.execute(f"SELECT call_id, call_at FROM interview_call WHERE company_id IN ({marks}) "
                             "AND status = 'kept' AND call_at IS NOT NULL", family).fetchall():
        if calls.call_day(call["call_at"]) == old_on:
            conn.execute("UPDATE interview_call SET call_at = ?, minutes = ?, revision = revision + 1 WHERE call_id = ?",
                         (new_at, row["minutes"] if new_at else None, call["call_id"]))
            changed["calls"] += 1
    record = read_records(conn, survivor).get(company_id)
    if record is not None and record.first_call_on == old_on:
        conn.execute("UPDATE interview_record SET first_call_on = ?, recorded_at = ?, revision = revision + 1 "
                     "WHERE company_id = ? AND revision = ?", (new_on, now, record.company_id, record.revision))
        changed["record"] = 1
    changed["answers"] = conn.execute(f"UPDATE interview_answer SET next_on = ? WHERE answer = 'yes' AND company_id IN "
                                      f"({marks}) AND next_on = ?", (new_on, *family, old_on)).rowcount
    kind = "call_cancelled" if row["kind"] == "cancel" else "call_moved"
    append_event(conn, entity="company", entity_id=company_id, company_id=company_id, kind=kind, actor="owner",
                 at=now, idempotency_key=f"call-change-kept:{change_id}",
                 detail={"change_id": change_id, "old_on": old_on, "old_at": row["old_at"], "new_at": new_at,
                         "changed": changed, "text": _headline(row["kind"], old_on, new_at)})


def dismiss(conn: sqlite3.Connection, change_id: int, revision: int, *, now: str) -> None:
    """His Not right: the change is put away and nothing else changes."""
    row = _decide(conn, change_id, revision, "dismissed", now)
    append_event(conn, entity="company", entity_id=row["company_id"], company_id=row["company_id"],
                 kind="call_change_dismissed", actor="owner", at=now, idempotency_key=f"call-change-dismissed:{change_id}",
                 detail={"change_id": change_id, "text": "Not right: the call stays as it was"})


def pending(conn: sqlite3.Connection) -> list[ChangeRow]:
    """Changes waiting for his click, soonest call first."""
    survivor = survivor_map(conn)
    names = dict(conn.execute("SELECT company_id, name FROM company"))
    out = []
    for r in conn.execute("SELECT * FROM call_change WHERE status = 'new' ORDER BY old_on, change_id"):
        owner = survivor(r["company_id"])
        out.append(ChangeRow(r["change_id"], owner, names.get(owner, ""), r["kind"], r["old_on"], r["old_at"],
                             r["new_at"], r["minutes"], r["signal"], r["found_at"], r["revision"]))
    return out

