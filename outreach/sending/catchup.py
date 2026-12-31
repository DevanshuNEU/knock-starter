"""The catch-up of his own sent mail from a date (#351, knock-link plan Task 2.4): a preview, read only.

`catch_up` reads every account's Sent from `since` with its own client (Gmail in one read, the school account's Sent
Items in 3-day slices, one after another until the reads reach now), with no store access and no transaction open,
then ties each email to a thread (`own_mail.match_own`) and says what it would be (`own_mail.own_status`). With
`apply=False` it never writes: it runs on a read-only store as well as any other. With `apply=True` (Phase 3, #354:
`catchup --since DAY --apply`) it records each email with the live read's own rules (`own_mail.match_own` and
`own_mail.record_own`), each in its own short `BEGIN IMMEDIATE`, so the sender's tick is never held for long. Mail
already recorded (by the live read or an earlier run) is skipped before it is read, and `own_sent` keeps one row per
email, so a second run changes nothing. A busy store stops the apply with what was saved kept; the same command
finishes it.

The report has four groups: replies he already answered (company, account, his last send, their last reply), mail
to people Knock knows (by company), mail to people Knock does not know (recipient domain, a guessed company, the
date; the full address only for the terminal), and mail whose recipients name more than one person (ambiguous).
"""
from __future__ import annotations

import os
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from outreach.sending import accounts, own_mail
from outreach.sending.config import SendConfig, load_config
from outreach.sending.mail import MessageMeta
from outreach.store.atomic import is_busy
from outreach.store.db import INSTALL_COMMAND, StoreError, guard, normalise, transaction
from outreach.store.migrate import latest_version
from outreach.store.timefmt import ISO_FMT

__all__ = ["Answered", "Unknown", "CatchUpReport", "catch_up", "open_read_only", "report_lines", "MAX_SLICES"]

# The most Sent Items slices one catch-up reads per Mail.app account (3 days each: a year and a half).
MAX_SLICES = 200
# A Mail.app read that does not move its cursor this many times in a row stops the catch-up for that account.
MAX_STALLS = 5


@dataclass(frozen=True)
class Answered:
    company: str
    account: str
    his_last_send: str
    their_last_reply: str


@dataclass(frozen=True)
class Unknown:
    domain: str
    company: str | None  # a guess from the domain, or None
    sent_at: str
    address: str  # for the terminal only; never logged or stored by the preview


@dataclass
class CatchUpReport:
    since: str
    answered: list[Answered] = field(default_factory=list)
    known_person: dict[str, int] = field(default_factory=dict)  # company to emails
    unknown: list[Unknown] = field(default_factory=list)
    ambiguous: list[Unknown] = field(default_factory=list)
    knock_sends: int = 0
    read: dict[str, int] = field(default_factory=dict)  # account label to emails read
    errors: dict[str, str] = field(default_factory=dict)  # account label (or "the store") to why it stopped
    applied: bool = False
    saved: int = 0  # emails newly recorded by an apply


