"""His own sent mail, on every account (#351, knock-link plan Phase 2).

Knock's inbound read drops his own messages (`classify` kind `ours`, forgotten after 30 days) and the school account's
read skips Sent Items, so nothing in the store said "he answered this reply". This module reads each account's Sent
for the mail he sends himself and ties each email to a thread:

- `read_own_sent` reads one account's Sent with its own client, no store access: Gmail lists the SENT label from its
  cursor less a day (`GmailClient.sent_since`), Mail.app reads Sent Items on its own cursor in slices
  (`MailAppClient.sent_history`). A failure keeps the cursor and is never "no mail".
- `match_own` (read only) names what an email answers: the account's own thread, the reply headers naming one of
  Knock's Message-IDs, an In-Reply-To naming a reply Knock stored (the school account stores a reply under its
  Message-ID), or the recipient's address on a person Knock knows. Knock's own sends are never his mail: Gmail's carry
  the sender's marker (`X-Outreach-Id`), and the school account's match by the id stored when Knock found the copy in
  Sent Items, or, before it is found, by recipient and subject (never imported history, never a send already found).
- `own_status` (read only) and `record_own` (writes): an email he sent after the thread's latest reply answers it
  (`touch.answered_at` and event `answered`). Answering changes neither the reply kind nor the company's hold.

The one rule for a reply waiting is here (`LATEST_REPLY_SQL`, `WAITING_SQL`), and every count of waiting replies reads
it: a touch replied and unsorted whose `answered_at` is empty or older than its latest reply. A reply after his answer
waits again.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import getaddresses

from outreach.sending.inbound import match_by_reply_headers, tracked_message_ids, tracked_threads
from outreach.sending.mail import GmailError, HistoryExpired, MessageMeta, normalise_message_id, scrub
from outreach.sending.mailapp import ID_PREFIX as MAILAPP_PREFIX
from outreach.sending.proof import SETTLED_SQL
from outreach.store.atomic import atomic
from outreach.store.timefmt import ISO_FMT
from outreach.store.writes import append_event

__all__ = ["LATEST_REPLY_SQL", "ANSWERED_SQL", "WAITING_SQL", "GMAIL_OVERLAP", "FIRST_READ", "OwnMatch", "OwnRead",
           "recipients", "known_sent_ids", "sent_cursor", "read_due", "read_own_sent", "match_own", "own_status",
           "record_own", "apply_own_read"]

# The latest reply of touch `t`: its newest stored human reply, or its replied time (an imported reply has no row).
LATEST_REPLY_SQL = ("max(coalesce((SELECT max(im.received_at) FROM inbound_message im WHERE im.touch_id = t.touch_id "
                    "AND im.kind = 'human'), t.replied_at), coalesce(t.replied_at, ''))")
# Touch `t` was answered after its latest reply.
ANSWERED_SQL = f"(t.answered_at IS NOT NULL AND t.answered_at >= {LATEST_REPLY_SQL})"
# Touch `t` holds a reply waiting for him: replied, unsorted, not answered since the person last wrote.
OPENABLE_SQL = ("EXISTS (SELECT 1 FROM message m WHERE m.touch_id=t.touch_id AND m.state <> 'planned') "
                "AND EXISTS (SELECT 1 FROM inbound_message i WHERE i.touch_id=t.touch_id AND i.kind='human' "
                "AND i.received_at >= t.replied_at)")
WAITING_SQL = (f"(t.state = 'replied' AND t.reply_kind = 'unsorted' AND NOT {ANSWERED_SQL} "
               f"AND {OPENABLE_SQL})")

# Gmail's Sent read starts this long before its cursor, so the listing order is safe to stop on.
GMAIL_OVERLAP = timedelta(days=1)
# With no cursor yet, a Sent read starts this far back (later history is the catch-up's).
FIRST_READ = timedelta(days=3)


def _stamp(at: datetime) -> str:
    return at.astimezone(timezone.utc).strftime(ISO_FMT)


def _sent_at(meta: MessageMeta) -> str:
    return datetime.fromtimestamp(meta.internal_ms / 1000, tz=timezone.utc).strftime(ISO_FMT)


def recipients(text: str) -> list[str]:
    return [addr.strip().lower() for _, addr in getaddresses([text or ""]) if "@" in addr]


# -- reading ---------------------------------------------------------------------------------------------------

def _on_account(account_id: int) -> tuple[str, tuple]:
    return "COALESCE(t.account_id, 1) = ?", (account_id,)


def known_sent_ids(conn: sqlite3.Connection, account_id: int) -> set[str]:
    """The message ids (Gmail ids, or `mailapp:<Message-ID>`) of the account's Sent already handled: Knock's own sends
    from it and his mail already recorded. A store one migration behind (no `own_sent`) has none recorded."""
    where, args = _on_account(account_id)
    found = {row[0] for row in conn.execute(
        "SELECT m.gmail_message_id FROM message m JOIN touch t ON t.touch_id = m.touch_id "
        f"WHERE m.gmail_message_id IS NOT NULL AND m.gmail_message_id <> '' AND {where}", args)}
    try:
        found.update(row[0] for row in conn.execute("SELECT msg_id FROM own_sent WHERE account_id = ?",
                                                    (account_id,)))
    except sqlite3.OperationalError:
        pass
    return found


def sent_cursor(conn: sqlite3.Connection, account_id: int) -> str:
    try:
        row = conn.execute("SELECT sent_cursor FROM sender_account WHERE account_id = ?", (account_id,)).fetchone()
    except sqlite3.OperationalError:
        return ""
    return (row[0] or "") if row is not None else ""


def _cursor_time(cursor: str) -> datetime | None:
    """The time a Sent cursor names (a UTC time, Mail.app's with its `|slice=...` parts), or None."""
    text = (cursor or "").split("|")[0]
    try:
        at = datetime.fromisoformat(text)
    except ValueError:
        return None
    return at if at.tzinfo is not None else at.replace(tzinfo=timezone.utc)


def read_due(cursor: str, now: datetime, every_s: int) -> bool:
    """A Sent read is due when there is no cursor, or its time is at least `every_s` seconds old. A Mail.app read
    behind now keeps a cursor in the past, so it reads on each tick until it is caught up."""
    at = _cursor_time(cursor)
    return at is None or (now - at).total_seconds() >= every_s


@dataclass(frozen=True)
class OwnRead:
    """One account's Sent read: the messages read, the cursor to move to (None keeps it) and whether the read
    reached now. `error` is the one-line reason a read failed (nothing read, the cursor kept)."""
    account_id: int
    metas: tuple[MessageMeta, ...]
    cursor: str | None
    complete: bool
    error: str = ""


def read_own_sent(client, account_id: int, cursor: str, known: Collection[str], *, now: datetime,
                  since: datetime | None = None) -> OwnRead:
    """Read the account's Sent with its own client, no store access (run it with no transaction open). Gmail:
    `sent_since` from the cursor less `GMAIL_OVERLAP` (or `since`, or `FIRST_READ` back), skipping `known`; the new
    cursor is now. Mail.app: one `sent_history` slice from the cursor (`since` gives its start; none reads the last
    3 days), skipping `known`'s Message-IDs; the new cursor is the page's. Any GmailError: nothing read, cursor kept."""
    try:
        if hasattr(client, "sent_history"):
            if since is not None and not cursor:
                from outreach.sending.mailapp import HISTORY_OVERLAP
                cursor = _stamp(since + HISTORY_OVERLAP)
            skip = {normalise_message_id(k[len(MAILAPP_PREFIX):]) for k in known if k.startswith(MAILAPP_PREFIX)}
            page = client.sent_history(cursor or None, skip)
            metas = tuple(client.message(a.gmail_message_id) for a in page.added)
            return OwnRead(account_id, metas, page.history_id or None, not page.more)
        start = _cursor_time(cursor)
        after = since if since is not None else (start - GMAIL_OVERLAP if start is not None else now - FIRST_READ)
        metas = tuple(client.sent_since(int(after.timestamp() * 1000), set(known)))
        return OwnRead(account_id, metas, _stamp(now), True)
    except (GmailError, HistoryExpired) as err:
        return OwnRead(account_id, (), None, False, scrub(str(err)))


# -- matching --------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class OwnMatch:
    """What one email he sent is tied to. `match` is how (`thread`, `headers`, `in_reply_to`, `address`, `none`).
    `knock`: it is Knock's own send, never his mail. `ambiguous`: its recipients name more than one person."""
    touch_id: int | None
    person_id: int | None
    match: str
    knock: bool = False
    ambiguous: bool = False


def _person_of(conn: sqlite3.Connection, touch_id: int) -> int | None:
    row = conn.execute("SELECT person_id FROM touch WHERE touch_id = ?", (touch_id,)).fetchone()
    return row[0] if row is not None else None


def _is_knock(conn: sqlite3.Connection, meta: MessageMeta) -> bool:
    """Knock's own send: the sender's marker (Gmail keeps it), its id on a message Knock sent, or (the school account
    cannot carry the marker) a recipient and subject equal to a send of Knock's whose copy is not found yet (no id
    stored). A send with its id stored is Knock's by that id only, so his own answer in the same thread (a reply keeps
    the subject of Knock's follow-up) is never taken for it. Imported history is never Knock's send: a touch he added
    from his own sent mail (`own_people`) holds his first email as an imported `sent` message with no id, and his
    later mail to that person in that thread has its subject and address (Dec 21). A send he settled in the Outbox can
    have more than one copy in Sent: every copy from within an hour of it is Knock's."""
    if (meta.headers.get("x-outreach-id") or "").strip():
        return True
    if conn.execute("SELECT 1 FROM message WHERE gmail_message_id = ? LIMIT 1",
                    (meta.gmail_message_id,)).fetchone():
        return True
    for address in recipients(meta.to_addr):
        if conn.execute(
                "SELECT 1 FROM message m JOIN touch t ON t.touch_id = m.touch_id JOIN person p ON p.person_id = "
                "t.person_id WHERE m.state IN ('sending', 'send_unknown', 'sent') AND t.origin = 'sender' "
                f"AND CASE WHEN {SETTLED_SQL} "
                "THEN abs(CAST(strftime('%s', coalesce(m.sent_at, m.claimed_at)) AS INTEGER) - ?) <= 3600 "
                "ELSE coalesce(m.gmail_message_id, '') = '' END "
                "AND m.subject = ? AND coalesce(m.approved_to, p.email) = ? LIMIT 1",
                (meta.internal_ms // 1000, meta.subject or "", address)).fetchone():
            return True
    return False


def _stored_reply_ids(conn: sqlite3.Connection) -> dict[str, int]:
    """Each stored reply's Message-ID to its touch, where the store knows it: the school account keeps a reply under
    `mailapp:<Message-ID>`. (Gmail's are stored under Gmail ids; its threads match them instead.)"""
    found: dict[str, int] = {}
    for gid, touch_id in conn.execute("SELECT gmail_message_id, touch_id FROM inbound_message "
                                      "WHERE substr(gmail_message_id, 1, ?) = ?", (len(MAILAPP_PREFIX), MAILAPP_PREFIX)):
        key = normalise_message_id(gid[len(MAILAPP_PREFIX):])
        if key:
            found.setdefault(key, touch_id)
    return found


def match_own(conn: sqlite3.Connection, account_id: int, meta: MessageMeta) -> OwnMatch:
    """What `meta` (an email in the account's Sent) answers, read only, in this order: Knock's own send (never his
    mail), the account's own thread, reply headers naming one of Knock's Message-IDs, an In-Reply-To naming a stored
    reply, the recipient's address on exactly one person, else none (two or more people: `ambiguous`)."""
    if _is_knock(conn, meta):
        return OwnMatch(None, None, "none", knock=True)
    touch_id = tracked_threads(conn, account_id).get(meta.thread_id) if meta.thread_id else None
    if touch_id is not None:
        return OwnMatch(touch_id, _person_of(conn, touch_id), "thread")
    touch_id = match_by_reply_headers(meta, tracked_message_ids(conn))
    if touch_id is not None:
        return OwnMatch(touch_id, _person_of(conn, touch_id), "headers")
    reply_to = normalise_message_id(meta.headers.get("in-reply-to"))
    if reply_to:
        touch_id = _stored_reply_ids(conn).get(reply_to)
        if touch_id is not None:
            return OwnMatch(touch_id, _person_of(conn, touch_id), "in_reply_to")
    people: set[int] = set()
    for address in recipients(meta.to_addr):
        people.update(row[0] for row in conn.execute("SELECT person_id FROM person WHERE email = ?", (address,)))
    if len(people) == 1:
        person_id = people.pop()
        row = conn.execute("SELECT touch_id FROM touch WHERE person_id = ?", (person_id,)).fetchone()
        return OwnMatch(row[0] if row is not None else None, person_id, "address")
    return OwnMatch(None, None, "none", ambiguous=len(people) > 1)


def own_status(conn: sqlite3.Connection, m: OwnMatch, meta: MessageMeta) -> str:
    """Read only: `knock` (not his mail, never stored), `answered` (the thread is replied and he wrote after its latest
    reply), `known_person` (a person Knock knows), or `unknown`."""
    if m.knock:
        return "knock"
    if m.touch_id is not None:
        row = conn.execute(f"SELECT t.state, {LATEST_REPLY_SQL} AS latest FROM touch t WHERE t.touch_id = ?",
                           (m.touch_id,)).fetchone()
        if row is not None and row[0] == "replied" and _sent_at(meta) > row[1]:
            return "answered"
    if m.person_id is not None or m.touch_id is not None:
        return "known_person"
    return "unknown"


def record_own(conn: sqlite3.Connection, account_id: int, meta: MessageMeta, m: OwnMatch, now: str) -> str:
    """Store one email he sent (`own_sent`, once per message per mailbox) and return its status. Knock's own send is
    never stored (`knock`). An answer sets `touch.answered_at` to the latest answer and appends event `answered`
    (entity touch, actor sender); it changes neither the reply kind nor the hold. An email stored before writes
    nothing and returns its stored status."""
    status = own_status(conn, m, meta)
    if status == "knock":
        return status
    sent_at = _sent_at(meta)
    to = (recipients(meta.to_addr) or [(meta.to_addr or "").strip().lower()])[0]
    with atomic(conn, "record_own"):
        inserted = conn.execute(
            "INSERT INTO own_sent(account_id, msg_id, rfc_message_id, thread_id, to_addr, subject, sent_at, touch_id, "
            "person_id, match, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(account_id, msg_id) DO NOTHING",
            (account_id, meta.gmail_message_id, normalise_message_id(meta.headers.get("message-id")) or None,
             meta.thread_id or None, to, meta.subject or "", sent_at, m.touch_id, m.person_id, m.match,
             status)).rowcount == 1
        if not inserted:
            row = conn.execute("SELECT status FROM own_sent WHERE account_id = ? AND msg_id = ?",
                               (account_id, meta.gmail_message_id)).fetchone()
            return row[0]
        if status == "answered":
            conn.execute("UPDATE touch SET answered_at = max(coalesce(answered_at, ''), ?), updated_at = ?, "
                         "revision = revision + 1 WHERE touch_id = ?", (sent_at, now, m.touch_id))
            company = conn.execute("SELECT p.company_id FROM touch t JOIN person p ON p.person_id = t.person_id "
                                   "WHERE t.touch_id = ?", (m.touch_id,)).fetchone()
            append_event(conn, entity="touch", entity_id=m.touch_id, company_id=company[0] if company else None,
                         kind="answered", actor="sender", at=sent_at,
                         idempotency_key=f"answered:{m.touch_id}:{account_id}:{meta.gmail_message_id}",
                         detail={"account_id": account_id, "match": m.match})
    return status


def apply_own_read(conn: sqlite3.Connection, read: OwnRead, now: str) -> dict[str, int]:
    """Record every message of one account's Sent read and move its cursor, in the caller's transaction (a
    savepoint). Returns counts by status."""
    counts = {"answered": 0, "known_person": 0, "unknown": 0, "knock": 0}
    with atomic(conn, "apply_own_read"):
        for meta in read.metas:
            status = record_own(conn, read.account_id, meta, match_own(conn, read.account_id, meta), now)
            counts[status] = counts.get(status, 0) + 1
        if read.cursor:
            conn.execute("UPDATE sender_account SET sent_cursor = ? WHERE account_id = ?",
                         (read.cursor, read.account_id))
    return counts
