"""Approve all: his one click hands the drafts he ticked to this server, which approves them itself (#9 approve all
ruling, 2026-12-28). Closing the page stops nothing.

Each draft goes through the single approve's own code (`outbox.approve_message`): the revision he saw, the same checks on
the store as it is at that moment, the same row and the same event. What is refused stays a draft, with its reason, and
the rest go on. Only the page's approve all route starts a run, behind the guards of every write.

A run works through its drafts a few at a time (`CHUNK`). The checks run before the write lock is taken, on facts shared
by the whole run (`checks.StoreFacts`). Then the lock is taken and SQLite is asked whether anyone else has written since
(`PRAGMA data_version`): if not, the checks stand and only the few rows are written, a few milliseconds; if so, that
chunk is checked again. So a decision never rests on an old store, and the sender, which waits at most 5 seconds for the
lock, never waits for a check.

The run's record is its row in `api_request`, the row every write leaves: the click sent twice is one run. The approved
count comes from the run's own events, so progress is never more than the store has. The result is written on that row
when the run ends. A row with no result and no run in memory is a run a restart cut short: what was approved stays
approved, the rest are still drafts, and nothing starts again by itself.
"""
import json
import logging
import sqlite3
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from itertools import batched

from outreach.api import mx
from outreach.api.db import connect_for, is_busy
from outreach.api.errors import ApiProblem
from outreach.api.idempotency import WriteCtx
from outreach.api.models.approve_all import ApproveRefusal, ApproveRun
from outreach.api.services import outbox as service
from outreach.api.settings import Settings
from outreach.drafts.checks import StoreFacts, load_banned
from outreach.store import transaction

log = logging.getLogger("outreach.api")

PATH = "/api/outbox/approve-all"
CHUNK = 20  # drafts checked together and written in one transaction
TRIES = 4  # times a chunk is checked outside the lock before it is checked inside it
BUSY_TRIES, BUSY_WAIT = 60, 1.0  # a store that stays locked: this many tries, this many seconds apart
RUNNING_TEXT = "Knock is still approving the last batch. Wait until it ends, or stop it. Nothing was approved."

Draft = tuple[int, int]  # message id, the revision he saw
Clicked = tuple[int, int, str]  # and the address it had at his click ("" for none)


@dataclass
class _Run:
    id: str
    drafts: tuple[Clicked, ...]
    banned: list
    done: int = 0
    refused: list[dict] = field(default_factory=list)
    stopping: bool = False
    over: bool = False  # nothing more is approved: only the result is left to write
    thread: threading.Thread | None = None


