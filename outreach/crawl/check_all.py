"""Check now (#194, design 4.3): the crawl job reads every Greenhouse and Ashby board when the owner asks.

The API records a `check_now_requested` event and starts the crawl job; `run_tick` calls `run_pending_check` before
its own pass and once more after it, so a request made while a tick runs is served when that tick ends. A check is one
`read_boards` job run over `select_check`, through the tick's `_read_boards` and `_Pass`, so it keeps every outage
rule, the breaker and the polite spacing; only the selection and the budget differ. Its budget is `check_budget_s`
from its own start; `tick_budget_s` and `boards_per_tick` do not apply. Its job summary carries `"mode": "check_all"`
and `"requested_at"`.

The check claims the newest waiting request by event id (`request_event_id` in the progress row,
`check_state.PROGRESS_KEY`), and with it every older one. Progress is written on this thread at most once a second,
and once more with `finished_at` in a `finally`, so a check that fails still ends and never reads as running.

The row's `new` is what the job list would mark New: postings this check inserted that the list shows
(`joblist.LISTED_SQL`), not a first read of their board (`seen_gap_s` set) and not a repost. The job run's own `new`
still counts every row it inserted.

A site that tripped stays paused across runs (#327, `host_pause`): a check leaves a paused `check_ats` ATS alone
until its pause has passed, and lists it in `paused` with when it paused, until when and why, so the line can say so.
`checked` counts the boards really read and `skipped` the ones deferred (audit D: run 24191 counted 1,366 deferred
Greenhouse boards as checked).
"""
from __future__ import annotations

import dataclasses
import json
import sqlite3
import time
from collections.abc import Callable, Mapping

from outreach.crawl import host_pause
from outreach.crawl.ats import reading_ats
from outreach.crawl.base import PLAIN_ICIMS_SQL
from outreach.crawl.boardstate import BoardRow
from outreach.crawl.cadence import add_seconds, due_boards, plan_company_ids
from outreach.crawl.config import ATS_HOSTS, CrawlConfig
from outreach.crawl.polite import PoliteClient
from outreach.crawl.tick import _Pass, _read_boards, plan_date, resolve_combiner
from outreach.pipeline import check_state
from outreach.pipeline.joblist import LISTED_SQL, SOFTWARE_SQL, listed_params
from outreach.store import atomic, describe_error

__all__ = ["select_check", "paused_ats", "run_pending_check", "write_progress", "PROGRESS_EVERY_S"]

PROGRESS_EVERY_S = 1.0  # the progress row is written at most this often while a check runs
_NO_LIMIT = 2 ** 62  # due_boards wants a limit; a check reads every due board its budget allows


def paused_ats(conn: sqlite3.Connection, now: str, cfg: CrawlConfig) -> dict[str, dict]:
    """The `check_ats` ATSs whose site is still paused at `now` (`host_pause`), each with `{ats, at, until, reason}`."""
    out: dict[str, dict] = {}
    for bucket, e in host_pause.load(conn, now).items():
        ats = _ats_name(bucket)
        if ats in cfg.check_ats and ats not in out:
            out[ats] = _paused(ats, e)
    return out


def _paused(ats: str, e: Mapping) -> dict:
    return {"ats": ats, "at": e.get("at"), "until": e.get("until"), "reason": str(e.get("reason") or "unknown")}


