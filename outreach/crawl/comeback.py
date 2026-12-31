"""The test that turns a careers system back on by itself after its owner took it down (his ask, Dec 26).

iCIMS went down on Dec 17, 2026 and its reader is switched off (`[ats_off]`). From the day its owner named
(`[ats_back]`), once a day, the crawl tick sends one plain request to each host in `[ats_test]`: page 1 of the site's
own job list, through the polite client with the declared User-Agent. Both hosts are asked each time. When every one
gives a list with jobs in it, the reader is on again: `live_config` leaves the system out of `ats_off` from then on, so
no config line has to go for it to work. When one does not, the next try is a day later, counted from the first one's
hour, so a Mac that slept through midnight still tries once a day.

On again slowly: the pass spreads the system's boards evenly over the next `SPREAD_S`, the hosts just tested first, so
they are never all due at once. Each host keeps its own spacing (`[ats_interval_s]`).

A tick in which no other board could be read sends nothing: then it is the Mac that is offline, not the system. The try
is written down before the requests go out, so a run that dies half way never asks twice in one day. The state is kept
in `pipeline_meta` under `comeback`.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta, timezone

from outreach.crawl.ats import adapter_for
from outreach.crawl.cadence import PLAIN_ICIMS_SQL, add_seconds
from outreach.crawl.config import CrawlConfig
from outreach.crawl.polite import HostTripped, PoliteClient
from outreach.net import HttpClient
from outreach.store import atomic
from outreach.store.timefmt import ISO_FMT

__all__ = ["STATE_KEY", "SPREAD_S", "Comeback", "ComebackView", "load_comebacks", "live_config", "next_try",
           "run_comebacks", "comeback_views"]

STATE_KEY = "comeback"
SPREAD_S = 86400
_LIVE = "b.active = 1 AND c.status NOT IN ('closed', 'removed') AND c.merged_into IS NULL"


@dataclass(frozen=True)
class Comeback:
    """One careers system's test, as kept in the store."""
    last_at: str | None = None  # the last try
    failed: dict[str, str] = field(default_factory=dict)  # of that try: host -> what it answered
    passed_at: str | None = None


@dataclass(frozen=True)
class ComebackView:
    """One test as Today shows it. `state`: waiting (no try yet), failed (the last try did) or passed."""
    ats: str
    state: str
    next_at: str | None  # the next try, `now` when it is due; None once passed
    last_at: str | None
    names: list[str]  # the companies whose sites are asked
    failed: list[str]  # those that gave no job list at the last try
    back_by: str | None  # once passed: when the last board is due for its first read


def load_comebacks(conn: sqlite3.Connection) -> dict[str, Comeback]:
    """Every system's kept state. A value that cannot be read starts it over: off, and never tried."""
    row = conn.execute("SELECT value FROM pipeline_meta WHERE key = ?", (STATE_KEY,)).fetchone()
    try:
        return {ats: Comeback(**v) for ats, v in json.loads(row[0]).items()} if row else {}
    except (ValueError, TypeError, AttributeError):
        return {}


