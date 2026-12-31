"""The once-a-day pass (#7B): read the due boards of the three readers, keep each one's place, and say who is out.

The tick runs it after the boards (tick.py, `daily`). One `DailyClient` per reader, so each has its own breaker: a
Workday list API refusal never stops the Workday sitemaps, and a sitemap refusal never touches another reader.

Which boards are due (`due_boards`): an active board of a live company, its reader not switched off, not tried again
before its `source_read.next_try_at` (a failed try from before its reader changed does not wait, `recheck.py`), and

- `workday_sitemap`: a Workday board whose list API has refused it (its last read is an error) and that has had no
  good read for `workday_after_h` hours, or one already read this way that the list API has not read well since;
- `careers_site` and `jobvite`: every board of that kind (no other reader reads them).

Never-read boards go first, then the one whose last good read is oldest, so a board whose site was out keeps its
place and goes first the day it answers. A board whose stop key (its Workday data center, its host, or
jobs.jobvite.com) is stopped is not asked and not written: it simply stays due.

After a read: a good one (`ok`, `unchanged`, `empty`) is written through `ingest.read_board` like any board read (a
Workday board's empty sitemap writes nothing: the list API owns that board's state), and the board waits
`read_every_h` hours. A failed one waits `retry_days` (1, 1, 2, 3 days, the last repeating) and keeps counting how long
it has been out; a careers site or Jobvite board also gets the error read (so its failure shows on the Broken card
and, from the third in a row, in Needs you), while a Workday board's error stays with the list API. A refusal stops its
key for a day (`source_stop`), kept across runs; the key's first good answer ends the outage.
"""
from __future__ import annotations

import dataclasses
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone

from outreach.crawl.base import JobRef, ReadResult, Validators
from outreach.crawl.bodies import missing_body_ids
from outreach.crawl.boardstate import BoardRow
from outreach.crawl.cadence import add_seconds
from outreach.crawl.config import CrawlConfig
from outreach.crawl.daily.client import DailyClient, Refused
from outreach.crawl.daily.config import READER_OF, READERS, DailyConfig
from outreach.crawl.daily.readers import CareersSiteReader, JobviteReader, Limits, WorkdaySitemapReader
from outreach.crawl.ingest import read_board
from outreach.crawl.postings import native_id_of
from outreach.crawl.recheck import READER_CHANGED, changed_json
from outreach.crawl.wdlog import WorkdayLog, flush as flush_workday_log
from outreach.store import atomic, describe_error
from outreach.store.timefmt import ISO_FMT

__all__ = ["DailyReport", "due_boards", "run_daily", "out_lines", "stop_key"]

_CLASSES = {"workday_sitemap": WorkdaySitemapReader, "careers_site": CareersSiteReader, "jobvite": JobviteReader}
_LABEL = {"workday_sitemap": "Workday sitemap", "careers_site": "Careers site", "jobvite": "Jobvite"}
_ATS_OF = {r: a for a, r in READER_OF.items()}
_DAY = 86400
_OUT_LINES = 20  # lines named in the run's status; the count is always complete


@dataclass(frozen=True)
class DailyReport:
    """What one pass did. `waiting` counts the due boards not asked because their host or data center is stopped for
    the day; `stopped` the keys this pass stopped; `out` one line per source out for more than a day, with how long;
    `requests` and `pages` what the readers sent (robots.txt, sitemaps and list pages, and job pages)."""
    reads: int = 0
    ok: int = 0
    unchanged: int = 0
    empty: int = 0
    errors: int = 0
    refused: int = 0
    waiting: int = 0
    new: int = 0
    closed: int = 0
    requests: int = 0
    pages: int = 0
    stopped: tuple[str, ...] = ()
    out: tuple[str, ...] = ()
    out_count: int = 0
    by_reader: dict[str, dict[str, int]] = field(default_factory=dict)


def stop_key(reader: str, host: str) -> str:
    """What a refusal stops for the day: a Workday data center (`wd12.myworkdayjobs.com`), else the host."""
    host = host.lower()
    if reader == "workday_sitemap" and host.endswith(".myworkdayjobs.com") and host.count(".") >= 3:
        return host.split(".", 1)[1]
    return host


def _board_host(board: BoardRow) -> str:
    if board.ats == "workday":
        tenant, wd = board.token.split("/")[0].split(".")
        return f"{tenant}.{wd}.myworkdayjobs.com"
    if board.ats == "jobvite":
        return JobviteReader.HOST
    return board.token