def select_check(conn: sqlite3.Connection, now: str, cfg: CrawlConfig, *,
                 held: Mapping[str, str] | None = None) -> list[BoardRow]:
    """The boards a check reads, in order. First every active board of a live company on a `check_ats` ATS whose
    reader is on and that is not `held` (default: `paused_ats`, the sites still paused), except a board read in the
    last `check_skip_recent_s` seconds and an erroring board still inside its backoff (its last read an error and its
    `next_read_at` not yet come): never-read boards first, then the oldest `last_read_at`, then board id. Then the
    boards `due_boards` returns for the other ATSs the crawler reads (never a held one)."""
    held = paused_ats(conn, now, cfg) if held is None else held
    check_ats = sorted(a for a in set(cfg.check_ats) & reading_ats(cfg) if a not in held)
    columns = ", ".join(f"b.{f.name}" for f in dataclasses.fields(BoardRow))
    rows = conn.execute(
        f"SELECT {columns} FROM board b JOIN company c ON c.company_id = b.company_id "
        "WHERE b.active = 1 AND c.status NOT IN ('closed', 'removed') AND c.merged_into IS NULL "
        f"AND b.ats IN (SELECT value FROM json_each(:ats)) AND NOT {PLAIN_ICIMS_SQL} "
        "AND (b.last_read_at IS NULL OR b.last_read_at <= :recent) "
        "AND NOT (b.last_read IS 'error' AND b.next_read_at IS NOT NULL AND b.next_read_at > :now) "
        "ORDER BY (b.last_read_at IS NULL) DESC, b.last_read_at, b.board_id",
        {"ats": json.dumps(check_ats), "now": now, "recent": add_seconds(now, -cfg.check_skip_recent_s)}).fetchall()
    others = reading_ats(cfg) - set(cfg.check_ats)
    due = due_boards(conn, now, supported=others, plan_ids=plan_company_ids(conn, plan_date(now)), cfg=cfg,
                     limit=_NO_LIMIT) if others else []
    return [BoardRow(*r) for r in rows] + due


