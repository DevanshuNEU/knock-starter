"""The calls backfill (Dec 21): read the last days of every account's mail for calls, the way the sender's tick reads
new mail from now on (`calls.observe_all`), and say what it finds; `--apply` raises them on Today for his Keep.

Reading: a Mail.app account reads every mailbox but Sent Items, Drafts and Outbox (Deleted Items included) with its
`history` slices, then Sent Items with `sent_history`; a Gmail account lists its whole mailbox (Trash and Spam
included) with `all_since`, his own mail being the messages labelled SENT. Mailboxes are read with no transaction
open; the store is only read until `--apply`. Nothing here sends, moves or deletes mail. Since Dec 22 the same read
also lists calls the mail cancels or moves (`changes`), and a Gmail read is paced and waits out rate limits; one that
still stops part way keeps what it read and its place (`_Cursors`), and the next run goes on from there.
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from outreach.interviews import calls
from outreach.sending import accounts
from outreach.sending.mail import GmailError, HistoryExpired, MessageMeta, scrub
from outreach.store.db import transaction
from outreach.store.timefmt import ISO_FMT

__all__ = ["Batch", "Report", "read_accounts", "run", "report_lines"]

MAX_SLICES = 200
MAX_STALLS = 5


@dataclass(frozen=True)
class Batch:
    label: str  # the account's address
    account_id: int
    metas: tuple[MessageMeta, ...]
    own: bool
    resumed: bool = False  # read from where the last run stopped, so only what that run did not reach


@dataclass
class Report:
    found: list[tuple[str, calls.Outcome]] = field(default_factory=list)  # (account, outcome) for every call signal
    read: dict[str, int] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    applied: bool = False
    resumed: set[str] = field(default_factory=set)


def _mailapp_inbound(client, since: datetime) -> tuple[list[MessageMeta], str]:
    from outreach.sending.mailapp import HISTORY_OVERLAP
    cursor = (since + HISTORY_OVERLAP).strftime(ISO_FMT)
    got: dict[str, MessageMeta] = {}
    stalls, last = 0, None
    for _ in range(MAX_SLICES):
        try:
            page = client.history(cursor, skip_ids=frozenset(got_id[len("mailapp:"):] for got_id in got))
            for added in page.added:
                if added.gmail_message_id not in got:
                    got[added.gmail_message_id] = client.message(added.gmail_message_id)
        except (GmailError, HistoryExpired) as err:
            return list(got.values()), scrub(str(err))
        if not page.more:
            return list(got.values()), ""
        moved = page.history_id != last or bool(page.added)
        stalls = 0 if moved else stalls + 1
        if stalls >= MAX_STALLS:
            return list(got.values()), "Mail.app kept stopping before the read moved on"
        last = cursor = page.history_id or cursor
    return list(got.values()), f"stopped after {MAX_SLICES} slices"


def read_accounts(conn: sqlite3.Connection, clients: Mapping[str, object], cfg, since: datetime,
                  now: datetime, cursor_file: Path | None = None) -> tuple[list[Batch], dict[str, str]]:
    """Every account's mail from `since`, inbound and his own, with the clients the sender uses. Run it with no
    transaction open. A Gmail read is paced under the per-user quota and waits out rate limits for up to
    `GMAIL_WAIT` seconds; one that still stops part way keeps what it read, saves where it stopped in `cursor_file`
    and says so, and the next run goes on from there (Dec 22: nothing gets missed, late is fine). The returned
    errors include that line, so the run still exits 1 until a read finishes; a batch read from a saved place says so
    (`resumed`)."""
    from outreach.sending.catchup import _read_account
    if conn.in_transaction:
        raise RuntimeError("the backfill reads the mailboxes, so it runs with no transaction open")
    batches: list[Batch] = []
    errors: dict[str, str] = {}
    went_on: list[str] = []
    cursors = _Cursors(cursor_file, now)
    by_address = {a.lower(): c for a, c in clients.items()}
    for address, row in accounts.in_play(conn, cfg).items():
        client = by_address.get(address.lower())
        if client is None:
            errors[address] = "no sign-in on this computer, so it was not read"
            continue
        if hasattr(client, "sent_history"):
            inbound, error = _mailapp_inbound(client, since)
            own, own_error = _read_account(client, row, set(), since, now)
            error = error or own_error
        else:
            every, error, resumed = _gmail_read(client, address, since, cursors)
            if resumed:
                went_on.append(address)
            inbound = [m for m in every if "SENT" not in m.labels]
            own = [m for m in every if "SENT" in m.labels]
        if error:
            errors[address] = error
        batches.append(Batch(address, row.account_id, tuple(inbound), False))
        batches.append(Batch(address, row.account_id, tuple(own), True))
    cursors.save()
    return [Batch(b.label, b.account_id, b.metas, b.own, b.label in went_on) for b in batches], errors


GMAIL_WAIT = 900.0  # seconds a Gmail account's read may wait on rate limits in one run
CURSOR_DAYS = 2  # a saved place older than this is read from the top again (Gmail's page tokens do not last)


class _Cursors:
    """Where each Gmail account's last read stopped: `{address: {"page_token", "done", "after_ms", "saved_at"}}` in
    one small JSON file next to the store (one file per mode, so a dry run never moves an --apply run's place)."""

    def __init__(self, path: Path | None, now: datetime):
        self.path, self.now = path, now
        self.data: dict = {}
        if path is not None and path.exists():
            try:
                self.data = json.loads(path.read_text())
            except (OSError, ValueError):
                self.data = {}
        self.changed = False

    def get(self, address: str) -> dict | None:
        held = self.data.get(address.lower())
        if not isinstance(held, dict):
            return None
        try:
            saved = datetime.strptime(held["saved_at"], ISO_FMT).replace(tzinfo=timezone.utc)
        except (KeyError, TypeError, ValueError):
            return None
        return held if (self.now - saved).days < CURSOR_DAYS else None

    def put(self, address: str, resume: dict | None) -> None:
        if resume is None:
            self.changed |= self.data.pop(address.lower(), None) is not None
        else:
            self.data[address.lower()] = {**resume, "saved_at": self.now.strftime(ISO_FMT)}
            self.changed = True

    def save(self) -> None:
        if self.path is None or not self.changed:
            return
        if self.data:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, sort_keys=True))
            tmp.replace(self.path)
        else:
            self.path.unlink(missing_ok=True)