def _save(conn: sqlite3.Connection, ats: str, state: Comeback) -> None:
    kept = {**load_comebacks(conn), ats: state}
    conn.execute("INSERT INTO pipeline_meta (key, value) VALUES (?, ?) "
                 "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                 (STATE_KEY, json.dumps({a: asdict(s) for a, s in sorted(kept.items())})))


def live_config(conn: sqlite3.Connection, cfg: CrawlConfig) -> CrawlConfig:
    """`cfg` with every system whose test passed switched on. Reads only."""
    on = {a for a, s in load_comebacks(conn).items() if s.passed_at and a in cfg.ats_test} & set(cfg.ats_off)
    return replace(cfg, ats_off={a: why for a, why in cfg.ats_off.items() if a not in on}) if on else cfg


def _aware(at: str) -> datetime:
    return datetime.strptime(at, ISO_FMT).replace(tzinfo=timezone.utc)


def _fmt(at: datetime) -> str:
    return at.astimezone(timezone.utc).strftime(ISO_FMT)


def next_try(state: Comeback, back: datetime, now: str) -> str | None:
    """When the next try goes out: `now` when it is due, None once passed."""
    if state.passed_at:
        return None
    at = back
    if state.last_at and _aware(state.last_at) >= back:
        at = back + timedelta(days=(_aware(state.last_at) - back).days + 1)
    return max(now, _fmt(at))


def run_comebacks(conn: sqlite3.Connection, client: HttpClient, *, cfg: CrawlConfig, now: str) -> dict[str, dict]:
    """Send each test that is due, `{ats: {"passed": bool, "failed": {host: why}}}`. `client` is the raw HTTP client."""
    if conn.in_transaction:
        raise ValueError("the test sends requests, so it must start with no transaction open")
    out: dict[str, dict] = {}
    for ats, hosts in cfg.ats_test.items():
        state = load_comebacks(conn).get(ats, Comeback())
        if cfg.reads(ats) or state.passed_at or next_try(state, cfg.ats_back[ats], now) != now:
            continue
        with atomic(conn, STATE_KEY):
            _save(conn, ats, Comeback(last_at=now, failed={h: "the try did not finish" for h in hosts}))
        on = replace(cfg, ats_off={a: why for a, why in cfg.ats_off.items() if a != ats})
        adapter = adapter_for(ats, PoliteClient(client, on, wall=lambda: _aware(now)))
        failed: dict[str, str] = {}
        for host in hosts:
            try:
                got = adapter.head(host)
                if got.result != "ok":
                    failed[host] = got.error or "the list is empty"
            except HostTripped as e:
                failed[host] = str(e)
        with atomic(conn, STATE_KEY):
            _save(conn, ats, Comeback(last_at=now, failed=failed, passed_at=None if failed else now))
            if not failed:
                _spread(conn, ats, hosts, now)
        out[ats] = {"passed": not failed, "failed": failed}
    return out


def _boards(conn: sqlite3.Connection, ats: str) -> list[tuple[int, str]]:
    return [tuple(r) for r in conn.execute(
        f"SELECT b.board_id, b.token FROM board b JOIN company c ON c.company_id = b.company_id "
        f"WHERE {_LIVE} AND b.ats = ? AND NOT {PLAIN_ICIMS_SQL} ORDER BY b.board_id", (ats,))]


def _spread(conn: sqlite3.Connection, ats: str, hosts: tuple[str, ...], now: str) -> None:
    boards = sorted(_boards(conn, ats), key=lambda b: (b[1] not in hosts, b[0]))
    conn.executemany("UPDATE board SET next_read_at = ? WHERE board_id = ?",
                     [(add_seconds(now, i * SPREAD_S // len(boards)), board_id) for i, (board_id, _) in enumerate(boards)])


def comeback_views(conn: sqlite3.Connection, now: str, cfg: CrawlConfig) -> list[ComebackView]:
    """Each `[ats_test]` system's test, by name. `cfg` is the file's own or `live_config`'s. Reads only."""
    states = load_comebacks(conn)
    views = []
    for ats, hosts in sorted(cfg.ats_test.items()):
        state = states.get(ats, Comeback())
        if cfg.reads(ats) and not state.passed_at:
            continue  # its line in [ats_off] is gone: turned on by hand
        named = dict(conn.execute(
            f"SELECT b.token, c.name FROM board b JOIN company c ON c.company_id = b.company_id WHERE {_LIVE} "
            "AND b.ats = ? AND b.token IN (SELECT value FROM json_each(?))", (ats, json.dumps(hosts))).fetchall())
        views.append(ComebackView(
            ats=ats, state="passed" if state.passed_at else "failed" if state.last_at else "waiting",
            next_at=next_try(state, cfg.ats_back[ats], now), last_at=state.last_at,
            names=[named.get(h, h) for h in hosts], failed=[named.get(h, h) for h in hosts if h in state.failed],
            back_by=add_seconds(state.passed_at, SPREAD_S) if state.passed_at else None))
    return views