def _parse(ts: str) -> datetime:
    return datetime.strptime(ts, ISO_FMT).replace(tzinfo=timezone.utc)


_COLUMNS = ", ".join(f"b.{f.name}" for f in dataclasses.fields(BoardRow))
_LIVE = ("b.active = 1 AND c.status NOT IN ('closed', 'removed') AND c.merged_into IS NULL "
         "AND NOT EXISTS (SELECT 1 FROM source_read s WHERE s.board_id = b.board_id AND s.next_try_at > :now "
         "AND NOT (s.fails > 0 AND s.last_try_at < COALESCE((SELECT value FROM json_each(:changed) "
         "WHERE key = b.ats), '')))")


def due_boards(conn: sqlite3.Connection, now: str, daily: DailyConfig) -> list[tuple[str, BoardRow]]:
    """`(reader, board)` for every due board of the readers that are on, never-read first, then the oldest good read."""
    out: list[tuple[str | None, int, str, BoardRow]] = []
    for reader in READERS:
        if not daily.reads(reader):
            continue
        if reader == "workday_sitemap":
            which = ("b.ats = 'workday' AND (b.last_good_read_at IS NULL OR b.last_good_read_at <= :cut) "
                     "AND (b.last_read = 'error' "
                     "OR EXISTS (SELECT 1 FROM source_read s WHERE s.board_id = b.board_id))")
        else:
            which = "b.ats = :ats"
        rows = conn.execute(
            f"SELECT (SELECT s.last_ok_at FROM source_read s WHERE s.board_id = b.board_id), {_COLUMNS} "
            f"FROM board b JOIN company c ON c.company_id = b.company_id WHERE {_LIVE} AND {which}",
            {"now": now, "cut": add_seconds(now, -daily.workday_after_h * 3600), "ats": _ATS_OF[reader],
             "changed": changed_json({a: at for a, at in READER_CHANGED.items() if at <= now})}).fetchall()
        out += [(r[0], BoardRow(*r[1:]).board_id, reader, BoardRow(*r[1:])) for r in rows]
    out.sort(key=lambda x: (x[0] is not None, x[0] or "", x[1]))
    return [(reader, board) for _, _, reader, board in out]


class _Fixed:
    """The read the pass already has, handed to `read_board` (no second request). It fetches no body: the readers
    fetch the pages they need while they list."""

    def __init__(self, ats: str, result: ReadResult):
        self.ats, self._result = ats, result

    def list(self, token: str, validators: Validators) -> ReadResult:
        return self._result

    def body(self, token: str, job: JobRef) -> str | None:
        return None


class _StoreRobots:
    """robots.txt answers kept in `robots_txt` for `keep_h` hours."""

    def __init__(self, conn: sqlite3.Connection, now_fn: Callable[[], str], keep_h: int):
        self.conn, self.now_fn, self.keep_h = conn, now_fn, keep_h

    def load(self, host: str) -> tuple[int, str] | None:
        row = self.conn.execute("SELECT status, body FROM robots_txt WHERE host = ? AND fetched_at > ?",
                                (host, add_seconds(self.now_fn(), -self.keep_h * 3600))).fetchone()
        return None if row is None else (row[0], row[1])

    def save(self, host: str, status: int, body: str) -> None:
        with atomic(self.conn, "robots_txt"):
            self.conn.execute(
                "INSERT INTO robots_txt(host, fetched_at, status, body) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(host) DO UPDATE SET fetched_at = excluded.fetched_at, status = excluded.status, "
                "body = excluded.body",
                (host, self.now_fn(), status, body[:500_000]))


def _known(conn: sqlite3.Connection, board: BoardRow) -> set[str]:
    return {native_id_of(r[0], board.ats, board.token)
            for r in conn.execute("SELECT source_key FROM posting WHERE board_id = ?", (board.board_id,))}


def _record(conn: sqlite3.Connection, board: BoardRow, reader: str, key: str, now: str, daily: DailyConfig,
            error: str | None) -> None:
    """The board's `source_read` row after a read: good (`error` None) or failed."""
    row = conn.execute("SELECT fails, out_at FROM source_read WHERE board_id = ?", (board.board_id,)).fetchone()
    fails, since = (row[0], row[1]) if row else (0, None)
    if error is None:
        values = (now, now, None, 0, add_seconds(now, daily.read_every_h * 3600), "")
    else:
        fails += 1
        values = (now, None, since or now, fails, add_seconds(now, daily.retry_after_days(fails) * _DAY), error[:500])
    with atomic(conn, "source_read"):
        conn.execute(
            "INSERT INTO source_read(board_id, reader, stop_key, last_try_at, last_ok_at, out_at, fails, "
            "next_try_at, last_error) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(board_id) DO UPDATE SET reader = excluded.reader, "
            "stop_key = excluded.stop_key, last_try_at = excluded.last_try_at, "
            "last_ok_at = coalesce(excluded.last_ok_at, source_read.last_ok_at), out_at = excluded.out_at, "
            "fails = excluded.fails, next_try_at = excluded.next_try_at, last_error = excluded.last_error",
            (board.board_id, reader, key, *values))