def _gmail_read(client, address: str, since: datetime, cursors: _Cursors) -> tuple[list[MessageMeta], str, bool]:
    """(messages, error, resumed) for one Gmail account, from its saved place when the last run stopped part way (a
    saved place Gmail refuses is read from the top). A read that stops part way keeps what it read, saves its place
    and says so in the error."""
    from outreach.sending.gmail import ReadStopped
    if hasattr(client, "wait_budget"):
        client.wait_budget = max(client.wait_budget, GMAIL_WAIT)
    held = cursors.get(address)
    resume = {"page_token": held.get("page_token"), "done": list(held.get("done", []))} if held else None
    since_ms = int(since.timestamp() * 1000)
    try:
        try:
            every = client.all_since(since_ms, resume=resume) if resume else client.all_since(since_ms)
        except GmailError as err:
            if resume is None or isinstance(err, ReadStopped) or err.kind != "bad_request":
                raise
            resume = None
            every = client.all_since(since_ms)
    except ReadStopped as err:
        same_page = resume is not None and err.resume["page_token"] == resume["page_token"]
        cursors.put(address, {"page_token": err.resume["page_token"],
                              "done": (resume["done"] if same_page else []) + err.resume["done"]})
        oldest = min((m.internal_ms for m in err.found), default=None)
        back = "" if oldest is None else " back to " + _day(datetime.fromtimestamp(oldest / 1000, timezone.utc)
                                                            .strftime(ISO_FMT))
        return list(err.found), (f"stopped after {len(err.found)} messages{back} ({scrub(str(err))}); what it read "
                                 "is listed, and the next run goes on from where it stopped"), resume is not None
    except GmailError as err:
        return [], scrub(str(err)), False
    cursors.put(address, None)
    return every, "", resume is not None