class Approvals:
    """The one run at a time of one app (`app.state.approvals`)."""

    def __init__(self, settings: Settings, clock: Callable[[], str], resolvers: Sequence[mx.Resolver] | None):
        self._settings, self._clock, self._resolvers = settings, clock, resolvers
        self._lock = threading.Lock()
        self._run: _Run | None = None

    # ------------------------------------------------------------------------------------------ the routes' calls

    def reserve(self, conn: sqlite3.Connection, run_id: str, drafts: Sequence[Draft],
                seen_at: str | None = None) -> dict:
        """Inside the click's write: take the one place, or refuse. Returns what the click's row stores. Each draft's
        address is read here, at his click: one that changes before the run reaches it, or changed after `seen_at`
        (when the page he looked at was read), is refused, not approved."""
        def address(mid: int) -> str:
            if seen_at is not None and service.address_changed_since(conn, mid, seen_at):
                return ""
            return service.address_of(conn, mid) or ""

        clicked = tuple((mid, revision, address(mid)) for mid, revision in drafts)
        with self._lock:
            if self._run is not None:
                raise ApiProblem("not_allowed", RUNNING_TEXT)
            self._run = _Run(run_id, clicked, load_banned(self._settings.banned_phrases)[0])
        return {"id": run_id, "total": len(drafts)}

    def launch(self, run_id: str) -> None:
        """After the click's write is saved: start the run it reserved (a repeated click reserved none)."""
        with self._lock:
            run = self._run
            if run is None or run.id != run_id or run.thread is not None:
                return
            run.thread = threading.Thread(target=self._work, args=(run,), name="approve-all", daemon=True)
            run.thread.start()

    def release(self, run_id: str) -> None:
        """The click's write failed: give the place back."""
        with self._lock:
            if self._run is not None and self._run.id == run_id and self._run.thread is None:
                self._run = None

    def working(self) -> str | None:
        """The run that approves drafts now, for the heavy views' cache. None from just before its result shows, so a
        page that reads the result then reads fresh views."""
        with self._lock:
            run = self._run
            return run.id if run is not None and run.thread is not None and not run.over else None

    def stop(self) -> None:
        """No draft after the ones being written now. What is approved stays approved."""
        with self._lock:
            if self._run is not None:
                self._run.stopping = True

    def wait(self, seconds: float) -> None:
        """Until the run ends, at most `seconds` (a shutdown and the tests)."""
        with self._lock:
            thread = self._run.thread if self._run is not None else None
        if thread is not None:
            thread.join(seconds)

    def view(self, conn: sqlite3.Connection, run_id: str | None = None) -> ApproveRun | None:
        """The run `run_id`, or the newest one of the last days; None when there is none."""
        with self._lock:  # read before the store: a run that ends in between is then read as ended
            live = self._run
            found = (live.id, live.done, list(live.refused)) if live is not None else None
        row = conn.execute(
            "SELECT request_id, response, created_at FROM api_request WHERE path = ? AND (request_id = ? OR ? IS NULL) "
            "ORDER BY created_at DESC, rowid DESC LIMIT 1", (PATH, run_id, run_id)).fetchone()
        if row is None:
            return None
        saved = json.loads(row["response"])["render"]
        approved = _approved(conn, row["request_id"])
        if "state" in saved:
            state, done, refused = saved["state"], saved["done"], saved["refused"]
        elif found is not None and found[0] == row["request_id"]:
            state, (_, done, refused) = "running", found
        else:
            state, done, refused = "interrupted", approved, []
        return ApproveRun(id=row["request_id"], state=state, total=saved["total"], done=max(done, approved),
                          approved=approved, refused=_named(conn, refused), started_at=row["created_at"])

    # ------------------------------------------------------------------------------------------ the run

    def _work(self, run: _Run) -> None:
        state = "failed"
        try:
            conn = connect_for(self._settings)
            try:
                state = self._go(conn, run)
            finally:
                run.over = True
                try:
                    self._waiting(lambda: _finish(conn, run, state))
                finally:
                    conn.close()
        except Exception:
            log.exception("Approve all stopped after %d of %d drafts.", run.done, len(run.drafts))
        finally:
            with self._lock:
                self._run = None

    def _go(self, conn: sqlite3.Connection, run: _Run) -> str:
        looked_up: set[str] = set()
        facts: list = [None, None]  # the store's version, and what was read of it
        for chunk in batched(run.drafts, CHUNK):
            if run.stopping:
                return "stopped"
            self._mail_servers(conn, chunk, looked_up)
            refused = self._waiting(lambda chunk=chunk: self._chunk(conn, run, chunk, facts))
            with self._lock:
                run.refused += refused
                run.done += len(chunk)
        return "done"

    def _waiting(self, write: Callable):
        """`write()`, tried again while the store is busy (a long write by another job)."""
        for left in range(BUSY_TRIES - 1, -1, -1):
            try:
                return write()
            except sqlite3.OperationalError as err:
                if not is_busy(err) or left == 0:
                    raise
                time.sleep(BUSY_WAIT)

    def _mail_servers(self, conn: sqlite3.Connection, chunk: Sequence[Clicked], looked_up: set[str]) -> None:
        """Each domain once a run, outside any transaction, as before a single approve. No answer only warns."""
        for message_id, _, _ in chunk:
            try:
                domain = service.mail_domain_of(conn, message_id)
            except ApiProblem:
                continue  # no such email: the approve itself says so
            if domain is not None and domain not in looked_up:
                looked_up.add(domain)
                mx.ensure(self._settings, connect_for, domain, self._clock(), resolvers=self._resolvers)

    def _chunk(self, conn: sqlite3.Connection, run: _Run, chunk: Sequence[Clicked], facts: list) -> list[dict]:
        """Approve one chunk; returns its refusals. Checked before the lock while the store stands still, inside it
        when it does not (`TRIES`), so a busy evening slows a run and never stops it."""
        for attempt in range(TRIES + 1):
            now = self._clock()
            found = self._check(conn, chunk, run.banned, now, facts) if attempt < TRIES else None
            refused = self._write(conn, run, chunk, found, now, facts)
            if refused is not None:
                return refused
        raise AssertionError("unreachable: a chunk checked inside the lock is always written")

    def _check(self, conn: sqlite3.Connection, chunk: Sequence[Clicked], banned: list, now: str, facts: list) -> dict:
        """Message id to its checks, on one snapshot of the store (an email that is not there has none)."""
        conn.execute("BEGIN")
        try:
            _refresh(conn, facts)
            return {mid: _checks_or_none(conn, mid, banned, now, facts[1]) for mid, _, _ in chunk}
        finally:
            conn.execute("ROLLBACK")

    def _write(self, conn: sqlite3.Connection, run: _Run, chunk: Sequence[Clicked], found: dict | None, now: str,
               facts: list) -> list[dict] | None:
        """Write one chunk in one transaction; returns its refusals, or None (nothing written) when someone wrote since
        `found` was made. With no `found`, the checks run here, inside the lock."""
        refused = []
        with transaction(conn):
            if not _refresh(conn, facts) and found is not None:
                return None
            for mid, revision, address in chunk:
                checks = _checks_or_none(conn, mid, run.banned, now, facts[1]) if found is None else found[mid]
                try:
                    service.approve_message(WriteCtx(request_id=f"{run.id}:{mid}", now=now, conn=conn), mid, revision,
                                            run.banned, checks=checks, seen_to=address)
                except service.Blocked as blocked:
                    service.save_blocked_checks(conn, blocked)
                    refused.append({"message": mid, "reason": blocked.titles + "."})
                except ApiProblem as problem:
                    refused.append({"message": mid, "reason": _plain(problem.message)})
        return refused


