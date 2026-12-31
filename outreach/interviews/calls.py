"""Calls Knock reads from his mail (Dec 21, "Knock catches new calls by itself"), migration 0030.

`observe` takes one message the mail readers already read (an inbound one, or one from his Sent), asks `signals.detect`
whether it says a call is coming, ties it to one company (`match_company`) and keeps it for his click: a new
`interview_call` for that company, or the one already waiting updated with the newer date. Nothing changes silently:
a call joins his interview record only when he presses Keep on Today (`keep`); Not a call (`dismiss`) puts it away.

Matching, in order, first one that names exactly one company wins (each follows `merged_into` to the survivor):

1. the thread: the touch the reader tied the message to (a reply in his thread, or his own reply);
2. the hiring system: a board token in a link (`company_alias` `<ats>:<token>`), else the company the hiring
   system's sender name or subject names (`company_name_key`), an application Knock holds breaking a tie;
3. an application Knock holds whose company the subject names;
4. the sender's domain: the people Knock holds at that domain and the companies named by it. A hiring system,
   free mail (gmail.com and the like) and calendar systems are never a company's domain.

Two or more companies, or none, refuse the match: a wrong company is worse than a missed call. A company named for its
domain ("acme.com", made when he logs mail sent by hand) gives way to the one company named "Acme", which is the same
company. A calendar mail that names nothing about hiring counts only through the thread or a person Knock holds at that
domain.

The proposal says how the call came (`channel`, his interview record's when there is one; else application when Knock
holds his application there or a hiring system wrote; else inbound when they started the thread or nobody did; else
note or referral for a LinkedIn touch; else cold email) and the stage (past first call once he has a record or a kept
call there, else first call). A message is read once per mailbox (`interview_signal`). A message that says nothing new
(a call already kept or recorded for that day, or no date while a call is already kept ahead) is kept as read and raises
nothing.
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from outreach.interviews import change_signals
from outreach.interviews import signals as sig
from outreach.interviews.ahead import (CallRow, _stamp, call_day, describe_time, kept_ahead, next_dates,
                                       pending)
from outreach.interviews.records import CHANNELS, STAGES, read_records, survivor_map
from outreach.sending.mail import MessageMeta
from outreach.store.timefmt import ISO_FMT
from outreach.store.writes import append_event, name_key

__all__ = ["Match", "Outcome", "CallRow", "CallError", "SIGNAL_WORDS", "match_company", "observe", "observe_all",
           "keep", "dismiss", "pending", "kept_ahead", "next_dates", "describe_time", "call_day"]

FREE_MAIL = frozenset({"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "msn.com",
                       "yahoo.com", "icloud.com", "me.com", "aol.com", "proton.me", "protonmail.com", "gmx.com"})
# Calendar and meeting systems send for every company, so their domain names none.
SYSTEMS = ("google.com", "calendly.com", "zoom.us", "microsoft.com", "office365.com", "linkedin.com",
           "cal.com", "savvycal.com")
APPLICATION_DAYS = 120
SIGNAL_WORDS = {"ats_next_steps": "a hiring system's next steps email", "calendar_booked": "a booked call",
                "calendar_invite": "a calendar invite", "slot_picked": "his reply picking a time"}
_DOMAIN_NAME = re.compile(r"^[a-z0-9-]+(?:\.[a-z0-9-]+)+$")


class CallError(Exception):
    """A click that cannot be applied: `code` is the API's (`not_found`, `conflict`), `message` says why."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Match:
    company_id: int | None
    matched_by: str  # thread, ats, application, domain; or why it was refused
    candidates: tuple[int, ...] = ()


@dataclass(frozen=True)
class Outcome:
    """What `observe` did with one message: `none` (no call in it), `seen` (read before), `refused` (no single
    company), `known` (nothing new), `new` (a call raised), `updated` (the waiting call got the newer date)."""
    result: str
    signal: sig.Signal | None = None
    match: Match | None = None
    company: str = ""
    call_id: int | None = None
    mail_at: str = ""
    subject: str = ""
    # A cancel or a move (`changes`, migration 0032): what the mail says, the change it raised or updated, what it
    # does to the date held (`cancel` or `move`; empty when it says nothing new), the date and the new moment.
    change: object | None = None
    change_id: int | None = None
    change_kind: str = ""
    old_on: str = ""
    new_at: str | None = None


