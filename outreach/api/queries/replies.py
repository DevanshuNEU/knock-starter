"""Replies waiting (#351): the one list every count of waiting replies reads.

A reply waits while the thread and incoming email exist, its touch is replied, its kind is still unsorted, and he has not answered it since the person
last wrote (`own_mail.WAITING_SQL`: his own sent mail sets `touch.answered_at`). The sidebar's count and the Outbox's
replied group both read this rule, so they never disagree. Nothing here writes.
"""
import sqlite3
from dataclasses import dataclass

from outreach.api.queries.company import merge_parents, survivor_of
from outreach.sending.own_mail import OPENABLE_SQL, LATEST_REPLY_SQL, WAITING_SQL

__all__ = ["ReplyRow", "replies_waiting", "waiting_count", "missing_imports"]


@dataclass(frozen=True)
class ReplyRow:
    touch_id: int
    company: str     # the surviving company's name
    replied_at: str  # the latest reply


def replies_waiting(conn: sqlite3.Connection) -> list[ReplyRow]:
    """Every reply waiting, newest reply first."""
    rows = conn.execute(
        f"SELECT t.touch_id, p.company_id, {LATEST_REPLY_SQL} AS latest FROM touch t "
        f"JOIN person p ON p.person_id = t.person_id WHERE {WAITING_SQL} ORDER BY latest DESC, t.touch_id DESC"
    ).fetchall()
    if not rows:
        return []
    parents = merge_parents(conn)
    names = dict(conn.execute("SELECT company_id, name FROM company").fetchall())
    return [ReplyRow(touch_id=r[0], company=names.get(survivor_of(parents, r[1]), ""), replied_at=r[2]) for r in rows]


def waiting_count(conn: sqlite3.Connection) -> int:
    """How many replies wait (the length of `replies_waiting`, in one count)."""
    return conn.execute(f"SELECT count(*) FROM touch t WHERE {WAITING_SQL}").fetchone()[0]


def missing_imports(conn: sqlite3.Connection):
    """Unsorted imports with no openable thread. Recheck inside the sort transaction."""
    return conn.execute(
        "SELECT t.touch_id, t.revision, t.replied_at, p.name AS contact, c.name AS company "
        "FROM touch t JOIN person p USING(person_id) JOIN company c USING(company_id) "
        "WHERE t.origin='import' AND t.state='replied' AND t.reply_kind='unsorted' "
        "AND NOT EXISTS (SELECT 1 FROM event e WHERE e.entity='touch' AND e.entity_id=t.touch_id "
        "AND e.kind='import_cleared') "
        f"AND NOT ({OPENABLE_SQL}) ORDER BY t.replied_at DESC, t.touch_id"
    ).fetchall()