def write_progress(conn: sqlite3.Connection, value: Mapping[str, object]) -> None:
    """Store the progress row (`check_state.PROGRESS_KEY`) as JSON, in its own short transaction."""
    with atomic(conn, "check_progress"):
        conn.execute("INSERT INTO pipeline_meta (key, value) VALUES (?, ?) "
                     "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                     (check_state.PROGRESS_KEY, json.dumps(dict(value), sort_keys=True)))


def _ats_name(bucket: str) -> str:
    """The ATS a host bucket belongs to (`greenhouse.io` is `greenhouse`); the bucket itself when none matches."""
    for ats, suffix in ATS_HOSTS.items():
        if bucket == suffix or bucket.endswith("." + suffix):
            return ats
    return bucket


_NEW_SQL = ("SELECT count(*) FROM posting p JOIN decision d ON d.posting_id = p.posting_id "
            "AND d.ruleset_version = (SELECT ruleset_version FROM ruleset WHERE is_current = 1) "
            f"WHERE p.posting_id > :floor AND p.seen_gap_s IS NOT NULL AND p.repost_of IS NULL AND {LISTED_SQL} "
            f"AND {SOFTWARE_SQL}")


def _listed_new(conn: sqlite3.Connection, floor: int, listed: Mapping[str, str]) -> int:
    """Postings above id `floor` that the job list would mark New: listed (`LISTED_SQL` with `listed`, from
    `listed_params`), not a first read and not a repost. One query over the rows above `floor`, by primary key."""
    return conn.execute(_NEW_SQL, {"floor": floor, **listed}).fetchone()[0]


class _Progress:
    """The progress row of one check, written on the thread that owns the store. `floor` is the highest posting id
    when the check began: only the crawler writes postings, and it holds the crawl lock, so every posting above it is
    this check's. `held` are the paused ATSs it leaves alone (`paused_ats`)."""

    def __init__(self, conn: sqlite3.Connection, request: check_state.Request, started_at: str,
                 clock: Callable[[], float], held: Mapping[str, dict], cfg: CrawlConfig, now_fn: Callable[[], str]):
        self.conn, self.clock, self.held, self.cfg, self.now_fn = conn, clock, dict(held), cfg, now_fn
        self.run: _Pass | None = None
        self.last_write: float | None = None
        self.floor = conn.execute("SELECT coalesce(max(posting_id), 0) FROM posting").fetchone()[0]
        self.listed: dict[str, str] | None = None  # read at the first write: no-go and passed lists move slowly
        self.tripped: dict[str, dict] = {}  # ATS -> its pause, for the sites that tripped in this check
        self.value: dict[str, object] = {"run_id": None, "checked": 0, "skipped": 0, "total": 0, "new": 0,
                                         "started_at": started_at, "finished_at": None,
                                         "paused_hosts": sorted(self.held), "paused": self._paused_list(),
                                         "request_event_id": request.event_id}

    def seen(self, run: _Pass, total: int, taken: int) -> None:
        """`_read_boards`' `on_take`: write when the first call comes (the run and its total are known) and then at
        most every `PROGRESS_EVERY_S` seconds. These writes are advisory: one that fails with a store error (the
        store busy, say) is counted in `progress_write_errors` and the check reads on; the next write or the final
        one catches up. `checked` is the boards read so far, never the deferred ones (`skipped`)."""
        self.run = run
        self.value.update(run_id=run.run_id, total=total)
        now = self.clock()
        if self.last_write is None or now - self.last_write >= PROGRESS_EVERY_S:
            self.last_write = now
            try:
                self._write()
            except sqlite3.Error:
                if self.conn.in_transaction:
                    self.conn.execute("ROLLBACK")
                self.value["progress_write_errors"] = int(self.value.get("progress_write_errors") or 0) + 1

    def finish(self, finished_at: str) -> None:
        """The final write, with `finished_at`. Strict: a failure here is the check's error."""
        self.value["finished_at"] = finished_at
        self._sync()
        write_progress(self.conn, self.value)

    def _paused_list(self) -> list[dict]:
        return [p for _, p in sorted({**self.held, **self.tripped}.items())]

    def _sync(self) -> None:
        if self.run is not None:
            run = self.run
            self.value.update(checked=run.counts["read"], skipped=run.counts["deferred"])
            # The polite breaker's own trips reach `run.down` only when the pass finishes; ask it now too.
            down = run.down | {b for b in run.seen if run.polite.tripped(b)}
            now = self.now_fn()
            stored, live = host_pause.load(self.conn, now), run.polite.trips()
            for bucket in sorted(down):
                ats = _ats_name(bucket)
                if ats in self.tripped:
                    continue
                if bucket in stored:
                    self.tripped[ats] = _paused(ats, stored[bucket])
                elif bucket in live:
                    self.tripped[ats] = _paused(ats, host_pause.entry(live[bucket], now, self.cfg))
                else:  # a mass of empty answers: the tick's own trip, with nothing the site said
                    self.tripped[ats] = {"ats": ats, "at": now, "until": None, "reason": "unknown"}
        if self.listed is None:
            self.listed = listed_params(self.conn)
        self.value.update(new=_listed_new(self.conn, self.floor, self.listed),
                          paused_hosts=sorted(set(self.tripped) | set(self.held)), paused=self._paused_list())

    def _write(self) -> None:
        self._sync()
        write_progress(self.conn, self.value)


def run_pending_check(conn: sqlite3.Connection, polite: PoliteClient, *, cfg: CrawlConfig, rules_cfg=None,
                      combiner=None, now_fn: Callable[[], str], clock: Callable[[], float] = time.monotonic,
                      switched_off: int = 0, workers: Mapping[str, int] | None = None) -> tuple[int | None, str]:
    """Run a check when a request waits (`check_state.pending_request`). Returns the check's run id (None when no
    request waits, or the check failed before its boards were selected) and the error text when it failed. A failure
    is the check's, not the tick's: the progress row still gets its `finished_at` and the request stays claimed.
    `combiner=None` means `resolve_combiner(conn)`, asked only when a request waits."""
    request = check_state.pending_request(conn)
    if request is None:
        return None, ""
    combiner = combiner if combiner is not None else resolve_combiner(conn)
    started_at = now_fn()
    held = paused_ats(conn, started_at, cfg)
    progress = _Progress(conn, request, started_at, clock, held, cfg, now_fn)
    try:
        try:
            report, _ = _read_boards(
                conn, polite, lambda now: select_check(conn, now, cfg, held=held), cfg=cfg, rules_cfg=rules_cfg,
                combiner=combiner, now_fn=now_fn, clock=clock, started=clock(), rebuilt=False,
                switched_off=switched_off, workers=workers, budget_s=cfg.check_budget_s,
                summary_extra={"mode": "check_all", "requested_at": request.at}, on_take=progress.seen)
        finally:
            progress.finish(now_fn())
    except Exception as e:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        return progress.value["run_id"], describe_error(e)
    return report.run_id, ""