# ------------------------------------------------------------------------------------------------- matching


class _Index:
    """The store as matching reads it, built once per run."""

    def __init__(self, conn: sqlite3.Connection, now: str):
        self.conn = conn
        self.survivor = survivor_map(conn)
        self.status = dict(conn.execute("SELECT company_id, status FROM company"))
        self.names = dict(conn.execute("SELECT company_id, name FROM company"))
        self.name_keys: dict[str, set[int]] = {}
        for cid, name in self.names.items():
            self.name_keys.setdefault(name_key(name), set()).add(cid)
        since = _stamp(datetime.strptime(now, ISO_FMT).replace(tzinfo=timezone.utc) - timedelta(days=APPLICATION_DAYS))
        self.applied = {self.survivor(r[0]) for r in conn.execute(
            "SELECT DISTINCT company_id FROM outreach_touch WHERE channel = 'application' AND undone_at IS NULL "
            "AND sent_at >= ?", (since,))}

    def live(self, ids) -> set[int]:
        """The surviving companies of `ids`, removed ones left out."""
        out = set()
        for cid in ids:
            s = self.survivor(cid)
            if self.status.get(s) != "removed":
                out.add(s)
        return out

    def by_key(self, key: str) -> set[int]:
        if len(key) < 3:
            return set()
        ids = set(self.name_keys.get(key, ()))
        ids |= {r[0] for r in self.conn.execute("SELECT company_id FROM company_name_key WHERE name_key = ?", (key,))}
        ids |= {r[0] for r in self.conn.execute(
            "SELECT company_id FROM company_alias WHERE alias_key = ? AND source IN ('name','hand','import','merge',"
            "'dba','legal_name')", (key,))}
        return self.live(ids)

    def prefer_named(self, company_id: int) -> int:
        """A company named for its domain gives way to the one company named by the domain's first word."""
        name = (self.names.get(company_id) or "").strip().lower()
        if not _DOMAIN_NAME.match(name):
            return company_id
        twins = self.by_key(name_key(name.split(".")[0])) - {company_id}
        return twins.pop() if len(twins) == 1 else company_id


def _stem(domain: str) -> str:
    parts = domain.split(".")
    return parts[-2] if len(parts) >= 2 else domain


