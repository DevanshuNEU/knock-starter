"""One run of the alert reader: read the mailbox from where the last run stopped, store each alert, then retry the
jobs that were waiting for a board and decide any alert posting a ruleset change left undecided.

Where it reads (`job_alert_reader.read_through_at`): mail received up to that time is read. A run starts
`overlap_hours` before that time (Exchange files some mail in Mail.app late; the ids already read are skipped, so
nothing is stored twice) and reads on in slices of at most `slice_days`, each starting where the last ended, moving the
place to each slice's end once that slice was read whole. With no place yet, it starts `first_read_days` back. A run
reads up to `slices_per_run` slices, so a gap (Mail.app closed for days) catches up over a few runs: nothing is
missed, late is fine (his rule of Dec 21).

An email that fails to store (a bug, a broken message) is kept as `unparsed`, so it shows as a count and never blocks
the read. Mail.app closed, or any other mailbox failure, stops the run with the place unmoved: the next run reads the
same slice. No request goes to any Workday host.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from outreach.jobalerts.config import AlertConfig
from outreach.jobalerts.ingest import decide_waiting, ingest_mail, retry_waiting
from outreach.jobalerts.mailbox import AlertMail, AlertPage
from outreach.jobalerts.parse import ParsedAlert, parse_alert
from outreach.sending.mail import GmailError
from outreach.store import atomic, describe_error
from outreach.store.timefmt import ISO_FMT

__all__ = ["Report", "run", "Mailbox"]


class Mailbox:  # the shape `run` reads (`mailbox.MailAppAlerts`, or a test's fake)
    address: str

    def read(self, start: datetime, end: datetime, done=(), **kw) -> AlertPage:  # pragma: no cover - a protocol
        raise NotImplementedError


@dataclass
class Report:
    mails: int = 0  # emails stored this run
    alerts: int = 0  # of them, alerts with jobs
    unparsed: int = 0
    jobs: int = 0
    new: int = 0
    known: int = 0
    waiting: int = 0
    found_boards: int = 0  # waiting jobs that found their board this run
    decided: int = 0  # alert postings decided after a ruleset change
    read_through_at: str | None = None
    error: str = ""
    notes: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        if self.error:
            head = f"Job alerts: the mailbox could not be read ({self.error}); the next run reads the same mail."
        else:
            head = (f"Job alerts: {self.mails} new emails, {self.alerts} with jobs, {self.unparsed} alerts Knock could "
                    f"not read; {self.jobs} jobs, {self.new} new postings, {self.known} already known, "
                    f"{self.waiting} waiting for a board.")
        return [head, *self.notes]


def _parse(ts: str) -> datetime:
    return datetime.strptime(ts, ISO_FMT).replace(tzinfo=timezone.utc)


def _fmt(at: datetime) -> str:
    return at.astimezone(timezone.utc).strftime(ISO_FMT)


def _state(conn: sqlite3.Connection, account: str) -> str | None:
    row = conn.execute("SELECT read_through_at FROM job_alert_reader WHERE account = ?", (account,)).fetchone()
    return row[0] if row else None


def _save_state(conn: sqlite3.Connection, account: str, now: str, *, read_through_at: str | None,
                error: str) -> None:
    with atomic(conn, "job_alert_reader"):
        conn.execute(
            "INSERT INTO job_alert_reader(account, read_through_at, last_run_at, last_ok_at, last_error) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(account) DO UPDATE SET "
            "read_through_at = coalesce(excluded.read_through_at, job_alert_reader.read_through_at), "
            "last_run_at = excluded.last_run_at, "
            "last_ok_at = coalesce(excluded.last_ok_at, job_alert_reader.last_ok_at), last_error = excluded.last_error",
            (account, read_through_at, now, None if error else now, error))


def _store(conn: sqlite3.Connection, account: str, mail: AlertMail, now: str, combiner, report: Report) -> None:
    try:
        parsed = parse_alert(mail.source, sender=mail.sender, subject=mail.subject)
    except Exception as e:  # a message the parser cannot take: kept and counted, never dropped
        parsed = ParsedAlert("unparsed", (), mail.sender, mail.subject)
        report.notes.append(f"  {mail.mail_id}: could not parse ({describe_error(e)})")
    try:
        got = ingest_mail(conn, account=account, mail_id=mail.mail_id, received_ms=mail.received_ms, parsed=parsed,
                          now=now, combiner=combiner)
    except Exception as e:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        report.notes.append(f"  {mail.mail_id}: could not store its jobs ({describe_error(e)}); kept as unparsed")
        got = ingest_mail(conn, account=account, mail_id=mail.mail_id, received_ms=mail.received_ms,
                          parsed=ParsedAlert("unparsed", (), parsed.sender, parsed.subject), now=now)
    if got.result == "seen":
        return
    report.mails += 1
    report.alerts += got.result == "parsed"
    report.unparsed += got.result == "unparsed"
    report.jobs += got.jobs
    report.new += got.new
    report.known += got.known
    report.waiting += got.waiting


def run(conn: sqlite3.Connection, box: Mailbox, cfg: AlertConfig, *, now_fn: Callable[[], str],
        combiner=None) -> Report:
    """One run (module docstring)."""
    report = Report()
    account = box.address
    now = now_fn()
    at = _parse(now)
    place = _state(conn, account)
    through = _parse(place) if place else at - timedelta(days=cfg.first_read_days)
    overlap, size = timedelta(hours=cfg.overlap_hours), timedelta(days=cfg.slice_days)
    start = through - overlap if place else through
    try:
        for _ in range(cfg.slices_per_run):
            end = min(at, start + size)
            done = [r[0] for r in conn.execute("SELECT mail_id FROM job_alert_mail WHERE account = ? "
                                               "AND received_at >= ?", (account, _fmt(start - timedelta(days=1))))]
            page = box.read(start, end, done)
            for mail in sorted(page.mails, key=lambda m: m.received_ms):
                _store(conn, account, mail, now_fn(), combiner, report)
            if page.more:
                break  # the rest of this slice waits for the next run; the place stays
            through = max(through, end)
            if end >= at:
                break
            start = end
    except GmailError as e:
        report.error = e.detail or e.kind
    except Exception as e:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        report.error = describe_error(e)
    if place is None or through > _parse(place):
        report.read_through_at = _fmt(through)
    _save_state(conn, account, now_fn(), read_through_at=report.read_through_at, error=report.error)
    report.found_boards = retry_waiting(conn, now_fn(), combiner)
    report.decided = decide_waiting(conn, combiner)
    return report
