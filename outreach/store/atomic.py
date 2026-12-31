"""One write unit that works with or without the caller's transaction, and how a failure is written in a report."""
from __future__ import annotations

import contextlib
import re
import sqlite3

from outreach.store.db import transaction

__all__ = ["atomic", "describe_error", "is_busy"]

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


def describe_error(err: BaseException) -> str:
    """`TypeError: text`: how a failure is written in a report, a `failed` list or `job_run.error`."""
    return f"{type(err).__name__}: {err}"


def is_busy(err: BaseException) -> bool:
    """True when SQLite gave up waiting for a lock: another writer (the API, the sender, a job) held the store past the
    busy timeout. An outage of the store, never a finding about what was being written."""
    if not isinstance(err, sqlite3.OperationalError):
        return False
    code = getattr(err, "sqlite_errorcode", None)
    if code is not None:
        return code & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
    return "locked" in str(err) or "busy" in str(err)


@contextlib.contextmanager
def atomic(conn: sqlite3.Connection, name: str):
    """A write unit: a transaction of its own when none is open, else a savepoint called `name` inside the caller's.

    A failure undoes only this unit and is re-raised. SQLite may have rolled the whole transaction back already (a
    full disk, an interrupt); then there is nothing left to undo and the original error still propagates.
    """
    if not _NAME.match(name):
        raise ValueError(f"savepoint name {name!r} is not a plain identifier")
    if not conn.in_transaction:
        with transaction(conn):
            yield
        return
    conn.execute(f"SAVEPOINT {name}")
    try:
        yield
    except BaseException:
        if conn.in_transaction:
            conn.execute(f"ROLLBACK TO {name}")
            conn.execute(f"RELEASE {name}")
        raise
    conn.execute(f"RELEASE {name}")
