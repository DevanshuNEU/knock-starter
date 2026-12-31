"""The Workday canary and the tiered weekly sweep (job plan step 3, the research plan's "Recommended build", 2026-12-22).

Since Nov 17 Cloudflare in front of Workday's wd1, wd3 and wd5 (and wd103 and wd115) has answered most of Knock's reads
with a managed challenge, and the refused reads that kept coming may have kept it alive. After 14 quiet days, these
data centers (`[workday_sweep] gated`) are read by this module only: the tick, the daily sitemap reader, Check now and
every other client refuse them (`polite.HostGated`, `cadence.due_boards`), whether or not `[quiet_until]` still names
Workday. Every other data center goes back to its normal reads when the quiet period ends.

The tick calls `run_sweep` once a run (about every 5 minutes). Each call sends at most one request per gated data
center, so nothing here ever waits; every rule below is kept in the store (`pipeline_meta` under `workday_gate`), so a
new process picks up where the last one stopped.

- **Closed** until the switch (`enabled`) is on and `canary_from` has come.
- **Canary**, per data center, in the order `gated` lists them: one `GET /robots.txt` on the host of its best board,
  then, at least `canary_gap_s` later, one list page (the head read) of that board. Both good on `canary_days`
  different UTC days opens it. A failed round is not tried again the same day.
- **Shut**: a 429, a `cf-mitigated` header, a 403 or a challenge page, from the canary or the sweep, shuts the data
  center `shut_h` hours (24, then 48, then 168, the last repeating) and sends it back to the canary with no good days.
  Nothing else goes to it meanwhile. A timeout or a server error fails the round (or the step) without a shut.
- **Given up**: still failing (not open, its last answer a failure) at the end of each of `give_up_days` (days 15, 22
  and 29 of the plan). Nothing is sent to it again, and one Needs you note says job alerts carry it.
- **Open**: one serial queue, one request every `gap_s` seconds, at most `week_cap` canary and sweep requests in any 7
  days (counted in `workday_request`). Next in line: a job text still to fetch, then a list page standing in for a
  partial sitemap, then the next due board. Tier A, a board with a fitting job first seen in the last `fit_days`
  days, is due every `tier_a_days`; tier B every `tier_b_days`.

A board read is its sitemap first (one request). It is partial when its address count is a round cap (100, 150, 200
and so on) or below the list total Knock last saw; a partial read stores what it lists and closes nothing. A partial
or unreadable sitemap is followed by the list page (page 1, newest first), kept up to `known_in_a_row` known jobs in a
row; a list page is always partial. Job texts are fetched only for new jobs whose title and place pass
(`bodies.missing_body_ids` of the jobs the read found), at most `bodies_per_read` a read, one per step.

Every request carries the declared User-Agent and the host's cookies (`__cf_bm`, `_cfuvid`, kept per host as any
HTTP client keeps them, in `pipeline_meta` under `workday_cookies`). Nothing here solves a challenge. Every request is
logged in `workday_request` with its status, `cf-ray` and `cf-mitigated`.
"""
from __future__ import annotations

import dataclasses
import email.utils
import json
import sqlite3
import time
import urllib.parse
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from outreach.crawl.ats.workday import WorkdayAdapter
from outreach.crawl.base import JobRef, ReadResult, Validators, ids_fingerprint
from outreach.crawl.bodies import missing_body_ids, save_body, stored_sha
from outreach.crawl.boardstate import BoardRow, load_board
from outreach.crawl.cadence import WORKDAY_DC_SQL, add_seconds
from outreach.crawl.config import CrawlConfig, WorkdayGate, workday_dc
from outreach.crawl.daily.client import refusal as page_refusal
from outreach.crawl.daily.readers import workday_job
from outreach.crawl.daily.sitemap import parse_sitemap
from outreach.crawl.decisions import decide_postings
from outreach.crawl.ingest import read_board
from outreach.crawl.polite import HostTripped, PoliteClient, gate_pass
from outreach.crawl.postings import native_id_of
from outreach.crawl.wdlog import flush as flush_workday_log
from outreach.net import FetchError, HttpClient, Response
from outreach.store import atomic, describe_error, is_busy
from outreach.store.timefmt import ISO_FMT

__all__ = ["STATE_KEY", "COOKIE_KEY", "TIERS_KEY", "Gate", "GateView", "GateTimes", "SweepReport", "SweepBoard", "load_gates",
           "fitting_counts", "refresh_tiers", "sweep_boards",
           "gate_state", "gate_times", "gate_views", "run_sweep", "Cookies", "CookieClient", "partial_sitemap", "dry_run"]

STATE_KEY = "workday_gate"
COOKIE_KEY = "workday_cookies"
TIERS_KEY = "workday_tiers"
SESSION_COOKIE_S = 86400  # a cookie with no expiry is kept this long, as a browser keeps one for a session
_COOKIES_PER_HOST = 20
_LIVE = "b.active = 1 AND c.status NOT IN ('closed', 'removed') AND c.merged_into IS NULL"


def _parse(ts: str) -> datetime:
    return datetime.strptime(ts, ISO_FMT).replace(tzinfo=timezone.utc)


def _fmt(at: datetime) -> str:
    return at.astimezone(timezone.utc).strftime(ISO_FMT)


def _aware(now: str) -> datetime:
    t = datetime.fromisoformat(now.replace("Z", "+00:00"))
    return t if t.tzinfo is not None else t.replace(tzinfo=timezone.utc)


def _day_end(d: date) -> str:
    return _fmt(datetime(d.year, d.month, d.day, tzinfo=timezone.utc) + timedelta(days=1))


# --- the state of each gated data center ---------------------------------------------------------------------------

@dataclass
class Gate:
    """One gated data center's place in the canary and the sweep, as kept in the store."""
    phase: str = "canary"  # canary, open, shut or given_up (closed is never stored: it is the switch or the date)
    passes: list[str] = field(default_factory=list)  # the UTC days with a good canary
    round_day: str | None = None  # the UTC day the last canary round started (no second round that day)
    robots_at: str | None = None  # a round under way: when robots.txt answered well
    shut_until: str | None = None
    shuts: int = 0  # shuts since the data center last opened: the next one waits shut_h[shuts]
    last_at: str | None = None  # the last request the canary or sweep sent here
    last_good: bool | None = None  # the last answer: good, a failure, or none yet
    last_why: str = ""
    checks: dict[str, bool] = field(default_factory=dict)  # give-up day -> still failing at its end
    opened_at: str | None = None
    gave_up_at: str | None = None
    bodies: list[list[int]] = field(default_factory=list)  # [board_id, posting_id] job texts still to fetch
    heads: list[int] = field(default_factory=list)  # boards whose sitemap was partial: a list page is next
    totals: dict[str, int] = field(default_factory=dict)  # board_id -> the list total last seen

    @classmethod
    def of(cls, value: object) -> Gate:
        if not isinstance(value, dict):
            return cls()
        known = {f.name for f in dataclasses.fields(cls)}
        try:
            return cls(**{k: v for k, v in value.items() if k in known})
        except TypeError:
            return cls()