def _keep_stops(conn: sqlite3.Connection, reader: str, client: DailyClient, answered: set[str], now: str) -> None:
    """Keep the keys this client stopped, for a day, with the outage's first day; end the outage of a key that
    answered well and was not stopped again."""
    with atomic(conn, "source_stop"):
        for key, why in client.new_stops.items():
            conn.execute(
                "INSERT INTO source_stop(reader, stop_key, began_at, ends_at, why) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(reader, stop_key) DO UPDATE SET ends_at = excluded.ends_at, why = excluded.why",
                (reader, key, now, add_seconds(now, _DAY), why))
        for key in answered - set(client.stopped):
            conn.execute("DELETE FROM source_stop WHERE reader = ? AND stop_key = ?", (reader, key))


def _days(since: str, now: str) -> str:
    days = int((_parse(now) - _parse(since)).total_seconds() // _DAY)
    return f"{days} day{'s' if days != 1 else ''}"


def out_lines(conn: sqlite3.Connection, now: str) -> list[str]:
    """One line per source out for more than a day, with how long: a stopped host or data center (with the boards
    waiting on it), then each board failing on its own. Oldest outage first."""
    cut = add_seconds(now, -_DAY)
    lines: list[tuple[str, str]] = []
    stopped: set[tuple[str, str]] = set()
    for reader, key, since, until, why in conn.execute(
            "SELECT reader, stop_key, began_at, ends_at, why FROM source_stop WHERE began_at <= ? "
            "ORDER BY began_at, stop_key",
            (cut,)):
        stopped.add((reader, key))
        boards = conn.execute("SELECT count(*) FROM source_read WHERE reader = ? AND stop_key = ? AND fails > 0",
                              (reader, key)).fetchone()[0]
        waiting = f", {boards} board{'s' if boards != 1 else ''} waiting" if boards else ""
        nxt = "tried again now" if until <= now else f"next try after {until[:16].replace('T', ' ')} UTC"
        lines.append((since, f"{_LABEL[reader]} {key} out {_days(since, now)} ({why}){waiting}; {nxt}"))
    for reader, key, token, since, error in conn.execute(
            "SELECT s.reader, s.stop_key, b.token, s.out_at, s.last_error FROM source_read s "
            "JOIN board b ON b.board_id = s.board_id WHERE s.fails > 0 AND s.out_at <= ? "
            "ORDER BY s.out_at, b.token", (cut,)):
        if (reader, key) not in stopped:
            lines.append((since, f"{_LABEL[reader]} {token} out {_days(since, now)} ({error})"))
    lines.sort(key=lambda x: x[0])
    return [text for _, text in lines]


def _moment(now: str) -> datetime:
    """The store's ISO time as an aware datetime (UTC when it carries no offset)."""
    t = datetime.fromisoformat(now.replace("Z", "+00:00"))
    return t if t.tzinfo is not None else t.replace(tzinfo=timezone.utc)


def run_daily(conn: sqlite3.Connection, client, *, cfg: CrawlConfig, daily: DailyConfig, run_id: int, rules_cfg=None,
              combiner=None, now_fn: Callable[[], str], clock: Callable[[], float] = time.monotonic,
              sleep: Callable[[float], None] = time.sleep) -> DailyReport:
    """One pass: the due boards in order, at most `reads_per_tick`, none started after `budget_s`. `client` is the raw
    HTTP client; each reader wraps it in its own `DailyClient`. Writes go through `read_board` with `run_id` (the
    tick's `read_boards` run), so each read is one of that run's reads."""
    if conn.in_transaction:
        raise ValueError("the daily pass sends requests, so it must start with no transaction open")
    started = clock()
    now = now_fn()
    robots = _StoreRobots(conn, now_fn, daily.robots_keep_h)
    wall = _moment(now)

    def quiet(host: str) -> str | None:
        hit = cfg.quiet_host(host, wall)
        if hit is not None:
            return f"quiet until {hit[1].isoformat()} ({hit[0]})"
        dc = cfg.gated_dc(host)  # 2026-12-22: only the Workday canary and sweep read a gated data center
        return None if dc is None else f"{dc} is read by the Workday canary and sweep only"

    log = WorkdayLog()

    def noter(reader: str):
        def note(url, resp, error) -> None:
            log.note(url, "GET", at=now_fn(), who=reader, status=None if resp is None else resp.status,
                     headers=None if resp is None else resp.headers, error=error)
        return note

    clients: dict[str, DailyClient] = {}
    for reader in READERS:
        held = dict(conn.execute("SELECT stop_key, why FROM source_stop WHERE reader = ? AND ends_at > ?",
                                 (reader, now)).fetchall())
        clients[reader] = DailyClient(
            client, reader, user_agent=cfg.user_agent, page_gap_s=daily.page_gap_s,
            group_gap_s=daily.workday_gap_s if reader == "workday_sitemap" else daily.page_gap_s,
            stop_key_of=lambda host, r=reader: stop_key(r, host), robots=robots, stopped=held,
            clock=clock, sleep=sleep, quiet=quiet, note=noter(reader))
    limits = Limits(daily.pages_per_read, daily.sitemap_files_max, daily.jobvite_pages_max)
    write_cfg = dataclasses.replace(cfg, detail_per_read=0)  # the readers fetch the pages they need while they list
    counts = {k: 0 for k in ("reads", "ok", "unchanged", "empty", "errors", "refused", "waiting", "new", "closed",
                             "pages")}
    by_reader: dict[str, dict[str, int]] = {}
    answered: dict[str, set[str]] = {r: set() for r in READERS}

    def spent() -> bool:
        return clock() - started >= daily.budget_s

    for reader, board in due_boards(conn, now, daily):
        if counts["reads"] >= daily.reads_per_tick or spent():
            break
        mine = clients[reader]
        key = stop_key(reader, _board_host(board))
        row = by_reader.setdefault(reader, {"reads": 0, "ok": 0, "errors": 0, "refused": 0, "waiting": 0, "new": 0})
        if key in mine.stopped or quiet(_board_host(board)) is not None:
            counts["waiting"] += 1
            row["waiting"] += 1
            continue
        now = now_fn()
        adapter = _CLASSES[reader](mine, known=_known(conn, board),
                                   needs_detail=[n for _, n in missing_body_ids(conn, board, daily.pages_per_read)],
                                   limits=limits, rules_cfg=rules_cfg, should_stop=spent)
        try:
            result = adapter.list(board.token, Validators(board.etag, board.ids_fingerprint))
        except Refused as e:
            result = ReadResult("error", (), Validators(), error=f"stopped for the day: {e.why}")
        except Exception as e:  # one reader's bug never stops the pass
            result = ReadResult("error", (), Validators(), error=f"the {reader} reader failed: {describe_error(e)}")
        counts["reads"] += 1
        row["reads"] += 1
        counts["pages"] += adapter.pages
        refused = result.result == "error" and key in mine.stopped
        if result.result == "error":
            counts["errors"] += 1
            row["errors"] += 1
            counts["refused"] += int(refused)
            row["refused"] += int(refused)
            _record(conn, board, reader, key, now, daily, result.error)
            if board.ats != "workday":  # a Workday board's errors belong to its list API reader
                read_board(conn, board, _Fixed(board.ats, result), run_id=run_id, now=now, cfg=write_cfg,
                           rules_cfg=rules_cfg, combiner=combiner)
            continue
        if not (board.ats == "workday" and result.result == "empty"):
            out = read_board(conn, board, _Fixed(board.ats, result), run_id=run_id, now=now, cfg=write_cfg,
                             rules_cfg=rules_cfg, combiner=combiner)
            counts["new"] += out.new
            row["new"] += out.new
            counts["closed"] += out.closed
        counts[result.result] += 1
        row["ok"] += 1
        _record(conn, board, reader, key, now, daily, None)
        answered[reader].add(key)
    now = now_fn()
    for reader, mine in clients.items():
        _keep_stops(conn, reader, mine, answered[reader], now)
    flush_workday_log(conn, log)
    lines = out_lines(conn, now)
    return DailyReport(
        **counts, requests=sum(sum(c.requests.values()) for c in clients.values()),
        stopped=tuple(sorted(f"{r}:{k}" for r, c in clients.items() for k in c.new_stops)),
        out=tuple(lines[:_OUT_LINES]) + ((f"and {len(lines) - _OUT_LINES} more",) if len(lines) > _OUT_LINES else ()),
        out_count=len(lines), by_reader=by_reader)