def _refresh(conn: sqlite3.Connection, facts: list) -> bool:
    """Inside a transaction: whether the shared facts are the store's as it is now; reads them again if not.
    `data_version` moves when any other connection commits, and never for this run's own writes, which change none of
    the facts (`StoreFacts`)."""
    conn.execute("SELECT 1 FROM sender").fetchone()  # a transaction's view of the store starts with its first read
    version = conn.execute("PRAGMA data_version").fetchone()[0]
    if facts[0] == version:
        return True
    facts[:] = [version, StoreFacts(conn)]
    return False


def _checks_or_none(conn: sqlite3.Connection, mid: int, banned: list, now: str, facts: StoreFacts) -> list | None:
    try:
        return service.checks_of(conn, mid, banned, now, facts=facts)
    except LookupError:
        return None  # no such email: the approve itself says so


def _plain(message: str) -> str:
    """The single approve's sentence without its last one, which speaks for one draft."""
    for tail in (" Nothing was approved.", " Nothing was saved."):
        message = message.removesuffix(tail)
    return message


def _finish(conn: sqlite3.Connection, run: _Run, state: str) -> None:
    saved = {"id": run.id, "total": len(run.drafts), "state": state, "done": run.done, "refused": run.refused}
    with transaction(conn):
        conn.execute("UPDATE api_request SET response = ? WHERE request_id = ?",
                     (json.dumps({"render": saved}, separators=(",", ":")), run.id))


def _approved(conn: sqlite3.Connection, run_id: str) -> int:
    """How many the run approved, from its own events (`idempotency_key` is `<run>:<message>:0`; ';' follows ':')."""
    return conn.execute("SELECT COUNT(*) FROM event WHERE idempotency_key >= ? AND idempotency_key < ? "
                        "AND kind = 'approved'", (f"{run_id}:", f"{run_id};")).fetchone()[0]


def _named(conn: sqlite3.Connection, refused: list[dict]) -> list[ApproveRefusal]:
    out = []
    for r in refused:
        row = conn.execute("SELECT t.touch_id, p.name, c.name AS company FROM message m JOIN touch t ON t.touch_id = "
                           "m.touch_id JOIN person p ON p.person_id = t.person_id JOIN company c ON c.company_id = "
                           "p.company_id WHERE m.message_id = ?", (r["message"],)).fetchone()
        out.append(ApproveRefusal(message_id=r["message"], touch_id=row["touch_id"] if row else None,
                                  person_name=row["name"] if row else "", company_name=row["company"] if row else "",
                                  reason=r["reason"]))
    return out