def open_read_only(path: str) -> sqlite3.Connection:
    """The store, read only (`mode=ro`, `query_only`): the preview can write nothing. The live store opens only from
    the live checkout (`guard`), and a store without migration 0024 is refused with the install command."""
    target = normalise(path)
    guard(target)
    if not os.path.exists(target):
        raise StoreError(f"no store at {target}; run: {INSTALL_COMMAND}")
    conn = sqlite3.connect(Path(target).as_uri() + "?mode=ro", uri=True, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        have, want = conn.execute("PRAGMA user_version").fetchone()[0], latest_version()
        if have != want:
            raise StoreError(f"store at {target} is at version {have}, code needs {want}; run: {INSTALL_COMMAND}")
    except BaseException:
        conn.close()
        raise
    return conn


def _label(row: accounts.AccountRow) -> str:
    return "the school account" if row.cfg.kind == "mailapp" else f"Gmail account {row.account_id}"


def _day(iso: str) -> str:
    at = datetime.strptime(iso, ISO_FMT)
    return f"{at:%b} {at.day}"


def _read_account(client, row: accounts.AccountRow, known: set[str], since: datetime,
                  now: datetime) -> tuple[list[MessageMeta], str]:
    """Every email in the account's Sent from `since`, and why the read stopped early ('' when it reached now)."""
    metas: list[MessageMeta] = []
    read = own_mail.read_own_sent(client, row.account_id, "", known, now=now, since=since)
    if not hasattr(client, "sent_history"):
        return list(read.metas), read.error
    stalls, last = 0, None
    for _ in range(MAX_SLICES):
        if read.error:
            return metas, read.error
        for meta in read.metas:
            if meta.gmail_message_id not in known:
                known.add(meta.gmail_message_id)
                metas.append(meta)
        if read.complete:
            return metas, ""
        moved = read.cursor != last or bool(read.metas)
        stalls = 0 if moved else stalls + 1
        if stalls >= MAX_STALLS:
            return metas, "Mail.app kept stopping before the read moved on"
        last = read.cursor
        read = own_mail.read_own_sent(client, row.account_id, read.cursor or "", known, now=now)
    return metas, f"stopped after {MAX_SLICES} slices"


def _company_name(conn: sqlite3.Connection, company_id: int | None) -> str:
    seen: set[int] = set()
    while company_id is not None and company_id not in seen:
        seen.add(company_id)
        row = conn.execute("SELECT name, merged_into FROM company WHERE company_id = ?", (company_id,)).fetchone()
        if row is None:
            return ""
        if row[1] is None:
            return row[0]
        company_id = row[1]
    return ""


def _guess_company(conn: sqlite3.Connection, domain: str) -> str | None:
    """The company a recipient domain points at: a domain fact Knock holds, else a person at that domain."""
    if not domain:
        return None
    row = conn.execute("SELECT company_id FROM evidence WHERE fact = 'domain' AND value = ? AND confidence <> 'guess' "
                       "ORDER BY company_id LIMIT 1", (domain,)).fetchone()
    if row is None:
        row = conn.execute("SELECT company_id FROM person WHERE email LIKE ? ORDER BY person_id LIMIT 1",
                           (f"%@{domain}",)).fetchone()
    return (_company_name(conn, row[0]) or None) if row is not None else None


def _company_of_touch(conn: sqlite3.Connection, touch_id: int | None, person_id: int | None) -> str:
    if touch_id is not None:
        row = conn.execute("SELECT p.company_id FROM touch t JOIN person p ON p.person_id = t.person_id "
                           "WHERE t.touch_id = ?", (touch_id,)).fetchone()
    else:
        row = conn.execute("SELECT company_id FROM person WHERE person_id = ?", (person_id,)).fetchone()
    return _company_name(conn, row[0]) if row is not None else ""


def catch_up(conn: sqlite3.Connection, clients: Mapping[str, object], since: str, now: str, *, apply: bool,
             cfg: SendConfig | None = None) -> CatchUpReport:
    """Read every account's Sent from `since` (a date, New York or UTC alike: the day's start in UTC) and report what
    each email he sent is. Mailboxes are read first, with no transaction open. `apply=False` writes nothing (the store
    may be read only); `apply=True` records each email (`own_mail.record_own`), one short transaction per email."""
    if conn.in_transaction:
        raise RuntimeError("catch_up reads the mailboxes, so it runs with no transaction open")
    cfg = cfg or load_config()
    start = datetime.fromisoformat(since).replace(tzinfo=timezone.utc) if len(since) == 10 else \
        datetime.fromisoformat(since).astimezone(timezone.utc)
    moment = datetime.strptime(now, ISO_FMT).replace(tzinfo=timezone.utc)
    report = CatchUpReport(since=start.strftime("%Y-%m-%d"))
    by_address = {a.lower(): c for a, c in clients.items()}
    found: list[tuple[accounts.AccountRow, MessageMeta]] = []
    for address, row in accounts.in_play(conn, cfg).items():
        client = by_address.get(address.lower())
        if client is None:
            report.errors[_label(row)] = "no sign-in on this computer, so it was not read"
            continue
        metas, error = _read_account(client, row, own_mail.known_sent_ids(conn, row.account_id), start, moment)
        report.read[_label(row)] = len(metas)
        if error:
            report.errors[_label(row)] = error
        found.extend((row, meta) for meta in metas)
    found.sort(key=lambda pair: pair[1].internal_ms)
    answered: dict[int, tuple[str, str]] = {}  # touch to (account label, his last send)
    for row, meta in found:
        m = own_mail.match_own(conn, row.account_id, meta)
        status = own_mail.own_status(conn, m, meta)
        sent_at = datetime.fromtimestamp(meta.internal_ms / 1000, tz=timezone.utc).strftime(ISO_FMT)
        if status == "knock":
            report.knock_sends += 1
        elif status == "answered":
            answered[m.touch_id] = (_label(row), max(sent_at, answered.get(m.touch_id, ("", ""))[1]))
        elif status == "known_person":
            company = _company_of_touch(conn, m.touch_id, m.person_id) or "a company Knock knows"
            report.known_person[company] = report.known_person.get(company, 0) + 1
        else:
            address = (own_mail.recipients(meta.to_addr) or [meta.to_addr or ""])[0]
            domain = address.rpartition("@")[2]
            entry = Unknown(domain=domain, company=_guess_company(conn, domain), sent_at=sent_at, address=address)
            (report.ambiguous if m.ambiguous else report.unknown).append(entry)
    for touch_id, (label, last) in answered.items():
        latest = conn.execute(f"SELECT {own_mail.LATEST_REPLY_SQL} FROM touch t WHERE t.touch_id = ?",
                              (touch_id,)).fetchone()[0]
        report.answered.append(Answered(company=_company_of_touch(conn, touch_id, None), account=label,
                                        his_last_send=last, their_last_reply=latest))
    report.answered.sort(key=lambda a: a.his_last_send, reverse=True)
    if apply:
        _apply(conn, found, now, report)
    return report


BUSY_NOTE = "busy with another job, so the rest was not saved; run the same command again (nothing is saved twice)"


def _own_count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT count(*) FROM own_sent").fetchone()[0]


def _apply(conn: sqlite3.Connection, found: list[tuple[accounts.AccountRow, MessageMeta]], now: str,
           report: CatchUpReport) -> None:
    """Record each email in its own short transaction, matched inside it (the live read may have moved the store
    since the preview pass). A busy store stops here: what was saved stays, and the next run picks up the rest."""
    before = _own_count(conn)
    for row, meta in found:
        try:
            with transaction(conn):
                own_mail.record_own(conn, row.account_id, meta, own_mail.match_own(conn, row.account_id, meta), now)
        except sqlite3.OperationalError as err:
            if not is_busy(err):
                raise
            report.errors["the store"] = BUSY_NOTE
            break
    report.saved = _own_count(conn) - before
    report.applied = True


def report_lines(report: CatchUpReport) -> list[str]:
    """The report in plain words, one line each, for the terminal."""
    lines = [f"Your own sent mail since {_day(report.since + 'T00:00:00Z')}, "
             f"{'saved' if report.applied else 'read only, nothing saved'}."]
    if report.applied:
        lines.append(f"  {report.saved} new email{'' if report.saved == 1 else 's'} saved")
    for label, n in report.read.items():
        lines.append(f"  {label}: {n} email{'' if n == 1 else 's'} read")
    for label, why in report.errors.items():
        lines.append(f"  {label}: not fully read ({why})")
    lines.append(f"Replies you already answered: {len(report.answered)}")
    for a in report.answered:
        lines.append(f"  {a.company}: they wrote {_day(a.their_last_reply)}, you answered {_day(a.his_last_send)} "
                     f"from {a.account}")
    known = sum(report.known_person.values())
    lines.append(f"Emails to people Knock knows (no reply waiting): {known}")
    for company, n in sorted(report.known_person.items()):
        lines.append(f"  {company}: {n}")
    lines.append(f"Emails to people Knock does not know: {len(report.unknown)}")
    by_company: dict[str, list[Unknown]] = {}
    for u in report.unknown:
        by_company.setdefault(u.company or f"no company in Knock ({u.domain})", []).append(u)
    for company, rows in sorted(by_company.items()):
        lines.append(f"  {company}: {len(rows)} ({', '.join(sorted({u.address for u in rows}))})")
    if report.ambiguous:
        lines.append(f"Emails to more than one person Knock knows: {len(report.ambiguous)}")
        for u in report.ambiguous:
            lines.append(f"  {_day(u.sent_at)}: {u.address} and others")
    return lines