def run(conn: sqlite3.Connection, batches: list[Batch], now: str, *, apply: bool) -> Report:
    """Read each batch for calls. Without `apply` nothing is written (the store may be read only); with it each
    account's inbound and own mail are written in one short transaction each, so a second run raises nothing again."""
    report = Report(applied=apply)
    for b in batches:
        report.read[b.label] = report.read.get(b.label, 0) + len(b.metas)
        if b.resumed:
            report.resumed.add(b.label)
        if apply:
            with transaction(conn):
                outcomes = calls.observe_all(conn, b.account_id, b.metas, own=b.own, now=now, actor="system")
        else:
            outcomes = calls.observe_all(conn, b.account_id, b.metas, own=b.own, now=now, apply=False)
        report.found += [(b.label, o) for o in outcomes if o.signal is not None or o.change is not None]
    report.found.sort(key=lambda pair: pair[1].mail_at)
    return report


_RESULT = {"new": "new call", "updated": "same call, newer date", "known": "already recorded",
           "refused": "not matched", "seen": "read before"}


def _day(at: str) -> str:
    moment = datetime.strptime(at, ISO_FMT).replace(tzinfo=timezone.utc).astimezone(calls.sig.NY)
    return f"{moment:%b} {moment.day}"


def report_lines(report: Report) -> list[str]:
    lines = [f"Read {n} messages on {label}"
             + (", going on from where the last run stopped." if label in report.resumed else ".")
             for label, n in report.read.items()]
    lines += [f"Could not finish {label}: {why}." for label, why in report.errors.items()]
    if not report.found:
        return lines + ["No call found in the mail."]
    for label, o in report.found:
        if o.change is not None:
            lines.append(_change_line(o))
            continue
        who = o.company or f"no company ({o.match.matched_by})"
        when = calls.describe_time(o.signal.call and o.signal.call.at.strftime(ISO_FMT))
        lines.append(f"{_day(o.mail_at)}: {who}, call {when}, from {calls.SIGNAL_WORDS[o.signal.kind]} "
                     f"[{_RESULT.get(o.result, o.result)}]")
    raised = {o.match.company_id for _, o in report.found if o.result in ("new", "updated") and o.change is None}
    moved = {o.match.company_id for _, o in report.found if o.result in ("new", "updated") and o.change is not None}
    new, changed = len(raised), len(moved)
    lines.append(f"{'Raised' if report.applied else 'Would raise'} {new} {'call' if new == 1 else 'calls'} and "
                 f"{changed} {'change' if changed == 1 else 'changes'} to a call on Today, one each per company. "
                 + ("" if report.applied else "Dry run, nothing saved. Run again with --apply to raise them."))
    return lines


def _change_line(o: calls.Outcome) -> str:
    """One cancel or move: '<mail day>: Acme, call Tue Dec 22 cancelled, from their reply [new change]'."""
    from outreach.interviews import changes
    if o.match.company_id is not None:
        who = o.company
    else:
        who = f"{o.company} ({o.match.matched_by})" if o.company else f"no company ({o.match.matched_by})"
    kind = o.change_kind or o.change.kind
    if o.result == "refused":
        what = f"a {'cancel' if kind == 'cancel' else 'move'} refused"
    elif kind == "cancel":
        what = f"call {changes.describe_day(o.old_on)} cancelled"
    elif o.new_at:
        what = f"call {changes.describe_day(o.old_on)} moved to {calls.describe_time(o.new_at)}"
    else:
        what = f"call {changes.describe_day(o.old_on)} moved, no new time yet"
    result = {"new": "new change", "updated": "same change, newer mail", "known": "nothing new",
              "refused": "not matched"}.get(o.result, o.result)
    return f"{_day(o.mail_at)}: {who}, {what}, from {changes.SOURCE_WORDS[o.change.source]} [{result}]"