def load_gates(conn: sqlite3.Connection) -> dict[str, Gate]:
    """Every data center's kept state. A value that cannot be read starts that data center over at the canary."""
    row = conn.execute("SELECT value FROM pipeline_meta WHERE key = ?", (STATE_KEY,)).fetchone()
    try:
        stored = json.loads(row[0]) if row else {}
    except ValueError:
        stored = {}
    return {dc: Gate.of(v) for dc, v in stored.items()} if isinstance(stored, dict) else {}


def _save_gates(conn: sqlite3.Connection, gates: dict[str, Gate]) -> None:
    with atomic(conn, "workday_gate"):
        conn.execute("INSERT INTO pipeline_meta (key, value) VALUES (?, ?) "
                     "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                     (STATE_KEY, json.dumps({dc: dataclasses.asdict(g) for dc, g in sorted(gates.items())},
                                            sort_keys=True)))


# --- the boards and their tiers --------------------------------------------------------------------------------------

@dataclass(frozen=True)
class SweepBoard:
    board_id: int
    company_id: int
    company: str
    dc: str
    token: str
    fitting: int  # fitting postings first seen in the last fit_days days
    last_read_at: str | None  # the last try, good or not
    last_good_at: str | None = None  # the last good read

    @property
    def tier(self) -> str:
        return "A" if self.fitting > 0 else "B"

    @property
    def host(self) -> str:
        tenant, dc = self.token.split("/")[0].split(".")
        return f"{tenant}.{dc}.myworkdayjobs.com"


def fitting_counts(conn: sqlite3.Connection, now: str, cfg: CrawlConfig) -> dict[int, int]:
    """Fitting postings (as the job list reads one, `source_health`'s predicate) first seen in the last `fit_days`
    days, per active Workday board of a gated data center that has any. Reads only; a few seconds on the live store,
    so `run_sweep` keeps the answer for the UTC day (`refresh_tiers`)."""
    from outreach.pipeline.source_health import FITS_SQL  # the pipeline builds on the crawler: import at use

    gate = cfg.workday_gate
    if not gate.gated:
        return {}
    ids = [r[0] for r in conn.execute(
        f"SELECT b.board_id FROM board b WHERE b.active = 1 AND b.ats = 'workday' "
        f"AND {WORKDAY_DC_SQL} IN (SELECT value FROM json_each(?))", (json.dumps(list(gate.gated)),))]
    version = conn.execute("SELECT ruleset_version FROM ruleset WHERE is_current = 1").fetchone()
    if not ids or version is None:
        return {}
    rows = conn.execute(
        f"SELECT p.board_id, COUNT(*) FROM json_each(:ids) j CROSS JOIN posting p ON p.board_id = j.value "
        f"AND COALESCE(p.list_at, p.first_seen_at) >= :since CROSS JOIN decision d ON d.posting_id = p.posting_id "
        f"AND d.ruleset_version = :version AND {FITS_SQL} GROUP BY p.board_id",
        {"ids": json.dumps(ids), "since": add_seconds(now, -gate.fit_days * 86400), "version": version[0]}).fetchall()
    return {b: n for b, n in rows}


def _cached_fitting(conn: sqlite3.Connection, now: str) -> dict[int, int] | None:
    row = conn.execute("SELECT value FROM pipeline_meta WHERE key = ?", (TIERS_KEY,)).fetchone()
    try:
        kept = json.loads(row[0]) if row else None
    except ValueError:
        return None
    if not isinstance(kept, dict) or kept.get("day") != now[:10] or not isinstance(kept.get("fitting"), dict):
        return None
    return {int(b): int(n) for b, n in kept["fitting"].items()}