def match_company(conn: sqlite3.Connection, s: sig.Signal, *, touch_id: int | None, now: str, subject: str = "",
                  index: _Index | None = None) -> Match:
    ix = index or _Index(conn, now)
    if touch_id is not None:
        row = conn.execute("SELECT p.company_id FROM touch t JOIN person p ON p.person_id = t.person_id "
                           "WHERE t.touch_id = ?", (touch_id,)).fetchone()
        if row is not None:
            return Match(ix.prefer_named(ix.survivor(row[0])), "thread")
    if s.kind == "slot_picked":
        return Match(None, "his reply is in no thread Knock holds")
    if s.ats:
        for ats, token in s.slugs:
            found = ix.live(r[0] for r in conn.execute("SELECT company_id FROM company_alias WHERE alias_key = ?",
                                                        (f"{ats}:{token}",)))
            if len(found) == 1:
                return Match(ix.prefer_named(found.pop()), "ats")
        for hint in s.hints:
            found = ix.by_key(name_key(hint))
            if len(found) > 1 and len(found & ix.applied) == 1:
                return Match((found & ix.applied).pop(), "application")
            if len(found) == 1:
                return Match(ix.prefer_named(found.pop()), "ats")
            if len(found) > 1:
                return Match(None, "the hiring system's mail names more than one company", tuple(sorted(found)))
    subject_key = name_key(" ".join((subject, *s.hints)))
    named = {cid for cid in ix.applied if len(name_key(ix.names.get(cid))) >= 5
             and name_key(ix.names.get(cid)) in subject_key}
    if len(named) == 1:
        return Match(named.pop(), "application")
    domain = s.domain
    if domain and domain not in FREE_MAIL and not sig.is_ats(domain) and \
            not any(domain == d or domain.endswith("." + d) for d in SYSTEMS):
        people = ix.live(r[0] for r in conn.execute(
            "SELECT company_id FROM person WHERE email LIKE ? ESCAPE '\\'",
            ("%@" + domain.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_"),)))
        if not s.named_hiring and s.kind != "ats_next_steps" and not people:
            return Match(None, "a calendar mail that names no hiring, from nobody Knock holds")
        found = {ix.prefer_named(c) for c in people | ix.by_key(name_key(domain)) | ix.by_key(name_key(_stem(domain)))}
        if len(found) == 1:
            return Match(found.pop(), "domain")
        if len(found) > 1:
            return Match(None, f"{domain} belongs to more than one company", tuple(sorted(found)))
    return Match(None, "no company in Knock matches")


# ------------------------------------------------------------------------------------------------- proposing


def _family(conn: sqlite3.Connection, ix: _Index, company_id: int) -> list[int]:
    return [cid for cid in ix.status if ix.survivor(cid) == company_id]


def _channel(conn: sqlite3.Connection, ix: _Index, company_id: int, s: sig.Signal, touch_id: int | None,
             record) -> str:
    if record is not None:
        return record.channel
    family = _family(conn, ix, company_id)
    marks = ",".join("?" * len(family))
    applied = conn.execute(f"SELECT 1 FROM outreach_touch WHERE company_id IN ({marks}) AND channel = 'application' "
                           "AND undone_at IS NULL LIMIT 1", family).fetchone()
    if applied or s.ats:
        return "application"
    if touch_id is not None:
        t = conn.execute("SELECT gmail_thread_id, first_rfc_id FROM touch WHERE touch_id = ?", (touch_id,)).fetchone()
        if t is not None and (t[0] or "").startswith("<") and t[0] != t[1]:
            return "inbound"  # the thread's first email is theirs
    if conn.execute(f"SELECT 1 FROM outreach_touch WHERE company_id IN ({marks}) AND channel IN ('linkedin_request',"
                    "'linkedin_message') AND undone_at IS NULL LIMIT 1", family).fetchone():
        return "note_or_referral"
    if touch_id is not None or conn.execute(
            f"SELECT 1 FROM touch t JOIN person p ON p.person_id = t.person_id WHERE p.company_id IN ({marks}) "
            "AND t.first_sent_at IS NOT NULL LIMIT 1", family).fetchone():
        return "cold_email"
    return "inbound"


def _calls(conn: sqlite3.Connection, ix: _Index, company_id: int, status: str) -> list[sqlite3.Row]:
    family = _family(conn, ix, company_id)
    marks = ",".join("?" * len(family))
    return conn.execute(f"SELECT * FROM interview_call WHERE company_id IN ({marks}) AND status = ? "
                        "ORDER BY call_id", (*family, status)).fetchall()


def _closed_interview(ix: _Index, conn: sqlite3.Connection, company_id: int) -> bool:
    return conn.execute("SELECT 1 FROM company WHERE company_id = ? AND status = 'closed' AND close_reason = "
                        "'interview'", (company_id,)).fetchone() is not None


def _known(record, kept: list, s: sig.Signal, mail_at: str) -> bool:
    """The message says nothing new: its day is a kept call's or his record's first call, or it has no date while a
    kept call or a recorded first call is on or after the mail. Mail from before his record was written is covered by
    the record: he wrote it knowing that mail, so the backfill never raises a call he already settled."""
    if record is not None and mail_at <= record.recorded_at:
        return True
    if s.call is not None:
        day = call_day(_stamp(s.call.at))
        return any(k["call_at"] and call_day(k["call_at"]) == day for k in kept) or \
            (record is not None and record.first_call_on == day)
    mail_day = call_day(mail_at)
    return any(k["call_at"] and k["call_at"] >= mail_at for k in kept) or \
        (record is not None and record.first_call_on is not None and record.first_call_on >= mail_day)


# ------------------------------------------------------------------------------------------------- observing


def observe(conn: sqlite3.Connection, account_id: int, meta: MessageMeta, *, own: bool, touch_id: int | None,
            now: str, apply: bool = True, actor: str = "sender", index: _Index | None = None) -> Outcome:
    """Read one message for a call. With `apply`, a call or a known message is written (the caller's transaction);
    without it nothing is written and the outcome says what would be."""
    key = f"{account_id}:{meta.gmail_message_id}"
    if conn.execute("SELECT 1 FROM interview_signal WHERE signal_key = ? UNION ALL SELECT 1 FROM call_change_signal "
                    "WHERE signal_key = ?", (key, key)).fetchone():
        return Outcome("seen")
    ix = index
    ch = change_signals.detect_change(meta, own=own)
    if ch is not None:
        from outreach.interviews import changes
        ix = ix or _Index(conn, now)
        got = changes.observe_change(conn, account_id, meta, ch, key=key, touch_id=touch_id, now=now, apply=apply,
                                     actor=actor, ix=ix)
        if got is not None:
            return got
    s = sig.detect(meta, own=own)
    mail_at = _stamp(datetime.fromtimestamp(meta.internal_ms / 1000, tz=timezone.utc))
    subject = (meta.subject or "")[:300]
    if s is None:
        return Outcome("none")
    ix = ix or _Index(conn, now)
    m = match_company(conn, s, touch_id=touch_id, now=now, subject=meta.subject or "", index=ix)
    if m.company_id is None:
        return Outcome("refused", s, m, mail_at=mail_at, subject=subject)
    company = ix.names.get(m.company_id, "")
    record = read_records(conn, ix.survivor).get(m.company_id)
    kept = _calls(conn, ix, m.company_id, "kept")
    waiting = _calls(conn, ix, m.company_id, "new")
    call_at = _stamp(s.call.at) if s.call else None
    if _known(record, kept, s, mail_at):
        result, call_id = "known", None
    elif waiting:
        result, call_id = "updated", waiting[0]["call_id"]
    else:
        result, call_id = "new", None
    out = Outcome(result, s, m, company, call_id, mail_at, subject)
    if not apply:
        return out
    if result == "new":
        # A record still on its first call with no date (a first call cancelled, or never dated) is not past it.
        had_first = (record is not None and (record.stage != "first_call" or record.first_call_on is not None)) or \
            any(k["call_at"] for k in kept) or _closed_interview(ix, conn, m.company_id)
        stage = "past_first_call" if had_first else "first_call"
        channel = _channel(conn, ix, m.company_id, s, touch_id, record)
        call_id = conn.execute(
            "INSERT INTO interview_call(company_id, call_at, minutes, channel, stage, signal, found_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (m.company_id, call_at, s.call.minutes if s.call else None, channel, stage, s.kind, now)).lastrowid
        append_event(conn, entity="company", entity_id=m.company_id, company_id=m.company_id, kind="call_found",
                     actor=actor, at=now, idempotency_key=f"call-found:{call_id}",
                     detail={"call_id": call_id, "signal": s.kind, "call_at": call_at, "matched_by": m.matched_by,
                             "text": f"New call read from mail: {describe_time(call_at)}"})
        out = Outcome(result, s, m, company, call_id, mail_at, subject)
    elif result == "updated" and call_at is not None:
        newest = conn.execute("SELECT max(mail_at) FROM interview_signal WHERE call_id = ? AND call_at IS NOT NULL",
                              (call_id,)).fetchone()[0]
        if newest is None or mail_at >= newest:
            conn.execute("UPDATE interview_call SET call_at = ?, minutes = ?, signal = ?, revision = revision + 1 "
                         "WHERE call_id = ?", (call_at, s.call.minutes, s.kind, call_id))
    conn.execute("INSERT INTO interview_signal(signal_key, account_id, company_id, call_id, kind, matched_by, domain, "
                 "subject, mail_at, call_at, found_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (key, account_id, m.company_id, call_id, s.kind, m.matched_by, s.domain, subject, mail_at, call_at,
                  now))
    return out


def observe_all(conn: sqlite3.Connection, account_id: int, metas, *, own: bool, now: str, apply: bool = True,
                actor: str = "sender") -> list[Outcome]:
    """`observe` each message, oldest first, each tied to its thread the way the mail readers tie it: the account's
    own thread, else reply headers naming one of Knock's emails, else (his own mail) the one person he wrote to."""
    from outreach.sending.inbound import match_by_reply_headers, tracked_message_ids, tracked_threads
    from outreach.sending.own_mail import match_own
    threads = tracked_threads(conn, account_id)
    ours = None
    ix = _Index(conn, now)
    out = []
    for meta in sorted(metas, key=lambda m: m.internal_ms):
        if own:
            mo = match_own(conn, account_id, meta)
            if mo.knock:
                continue
            touch_id = mo.touch_id
        else:
            touch_id = threads.get(meta.thread_id) if meta.thread_id else None
            if touch_id is None and (meta.headers.get("in-reply-to") or meta.headers.get("references")):
                ours = ours if ours is not None else tracked_message_ids(conn)
                touch_id = match_by_reply_headers(meta, ours)
        out.append(observe(conn, account_id, meta, own=own, touch_id=touch_id, now=now, apply=apply, actor=actor,
                           index=ix))
    return out


# ------------------------------------------------------------------------------------------------- his clicks


def _row(conn: sqlite3.Connection, call_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM interview_call WHERE call_id = ?", (call_id,)).fetchone()
    if row is None:
        raise CallError("not_found", f"There is no call {call_id}.")
    return row


def _decide(conn: sqlite3.Connection, call_id: int, revision: int, status: str, now: str) -> sqlite3.Row:
    row = _row(conn, call_id)
    if row["status"] != "new":
        raise CallError("conflict", f"That call was already {'kept' if row['status'] == 'kept' else 'put away'}.")
    if row["revision"] != revision:
        raise CallError("conflict", "That call changed since Today loaded it. Reload Today and choose again.")
    conn.execute("UPDATE interview_call SET status = ?, decided_at = ?, revision = revision + 1 WHERE call_id = ? "
                 "AND revision = ?", (status, now, call_id, revision))
    return row


def keep(conn: sqlite3.Connection, call_id: int, revision: int, *, now: str) -> None:
    """His Keep: the call joins his interview record (a new record, or a first call stage moved past the first call,
    or a first call date filled in). Runs in the caller's transaction."""
    row = _decide(conn, call_id, revision, "kept", now)
    survivor = survivor_map(conn)
    company_id = survivor(row["company_id"])
    record = read_records(conn, survivor).get(company_id)
    day = call_day(row["call_at"]) if row["call_at"] else None
    source = f"Knock read it from his mail: {SIGNAL_WORDS[row['signal']]}"
    if record is None:
        first = day if row["stage"] == "first_call" else None
        conn.execute("INSERT INTO interview_record(company_id, channel, stage, outcome, source, first_call_on, "
                     "recorded_at) VALUES (?, ?, ?, '', ?, ?, ?)",
                     (company_id, row["channel"], row["stage"], source, first, now))
        revision, changed = 1, {"channel": row["channel"], "stage": row["stage"], "first_call_on": first}
    else:
        stage = record.stage
        if stage == "first_call" and row["stage"] == "past_first_call" and \
                (record.first_call_on is None or day is None or day > record.first_call_on):
            stage = "past_first_call"
        first = record.first_call_on or (day if row["stage"] == "first_call" else None)
        revision = record.revision + 1
        conn.execute("UPDATE interview_record SET stage = ?, first_call_on = ?, recorded_at = ?, revision = ? "
                     "WHERE company_id = ? AND revision = ?",
                     (stage, first, now, revision, record.company_id, record.revision))
        company_id = record.company_id
        changed = {"channel": record.channel, "stage": stage, "first_call_on": first}
    append_event(conn, entity="company", entity_id=company_id, company_id=company_id, kind="interview_recorded",
                 actor="owner", at=now, idempotency_key=f"interview-record:{company_id}:{revision}:call{call_id}",
                 detail={**changed, "source": source, "call_id": call_id, "revision": revision,
                         "text": f"Call kept: {CHANNELS[changed['channel']].lower()}, "
                                 f"{STAGES[changed['stage']].lower()}"})


def dismiss(conn: sqlite3.Connection, call_id: int, revision: int, *, now: str) -> None:
    """His Not a call: the call is put away and never raised again for those messages."""
    row = _decide(conn, call_id, revision, "dismissed", now)
    append_event(conn, entity="company", entity_id=row["company_id"], company_id=row["company_id"],
                 kind="call_dismissed", actor="owner", at=now, idempotency_key=f"call-dismissed:{call_id}",
                 detail={"call_id": call_id, "text": "Not a call"})