def refresh_tiers(conn: sqlite3.Connection, now: str, cfg: CrawlConfig) -> dict[int, int]:
    """The fitting counts for `now`'s UTC day: kept ones, else counted and kept (`pipeline_meta` under `workday_tiers`)."""
    kept = _cached_fitting(conn, now)
    if kept is not None:
        return kept
    counts = fitting_counts(conn, now, cfg)
    with atomic(conn, "workday_tiers"):
        conn.execute("INSERT INTO pipeline_meta (key, value) VALUES (?, ?) "
                     "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                     (TIERS_KEY, json.dumps({"day": now[:10], "fitting": counts}, sort_keys=True)))
    return counts


def sweep_boards(conn: sqlite3.Connection, now: str, cfg: CrawlConfig,
                 fitting: dict[int, int] | None = None) -> dict[str, list[SweepBoard]]:
    """The active Workday boards of live companies on each gated data center, best first: tier A (a fitting job first
    seen in the last `fit_days` days) by fitting jobs, then tier B, each by board id. `fitting` is the counts to use;
    None takes the ones kept for today, else counts them. Reads only."""
    gate = cfg.workday_gate
    if not gate.gated:
        return {}
    if fitting is None:
        fitting = _cached_fitting(conn, now)
        if fitting is None:
            fitting = fitting_counts(conn, now, cfg)
    rows = conn.execute(
        f"SELECT b.board_id, b.company_id, c.name, {WORKDAY_DC_SQL} AS dc, b.token, b.last_read_at, "
        f"b.last_good_read_at "
        f"FROM board b JOIN company c ON c.company_id = b.company_id "
        f"WHERE {_LIVE} AND b.ats = 'workday' AND {WORKDAY_DC_SQL} IN (SELECT value FROM json_each(?))",
        (json.dumps(list(gate.gated)),)).fetchall()
    found = [SweepBoard(r[0], r[1], r[2], r[3], r[4], fitting.get(r[0], 0), r[5], r[6]) for r in rows
             if "/" in r[4] and r[4].split("/")[0].count(".") == 1]  # else not a tenant.wdN/site token
    found.sort(key=lambda b: (b.fitting == 0, -b.fitting, b.board_id))
    out: dict[str, list[SweepBoard]] = {}
    for b in found:
        out.setdefault(b.dc, []).append(b)
    return out


# --- what the health view shows ---------------------------------------------------------------------------------------

@dataclass(frozen=True)
class GateTimes:
    """What the canary and sweep do next at one gated data center, and when, by their own rules (`gate_times`). Each
    is canonical UTC, never before the moment asked about, and None when it is not planned."""
    next_at: str | None = None  # the next request: `now` when it is due and the next tick sends it
    jobs_at: str | None = None  # the canary's next list page, the first read that can bring new jobs
    opens_at: str | None = None  # the earliest the canary can open it, if every answer from now on is good
    gives_up_at: str | None = None  # when the last give-up day ends before another try: no request comes before it


@dataclass(frozen=True)
class GateView:
    """One gated data center as Knock's job sources health shows it. `state`: closed (the switch is off or the canary
    has not started: `until` says when it starts, None when the switch is off), canary (`good_days` of `canary_days`
    so far), open, shut (until `until`) or given_up."""
    dc: str
    state: str
    good_days: int
    canary_days: int
    until: str | None
    boards: int
    tier_a: int
    requests_week: int
    last_at: str | None
    last_why: str
    last_good: bool | None
    times: GateTimes


def _week_requests(conn: sqlite3.Connection, dc: str, now: str) -> int:
    return conn.execute("SELECT COUNT(*) FROM workday_request WHERE dc = ? AND who IN ('canary', 'sweep') AND at > ?",
                        (dc, add_seconds(now, -7 * 86400))).fetchone()[0]


def _closed_until(gate: WorkdayGate) -> str | None:
    if gate.enabled is False or gate.canary_from is None:
        return None
    starts = [gate.canary_from] + ([gate.enabled] if isinstance(gate.enabled, datetime) else [])
    return _fmt(max(starts))


def gate_state(g: Gate, gate: WorkdayGate, now: str) -> tuple[str, str | None]:
    """One gated data center's `(state, until)` at `now`, as `GateView` words them."""
    if g.phase == "given_up":
        return "given_up", None
    if not gate.on(_aware(now)):
        return "closed", _closed_until(gate)
    if g.phase == "shut" and g.shut_until and g.shut_until > now:
        return "shut", g.shut_until
    return ("open" if g.phase == "open" else "canary"), None


def gate_times(g: Gate, dc: str, cfg: CrawlConfig, now: str) -> GateTimes:
    """When `_Run.canary` and `_Run.sweep` ask data center `dc` next, and what a good run of answers leads to. A tick
    sends each one within its 5 minutes. Reads nothing: the gate's kept state, the config and the clock."""
    gate = cfg.workday_gate
    state, until = gate_state(g, gate, now)
    if state == "given_up" or (state == "closed" and until is None):
        return GateTimes()
    quiet = cfg.quiet_host(f"any.{dc}.myworkdayjobs.com", _aware(now))
    start = max([now] + ([until] if until else []) + ([_fmt(quiet[1])] if quiet else []))
    if state == "open":
        return GateTimes(next_at=max(start, add_seconds(g.last_at, gate.gap_s)) if g.last_at else start)
    listing = None  # a round under way: its list page is next (a round older than a day lapses)
    if g.robots_at is not None and g.robots_at > add_seconds(start, -86400):
        listing = max(start, add_seconds(g.robots_at, gate.canary_gap_s))
    elif start[:10] == g.round_day or start[:10] in g.passes:
        start = _day_end(_parse(start).date())
    first = listing or start
    days = [d.isoformat() for d in gate.give_up_days]
    if days and g.last_good is False and all(g.checks.get(d, True) for d in days):
        ends = _day_end(gate.give_up_days[-1])
        if ends <= first:
            return GateTimes(gives_up_at=max(now, ends))
    page = listing or add_seconds(start, gate.canary_gap_s)
    jobs_at, passes = page, {*g.passes, page[:10]}
    while len(passes) < gate.canary_days:
        page = add_seconds(_day_end(_parse(page).date()), gate.canary_gap_s)
        passes.add(page[:10])
    return GateTimes(next_at=first, jobs_at=jobs_at, opens_at=page)


def gate_views(conn: sqlite3.Connection, now: str, cfg: CrawlConfig) -> list[GateView]:
    """Each gated data center's state at `now`, in canary order. Reads only."""
    gate = cfg.workday_gate
    if not gate.gated:
        return []
    gates = load_gates(conn)
    boards = sweep_boards(conn, now, cfg)
    out = []
    for dc in gate.gated:
        g = gates.get(dc, Gate())
        mine = boards.get(dc, [])
        state, until = gate_state(g, gate, now)
        out.append(GateView(dc=dc, state=state, good_days=len(g.passes) if state == "canary" else 0,
                            canary_days=gate.canary_days, until=until, boards=len(mine),
                            tier_a=sum(1 for b in mine if b.tier == "A"), requests_week=_week_requests(conn, dc, now),
                            last_at=g.last_at, last_why=g.last_why, last_good=g.last_good,
                            times=gate_times(g, dc, cfg, now)))
    return out


# --- cookies -----------------------------------------------------------------------------------------------------------

class Cookies:
    """A cookie jar per Workday host (`__cf_bm`, `_cfuvid` and whatever else the host sets), kept across runs, as any
    HTTP client keeps cookies: each until its Expires or Max-Age, one with neither for `SESSION_COOKIE_S`."""

    def __init__(self, jar: dict[str, dict[str, list]] | None = None):
        self.jar: dict[str, dict[str, list]] = jar or {}  # host -> name -> [value, expires_at]

    @classmethod
    def load(cls, conn: sqlite3.Connection) -> Cookies:
        row = conn.execute("SELECT value FROM pipeline_meta WHERE key = ?", (COOKIE_KEY,)).fetchone()
        try:
            jar = json.loads(row[0]) if row else {}
        except ValueError:
            jar = {}
        return cls(jar if isinstance(jar, dict) else {})

    def save(self, conn: sqlite3.Connection, now: str) -> None:
        self.drop_expired(now)
        with atomic(conn, "workday_cookies"):
            conn.execute("INSERT INTO pipeline_meta (key, value) VALUES (?, ?) "
                         "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                         (COOKIE_KEY, json.dumps(self.jar, sort_keys=True)))

    def drop_expired(self, now: str) -> None:
        for host in list(self.jar):
            kept = {n: v for n, v in self.jar[host].items() if isinstance(v, list) and len(v) == 2 and v[1] > now}
            if kept:
                self.jar[host] = kept
            else:
                del self.jar[host]

    def header(self, host: str, now: str) -> str:
        """The Cookie header for `host` at `now`, '' when it has none."""
        return "; ".join(f"{n}={v[0]}" for n, v in sorted(self.jar.get(host, {}).items()) if v[1] > now)

    def take(self, host: str, set_cookie: str, now: str) -> None:
        """Keep the cookies of a `set-cookie` header (several lines when the answer set several)."""
        for line in set_cookie.split("\n"):
            parts = [p.strip() for p in line.split(";")]
            if not parts or "=" not in parts[0]:
                continue
            name, value = (s.strip() for s in parts[0].split("=", 1))
            if not name or len(value) > 4096:
                continue
            expires = add_seconds(now, SESSION_COOKIE_S)
            max_age = None
            for attr in parts[1:]:
                key, _, val = attr.partition("=")
                key = key.strip().lower()
                if key == "max-age" and val.strip().lstrip("-").isdigit():
                    max_age = int(val.strip())
                elif key == "expires" and max_age is None:
                    try:
                        expires = _fmt(email.utils.parsedate_to_datetime(val.strip()))
                    except (TypeError, ValueError):
                        pass
            if max_age is not None:
                expires = add_seconds(now, max_age)
            cookies = self.jar.setdefault(host, {})
            if expires <= now:
                cookies.pop(name, None)
            elif name in cookies or len(cookies) < _COOKIES_PER_HOST:
                cookies[name] = [value, expires]
            if not cookies:
                self.jar.pop(host, None)


class CookieClient:
    """The raw client with each Workday host's cookies sent and kept. Any other host passes through untouched."""

    def __init__(self, inner: HttpClient, cookies: Cookies, now_fn: Callable[[], str]):
        self.inner, self.cookies, self.now_fn = inner, cookies, now_fn

    def _send(self, url: str, headers: Mapping[str, str] | None, call: Callable[[dict], Response]) -> Response:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        if workday_dc(host) is None:
            return call(dict(headers or {}))
        sent = {k: v for k, v in (headers or {}).items() if k.lower() != "cookie"}
        jar = self.cookies.header(host, self.now_fn())
        if jar:
            sent["Cookie"] = jar
        resp = call(sent)
        if resp.headers.get("set-cookie"):
            self.cookies.take(host, resp.headers["set-cookie"], self.now_fn())
        return resp

    def get(self, url: str, headers: Mapping[str, str] | None = None, *, follow_redirects: bool = False,
            max_bytes: int | None = None) -> Response:
        extra = {} if max_bytes is None else {"max_bytes": max_bytes}
        return self._send(url, headers, lambda h: self.inner.get(url, h, follow_redirects=follow_redirects, **extra))

    def post(self, url: str, body: bytes, headers: Mapping[str, str] | None = None) -> Response:
        return self._send(url, headers, lambda h: self.inner.post(url, body, h))

    def download(self, url: str, dest: Path, headers: Mapping[str, str] | None = None) -> int:
        return self.inner.download(url, dest, headers)


# --- one request, judged ------------------------------------------------------------------------------------------------

class _Refused(HostTripped):
    """The data center refused: a 429, a cf-mitigated header, a 403 or a challenge page."""

    def __init__(self, dc: str, why: str, status: int):
        Exception.__init__(self, f"{dc} refused: {why}")
        self.bucket, self.dc, self.why, self.status = dc, dc, why, status


def refusal_of(resp: Response) -> str | None:
    """Why an answer is a refusal that shuts the data center, else None. A server error is a failure, not a refusal."""
    mitigated = resp.headers.get("cf-mitigated")
    if mitigated:
        return f"HTTP {resp.status}, cf-mitigated: {mitigated}"
    why = page_refusal(resp)
    return why if why is not None and resp.status < 500 else None


class _Watch:
    """The polite client as the canary and sweep use it: it counts what was sent and raises `_Refused` on a refusal,
    so no adapter can read a refusal as an error of one board."""

    def __init__(self, inner: HttpClient, dc: str):
        self.inner, self.dc, self.sent = inner, dc, 0

    def _judge(self, resp: Response) -> Response:
        why = refusal_of(resp)
        if why:
            raise _Refused(self.dc, why, resp.status)
        return resp

    def get(self, url: str, headers: Mapping[str, str] | None = None, *, follow_redirects: bool = False,
            max_bytes: int | None = None) -> Response:
        extra = {} if max_bytes is None else {"max_bytes": max_bytes}
        self.sent += 1
        return self._judge(self.inner.get(url, headers, follow_redirects=follow_redirects, **extra))

    def post(self, url: str, body: bytes, headers: Mapping[str, str] | None = None) -> Response:
        self.sent += 1
        return self._judge(self.inner.post(url, body, headers))

    def download(self, url: str, dest: Path, headers: Mapping[str, str] | None = None) -> int:
        raise FetchError("network", "the sweep downloads nothing")


class _Fixed:
    """The read the sweep already has, handed to `read_board` (no second request, no body fetch)."""

    def __init__(self, result: ReadResult):
        self.ats, self._result = "workday", result

    def list(self, token: str, validators: Validators) -> ReadResult:
        return self._result

    def body(self, token: str, job: JobRef) -> str | None:
        return None


# --- the reads ------------------------------------------------------------------------------------------------------------

def partial_sitemap(count: int, known_total: int | None) -> bool:
    """A Workday sitemap of `count` job addresses may be cut short: a round cap (100, 150, 200 and on) or fewer than
    the list total Knock last saw."""
    if count >= 100 and count % 50 == 0:
        return True
    return known_total is not None and count < known_total


def _known(conn: sqlite3.Connection, board: BoardRow) -> set[str]:
    return {native_id_of(r[0], board.ats, board.token)
            for r in conn.execute("SELECT source_key FROM posting WHERE board_id = ?", (board.board_id,))}


def _head_total(result: ReadResult) -> int | None:
    note = result.partial_note or ""
    words = note.split(" of ")
    if len(words) == 2 and words[1].split(" ")[0].isdigit():
        return int(words[1].split(" ")[0])
    return None


def _stop_at_known(result: ReadResult, known: set[str], run: int) -> ReadResult:
    """A head read kept up to the first `run` known jobs in a row (page 1 is newest first). Always partial."""
    if result.result != "ok":
        return result
    kept: list[JobRef] = []
    streak = 0
    for job in result.jobs:
        kept.append(job)
        streak = streak + 1 if job.native_id in known else 0
        if streak >= run:
            break
    note = f"{result.partial_note}; kept {len(kept)} up to {run} known in a row" if len(kept) < len(result.jobs) \
        else result.partial_note
    return dataclasses.replace(result, jobs=tuple(kept), partial=True, partial_note=note)


@dataclass
class SweepReport:
    """What one call did: the requests sent and, per data center, what happened in words."""
    on: bool = False
    requests: int = 0
    new: int = 0
    bodies: int = 0
    steps: dict[str, str] = field(default_factory=dict)
    opened: list[str] = field(default_factory=list)
    shut: list[str] = field(default_factory=list)
    gave_up: list[str] = field(default_factory=list)


class _Run:
    """One call of `run_sweep`: the store, the clients and the report."""

    def __init__(self, conn, polite: PoliteClient, cfg: CrawlConfig, run_id: int, now_fn, rules_cfg, combiner,
                 report: SweepReport):
        self.conn, self.polite, self.cfg, self.run_id, self.now_fn = conn, polite, cfg, run_id, now_fn
        self.rules_cfg, self.combiner, self.report = rules_cfg, combiner, report
        self.gate = cfg.workday_gate
        self.write_cfg = dataclasses.replace(cfg, detail_per_read=0)  # the sweep fetches texts one per step

    # The verdicts.
    def good(self, g: Gate, now: str, why: str) -> None:
        g.last_good, g.last_why = True, why

    def failed(self, g: Gate, now: str, why: str) -> None:
        g.last_good, g.last_why = False, why

    def shut(self, dc: str, g: Gate, now: str, why: str) -> None:
        hours = self.gate.shut_h[min(g.shuts, len(self.gate.shut_h) - 1)]
        g.shuts += 1
        g.phase, g.shut_until = "shut", add_seconds(now, hours * 3600)
        g.passes, g.robots_at, g.round_day = [], None, now[:10]
        self.failed(g, now, why)
        self.report.shut.append(dc)
        self.report.steps[dc] = f"refused ({why}): shut until {g.shut_until}"

    def give_up(self, dc: str, g: Gate, now: str, boards: list[SweepBoard]) -> None:
        g.phase, g.gave_up_at = "given_up", now
        g.bodies, g.heads, g.robots_at = [], [], None
        self.report.gave_up.append(dc)
        self.report.steps[dc] = "given up: still refused on every give-up day"
        if not boards:
            return
        best = boards[0]
        days = ", ".join(d.strftime("%b %-d") for d in self.gate.give_up_days)
        tier_a = sum(1 for b in boards if b.tier == "A")
        reason = (f"Workday {dc} still refused Knock on {days}, so Knock stopped reading its {len(boards)} boards "
                  f"({tier_a} with fitting jobs) for good. Job alerts carry them now: set up an employer job alert "
                  f"for each board that matters, starting with {best.company}.")
        with atomic(self.conn, "workday_gave_up"):
            self.conn.execute(
                "INSERT INTO review_item(kind, company_id, board_id, reason, evidence_key, raised_by, created_at) "
                "VALUES ('flagged', ?, ?, ?, ?, 'crawler', ?) ON CONFLICT DO NOTHING",
                (best.company_id, best.board_id, reason, f"workday-gave-up:{dc}", now))

    # One request, inside the gate pass, logged; returns what `act` returned, or the exception's kind.
    def send(self, dc: str, who: str, act: Callable[[_Watch], object]):
        watch = _Watch(self.polite, dc)
        with gate_pass(dc, who):
            try:
                return act(watch), watch.sent
            except HostTripped as e:  # a refusal (_Refused), or quiet, switched off or a breaker: nothing was sent
                return e, watch.sent
            except Exception as e:  # no answer, or an answer that is not what was asked for: a failure
                return e, watch.sent

    def checkpoints(self, dc: str, g: Gate, now: str, boards: list[SweepBoard]) -> None:
        if g.phase == "given_up":
            return
        for d in self.gate.give_up_days:
            key = d.isoformat()
            if key in g.checks:
                continue
            if now < _day_end(d):
                break
            g.checks[key] = g.phase != "open" and g.last_good is False
        days = [d.isoformat() for d in self.gate.give_up_days]
        if days and all(g.checks.get(d) for d in days):
            self.give_up(dc, g, now, boards)

    # The canary.
    def canary(self, dc: str, g: Gate, now: str, best: SweepBoard) -> int:
        today = now[:10]
        if g.robots_at is not None and g.robots_at <= add_seconds(now, -86400):
            g.robots_at = None  # a round that never finished: it lapses
        if g.robots_at is not None:
            if now < add_seconds(g.robots_at, self.gate.canary_gap_s):
                self.report.steps[dc] = "canary: waiting for the list page"
                return 0
            return self.canary_head(dc, g, now, best)
        if g.round_day == today or today in g.passes:
            self.report.steps[dc] = "canary: done for today"
            return 0
        got, sent = self.send(dc, "canary", lambda w: w.get(f"https://{best.host}/robots.txt"))
        if isinstance(got, HostTripped) and not isinstance(got, _Refused):
            self.report.steps[dc] = f"canary: not sent ({got})"
            return sent
        g.last_at, g.round_day = now, today
        if isinstance(got, _Refused):
            self.shut(dc, g, now, f"robots.txt: {got.why}")
        elif isinstance(got, Exception) or got.status != 200:
            why = f"robots.txt: {got}" if isinstance(got, Exception) else f"robots.txt: HTTP {got.status}"
            self.failed(g, now, why)
            self.report.steps[dc] = f"canary failed ({why}); tried again tomorrow"
        else:
            g.robots_at = now
            self.good(g, now, "robots.txt answered")
            self.report.steps[dc] = "canary: robots.txt good"
        return sent

    def canary_head(self, dc: str, g: Gate, now: str, best: SweepBoard) -> int:
        board = load_board(self.conn, best.board_id)
        got, sent = self.send(dc, "canary", lambda w: WorkdayAdapter(w, today=_aware(now).date()).head(board.token))
        if isinstance(got, HostTripped) and not isinstance(got, _Refused):
            self.report.steps[dc] = f"canary: not sent ({got})"
            return sent
        g.last_at, g.robots_at = now, None
        if isinstance(got, _Refused):
            self.shut(dc, g, now, f"list page: {got.why}")
            return sent
        if isinstance(got, Exception) or got.result == "error":
            why = f"list page: {got if isinstance(got, Exception) else got.error}"
            self.failed(g, now, why)
            self.report.steps[dc] = f"canary failed ({why}); tried again tomorrow"
            return sent
        self.keep_head(g, board, got, now)
        if now[:10] not in g.passes:
            g.passes.append(now[:10])
        self.good(g, now, f"canary good on {len(g.passes)} of {self.gate.canary_days} days")
        self.report.steps[dc] = f"canary good ({len(g.passes)} of {self.gate.canary_days} days)"
        if len(g.passes) >= self.gate.canary_days:
            g.phase, g.opened_at, g.shuts, g.passes = "open", now, 0, []
            self.report.opened.append(dc)
            self.report.steps[dc] = "canary passed: open"
        return sent

    # The sweep.
    def sweep(self, dc: str, g: Gate, now: str, boards: list[SweepBoard]) -> int:
        if g.last_at is not None and now < add_seconds(g.last_at, self.gate.gap_s):
            self.report.steps[dc] = "open: waiting its turn"
            return 0
        if _week_requests(self.conn, dc, now) + len(self.polite.workday_log) >= self.gate.week_cap:
            self.report.steps[dc] = f"open: {self.gate.week_cap} requests this week, the cap"
            return 0
        while g.bodies:
            board_id, posting_id = g.bodies.pop(0)
            job = self.queued_job(board_id, posting_id)
            if job is not None:
                return self.body(dc, g, now, *job)
        while g.heads:
            board_id = g.heads.pop(0)
            if any(b.board_id == board_id for b in boards):
                return self.head(dc, g, now, load_board(self.conn, board_id))
        nxt = self.due(boards, now)
        if nxt is None:
            self.report.steps[dc] = "open: every board read on time"
            return 0
        return self.sitemap(dc, g, now, nxt)

    def due(self, boards: list[SweepBoard], now: str) -> SweepBoard | None:
        """The next board due: tier A first, best first; then tier B, the oldest good read first.

        Due counts from the last good read, so a board whose last tries were refused (the weeks before the quiet
        period) is due at once; a board tried in the last day waits a day, so a failing board is not asked every
        step."""
        def due_at(b: SweepBoard) -> bool:
            if b.last_read_at is not None and b.last_read_at > add_seconds(now, -86400):
                return False
            every = self.gate.tier_a_days if b.tier == "A" else self.gate.tier_b_days
            return b.last_good_at is None or b.last_good_at <= add_seconds(now, -every * 86400)
        tier_a = [b for b in boards if b.tier == "A" and due_at(b)]
        if tier_a:
            return tier_a[0]
        tier_b = sorted((b for b in boards if b.tier == "B" and due_at(b)),
                        key=lambda b: (b.last_good_at is not None, b.last_good_at or "", b.board_id))
        return tier_b[0] if tier_b else None

    def sitemap(self, dc: str, g: Gate, now: str, sb: SweepBoard) -> int:
        board = load_board(self.conn, sb.board_id)
        site = board.token.split("/")[1]
        url = f"https://{sb.host}/{site}/siteMap.xml"
        got, sent = self.send(dc, "sweep", lambda w: w.get(url, {"Accept": "application/xml"}))
        if isinstance(got, HostTripped) and not isinstance(got, _Refused):
            self.report.steps[dc] = f"open: not sent ({got})"
            return sent
        g.last_at = now
        if isinstance(got, _Refused):
            self.shut(dc, g, now, f"sitemap of {board.token}: {got.why}")
            return sent
        if isinstance(got, Exception) or got.status >= 500:
            why = f"sitemap of {board.token}: {got if isinstance(got, Exception) else f'HTTP {got.status}'}"
            self.failed(g, now, why)
            g.heads.append(board.board_id)
            self.report.steps[dc] = f"open: {why}; its list page is next"
            return sent
        self.good(g, now, f"sitemap of {board.token}")
        jobs, listed, why = self.sitemap_jobs(got, sb.host, site)
        if why or not jobs:
            g.heads.append(board.board_id)
            self.report.steps[dc] = f"open: sitemap of {board.token} {why or 'lists no job'}; its list page is next"
            return sent
        total = g.totals.get(str(board.board_id))
        partial = partial_sitemap(listed, total)
        if partial:
            result = ReadResult("ok", tuple(jobs), Validators(), http_status=200, partial=True,
                                partial_note=f"sitemap: {listed} addresses, maybe cut short (list total {total})")
            g.heads.append(board.board_id)
        else:
            result = ReadResult("ok", tuple(jobs), Validators(ids_fingerprint=ids_fingerprint(j.native_id for j in jobs)),
                                http_status=200)
        new = self.ingest(g, board, result, now)
        self.report.steps[dc] = (f"open: sitemap of {board.token}, {len(jobs)} jobs, {new} new"
                                 + (", partial: its list page is next" if partial else ""))
        return sent

    @staticmethod
    def sitemap_jobs(resp: Response, host: str, site: str) -> tuple[list[JobRef], int, str]:
        if resp.status != 200:
            return [], 0, f"answered HTTP {resp.status}"
        try:
            found = parse_sitemap(resp.body)
        except ValueError as e:
            return [], 0, f"could not be read ({e})"
        if found.index:
            return [], 0, "is a sitemap index"
        jobs = {}
        for entry in found.entries:
            if (urllib.parse.urlsplit(entry.loc).hostname or "").lower() != host:
                continue
            job = workday_job(entry.loc, site)
            if job is not None:
                jobs.setdefault(job.native_id, job)
        return list(jobs.values()), len(found.entries), ""

    def head(self, dc: str, g: Gate, now: str, board: BoardRow) -> int:
        got, sent = self.send(dc, "sweep", lambda w: WorkdayAdapter(w, today=_aware(now).date()).head(board.token))
        if isinstance(got, HostTripped) and not isinstance(got, _Refused):
            self.report.steps[dc] = f"open: not sent ({got})"
            return sent
        g.last_at = now
        if isinstance(got, _Refused):
            self.shut(dc, g, now, f"list page of {board.token}: {got.why}")
            return sent
        if isinstance(got, Exception):
            self.failed(g, now, f"list page of {board.token}: {got}")
            self.report.steps[dc] = f"open: list page of {board.token} failed ({got})"
            return sent
        self.good(g, now, f"list page of {board.token}")
        new = self.keep_head(g, board, got, now)
        self.report.steps[dc] = f"open: list page of {board.token}, {got.result}, {new} new"
        return sent

    def keep_head(self, g: Gate, board: BoardRow, result: ReadResult, now: str) -> int:
        """Store a head read (an error read is written as the error it is). Returns the new postings."""
        total = _head_total(result)
        if total is not None:
            g.totals[str(board.board_id)] = total
        result = _stop_at_known(result, _known(self.conn, board), self.gate.known_in_a_row)
        return self.ingest(g, board, result, now)

    def ingest(self, g: Gate, board: BoardRow, result: ReadResult, now: str) -> int:
        out = read_board(self.conn, board, _Fixed(result), run_id=self.run_id, now=now, cfg=self.write_cfg,
                         rules_cfg=self.rules_cfg, combiner=self.combiner)
        self.report.new += out.new
        if out.new:
            fresh = {r[0] for r in self.conn.execute(
                "SELECT posting_id FROM posting WHERE board_id = ? AND first_seen_at = ?", (board.board_id, now))}
            wanted = [pid for pid, _ in missing_body_ids(self.conn, board, 10_000) if pid in fresh]
            queued = {p for _, p in g.bodies}
            g.bodies += [[board.board_id, pid] for pid in wanted[:self.gate.bodies_per_read] if pid not in queued]
        return out.new

    def queued_job(self, board_id: int, posting_id: int) -> tuple[BoardRow, int, JobRef] | None:
        row = self.conn.execute(
            "SELECT p.source_key, p.title, p.url, p.location, p.country, p.posted_on FROM posting p "
            "LEFT JOIN posting_body pb ON pb.posting_id = p.posting_id "
            "WHERE p.posting_id = ? AND p.board_id = ? AND p.closed_at IS NULL AND pb.posting_id IS NULL",
            (posting_id, board_id)).fetchone()
        if row is None:
            return None
        board = load_board(self.conn, board_id)
        try:
            native = native_id_of(row[0], board.ats, board.token)
        except ValueError:
            return None
        return board, posting_id, JobRef(native, row[1], row[2], row[3], row[4], row[5], None)

    def body(self, dc: str, g: Gate, now: str, board: BoardRow, posting_id: int, job: JobRef) -> int:
        got, sent = self.send(dc, "sweep", lambda w: WorkdayAdapter(w).body(board.token, job))
        if isinstance(got, HostTripped) and not isinstance(got, _Refused):
            g.bodies.insert(0, [board.board_id, posting_id])
            self.report.steps[dc] = f"open: not sent ({got})"
            return sent
        g.last_at = now
        if isinstance(got, _Refused):
            g.bodies.insert(0, [board.board_id, posting_id])  # still wanted once the data center opens again
            self.shut(dc, g, now, f"job text: {got.why}")
            return sent
        if isinstance(got, Exception):
            self.failed(g, now, f"job text: {got}")
            self.report.steps[dc] = f"open: job text of posting {posting_id} failed ({got})"
            return sent
        self.good(g, now, "job text")
        if got and got.strip():
            with atomic(self.conn, "sweep_body"):
                before = stored_sha(self.conn, posting_id)
                if save_body(self.conn, posting_id, got) != before:
                    decide_postings(self.conn, [posting_id], batch=self.cfg.decide_batch, rules_cfg=self.rules_cfg,
                                    combiner=self.combiner)
            self.report.bodies += 1
        self.report.steps[dc] = f"open: job text of posting {posting_id}"
        return sent


def run_sweep(conn: sqlite3.Connection, client: HttpClient, *, cfg: CrawlConfig, run_id: int,
              now_fn: Callable[[], str], rules_cfg=None, combiner=None, clock: Callable[[], float] = time.monotonic,
              sleep: Callable[[float], None] = time.sleep) -> SweepReport:
    """One step of the canary and sweep: at most one request per gated data center, in canary order. `client` is the
    raw HTTP client (never the tick's polite client, so the tick's breakers and pauses stay its own). Writes the gate
    state, the reads, the cookies and the Workday log before it returns."""
    if conn.in_transaction:
        raise ValueError("the Workday sweep sends requests, so it must start with no transaction open")
    gate = cfg.workday_gate
    now = now_fn()
    report = SweepReport(on=bool(gate.gated) and gate.on(_aware(now)))
    if not gate.gated:
        return report
    fitting = refresh_tiers(conn, now, cfg)  # kept for the day, so the health view reads it at no cost, off or on
    if not report.on:
        return report
    gates = load_gates(conn)
    boards = sweep_boards(conn, now, cfg, fitting)
    cookies = Cookies.load(conn)
    polite = PoliteClient(CookieClient(client, cookies, now_fn), cfg, clock=clock, sleep=sleep,
                          wall=lambda: _aware(now_fn()))
    run = _Run(conn, polite, cfg, run_id, now_fn, rules_cfg, combiner, report)
    try:
        for dc in gate.gated:
            g = gates.setdefault(dc, Gate())
            mine = boards.get(dc, [])
            now = now_fn()
            try:
                run.checkpoints(dc, g, now, mine)
                if g.phase == "given_up":
                    report.steps.setdefault(dc, "given up")
                elif not mine:
                    report.steps[dc] = "no boards"
                elif cfg.quiet_host(mine[0].host, _aware(now)) is not None:
                    report.steps[dc] = "quiet"
                else:
                    if g.phase == "shut" and (g.shut_until is None or g.shut_until <= now):
                        g.phase, g.shut_until = "canary", None
                    if g.phase == "shut":
                        report.steps[dc] = f"shut until {g.shut_until}"
                    elif g.phase == "canary":
                        report.requests += run.canary(dc, g, now, mine[0])
                    else:
                        report.requests += run.sweep(dc, g, now, mine)
            finally:  # what was sent is kept even when a write after it failed, so nothing is sent twice
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                _save_gates(conn, gates)
                flush_workday_log(conn, polite.workday_log)
    finally:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        try:
            cookies.save(conn, now_fn())
            flush_workday_log(conn, polite.workday_log)
        except sqlite3.OperationalError as e:
            if not is_busy(e):
                raise
    return report


# --- the dry run -----------------------------------------------------------------------------------------------------------

class _DryClient:
    """Answers as Workday would if every request were good and nothing had changed: robots.txt, a sitemap and page 1
    of the list built from the open postings the store holds, and a short job text. Sends nothing anywhere."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self.sent: list[tuple[str, str, str]] = []  # (method, url, when): filled by the caller

    def _open(self, host: str, site: str) -> list[tuple[str, str]]:
        tenant, dc = host.split(".")[:2]
        token = f"{tenant}.{dc}/{site}"
        rows = self.conn.execute(
            "SELECT p.source_key, p.title FROM posting p JOIN board b ON b.board_id = p.board_id "
            "WHERE b.ats = 'workday' AND b.token = ? AND p.closed_at IS NULL ORDER BY p.first_seen_at DESC",
            (token,)).fetchall()
        return [(native_id_of(k, "workday", token), t) for k, t in rows]

    def get(self, url: str, headers=None, *, follow_redirects=False, max_bytes=None) -> Response:
        parts = urllib.parse.urlsplit(url)
        host, path = parts.hostname or "", parts.path
        if path == "/robots.txt":
            return Response(200, url, b"User-agent: *\nDisallow: /refreshFacet/\n", {})
        if path.lower().endswith("/sitemap.xml"):
            site = path.split("/")[1]
            locs = "".join(f"<url><loc>https://{host}/{site}{nid}</loc></url>" for nid, _ in self._open(host, site))
            return Response(200, url, f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{locs}</urlset>'
                            .encode(), {})
        return Response(200, url, json.dumps({"jobPostingInfo": {"jobDescription": "<p>dry run</p>"}}).encode(), {})

    def post(self, url: str, body: bytes, headers=None) -> Response:
        parts = [p for p in urllib.parse.urlsplit(url).path.split("/") if p]
        rows = self._open(urllib.parse.urlsplit(url).hostname or "", parts[3])
        page = [{"externalPath": nid, "title": t, "locationsText": "", "postedOn": "Posted 30+ Days Ago"}
                for nid, t in rows[:20]]
        return Response(200, url, json.dumps({"total": len(rows), "jobPostings": page, "facets": []}).encode(), {})

    def download(self, url, dest, headers=None) -> int:
        raise FetchError("network", "the dry run downloads nothing")


def dry_run(conn: sqlite3.Connection, cfg: CrawlConfig, start: str, days: int, *, step_s: int = 300,
            rules_cfg=None, combiner=None) -> list[str]:
    """What the canary and sweep would send from `start` for `days` days, one tick every `step_s` seconds, if every
    answer were good and nothing had changed: one line per request. Runs on an in-memory copy of `conn`'s store and
    sends nothing; `conn` is only read."""
    from outreach.rules import ruleset_version
    from outreach.store import start_job

    mem = sqlite3.connect(":memory:", isolation_level=None)  # autocommit, as the store's own connection
    conn.backup(mem)
    mem.row_factory = sqlite3.Row
    mem.execute("PRAGMA foreign_keys = ON")
    fake = _DryClient(mem)
    lines: list[str] = []
    clock = [_parse(start)]

    def now_fn() -> str:
        return _fmt(clock[0])

    class _Recording:
        def get(self, url, headers=None, *, follow_redirects=False, max_bytes=None):
            lines.append(f"{now_fn()} GET {url}")
            return fake.get(url, headers)

        def post(self, url, body, headers=None):
            lines.append(f"{now_fn()} POST {url}")
            return fake.post(url, body, headers)

        def download(self, url, dest, headers=None):
            return fake.download(url, dest, headers)

    run_id = start_job(mem, "read_boards", ruleset_version())
    end = clock[0] + timedelta(days=days)
    try:
        while clock[0] < end:
            run_sweep(mem, _Recording(), cfg=cfg, run_id=run_id, now_fn=now_fn, rules_cfg=rules_cfg,
                      combiner=combiner, sleep=lambda s: None)
            clock[0] += timedelta(seconds=step_s)
    finally:
        mem.close()
    return lines


def _plan_text(conn: sqlite3.Connection, cfg: CrawlConfig, start: str, days: int) -> list[str]:
    """The dry run as he reads it: the tiers per gated data center, the other data centers that go back to their
    normal reads when the quiet period ends, then each request the canary and sweep would send."""
    boards = sweep_boards(conn, start, cfg)
    out = [f"Tiers on {start[:10]} (tier A: a fitting job first seen in the last {cfg.workday_gate.fit_days} days):"]
    total_a = total_b = 0
    for dc in cfg.workday_gate.gated:
        mine = boards.get(dc, [])
        a = sum(1 for b in mine if b.tier == "A")
        total_a, total_b = total_a + a, total_b + len(mine) - a
        best = f", best board {mine[0].company} ({mine[0].token}, {mine[0].fitting} fitting)" if mine else ""
        out.append(f"  {dc}: {len(mine)} boards, tier A {a}, tier B {len(mine) - a}{best}")
    out.append(f"  all gated: tier A {total_a}, tier B {total_b}")
    rows = conn.execute(
        f"SELECT {WORKDAY_DC_SQL} AS dc, COUNT(*) FROM board b JOIN company c ON c.company_id = b.company_id "
        f"WHERE {_LIVE} AND b.ats = 'workday' AND {WORKDAY_DC_SQL} NOT IN (SELECT value FROM json_each(?)) "
        f"GROUP BY dc ORDER BY COUNT(*) DESC, dc", (json.dumps(list(cfg.workday_gate.gated)),)).fetchall()
    out.append("Back to normal reads when the quiet period ends (the tick, 20 s apart per data center): "
               + (", ".join(f"{dc} {n} boards" for dc, n in rows) or "none"))
    out.append(f"Canary and sweep requests, {start} for {days} days, if every answer were good:")
    out += [f"  {line}" for line in dry_run(conn, cfg, start, days)]
    return out


def main(argv: list[str] | None = None) -> int:
    """`python -m outreach.crawl.sweep --dry-run [--from 2027-01-06T00:00:00Z] [--days 3]`: what the canary and sweep
    would send, on an in-memory copy of the store (`OUTREACH_DB`, opened read only). Sends nothing and writes nothing,
    so it runs anywhere on a scratch store. The real canary and sweep run only inside the crawl tick."""
    import argparse
    import sys

    from outreach.crawl.config import load_crawl_config
    from outreach.store import db_path
    from outreach.store.db import guard
    from outreach.store.timefmt import iso_utc

    p = argparse.ArgumentParser(prog="python -m outreach.crawl.sweep", description=main.__doc__)
    p.add_argument("--dry-run", action="store_true", required=True, help="the only mode: nothing is sent")
    p.add_argument("--from", dest="start", default=None, help="the first moment (default: the canary's first day)")
    p.add_argument("--days", type=int, default=3)
    args = p.parse_args(argv)
    cfg = load_crawl_config()
    start = iso_utc(args.start) if args.start else _fmt(cfg.workday_gate.canary_from)
    path = db_path()
    guard(path)  # the live store only from the live checkout
    conn = sqlite3.connect(f"file:{urllib.parse.quote(path)}?mode=ro", uri=True)
    try:
        conn.row_factory = sqlite3.Row
        for line in _plan_text(conn, cfg, start, max(1, args.days)):
            print(line)
    finally:
        conn.close()
    sys.stdout.flush()
    return 0


def describe(report: SweepReport) -> dict:
    """The report as plain data for the tick's job summary."""
    return dataclasses.asdict(report)


def error_text(e: BaseException) -> str:
    return describe_error(e)


if __name__ == "__main__":
    raise SystemExit(main())
