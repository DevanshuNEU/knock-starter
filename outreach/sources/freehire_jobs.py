"""Jobs from freehire.me for the companies whose own board Knock cannot read right now (his yes, Dec 26).

The freehire reader (`freehire.py`) takes only the board from a posting, since the crawler reads the board itself. While
Workday is quiet or refuses Knock, and while iCIMS is down, nothing reads those boards, so this pass takes the job too.
Same API, same terms (free without a key for "your own job search"), nothing about him in a request.

Which boards wait (`waiting_boards`): an active board of a live company on

- Workday, while its host is in a `[quiet_until]` period, its gated data center has not passed its test (or has, and the
  sweep has not read the board since), or its last read was refused;
- iCIMS, while its reader is switched off or its last read failed;

less each company Knock reads well on another careers system (`source_health.covered`): its jobs come in there.

freehire's `external_id` is the board's own address and the board's own job id
(`nvidia.wd5.myworkdayjobs.com/Site:/job/Place/Title_JR1`, `careers.amd.com:123`), so a job is stored on its board
under the source key the board itself gives it, through the crawler's own insert, rules and reader. That is what makes
the hand-over safe: when the board reads again, a job it lists is the same posting, and one it no longer lists closes
as any gone job does. A partial read closes nothing.

A job is left out when Knock has it: the same source key; the same requisition on its board; the same title anywhere with
the requisition in its address, since one employer can be two company records; or the same title and place open at the
company (or a company merged with it) on another board. Two requisition numbers are two jobs, though, whatever the title:
on one board always, and on another board when the numbers are of the same kind. A known job a board had closed reopens when freehire saw it open after that.

The full description is stored when freehire gives one. A stub (`short_text`) is not: the job is then decided from its
title and place, and the crawler fetches the text once the board reads again. The link is the employer's own page. This
module sends requests to freehire.me only and never follows a redirect: it never opens a job's page.

Still open (`_confirm`): a job a pass shows is open as of `seen_at`, when freehire last saw it on the employer's board. A
job no pass has shown for `confirm_after_days` is asked about by itself; when freehire says the employer took it down it
closes as `gone_from_board`, which the board undoes by listing it. Any other answer changes nothing, and the job list
shows how long ago it was seen.

A whole pass is read before the first job is written, and any page that fails ends it with `FreehireError` and nothing
written: error is not empty. The writes are short batches, and a posting is never stored without its `freehire_job` row.
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
import tomllib
import urllib.parse
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from outreach.crawl.base import JobRef
from outreach.crawl.boardstate import load_board
from outreach.crawl.cadence import add_seconds
from outreach.crawl.comeback import live_config
from outreach.crawl.config import CrawlConfig, load_crawl_config
from outreach.crawl.decisions import decide_postings
from outreach.crawl.ingest import seen_gap_s
from outreach.crawl.bodies import save_body
from outreach.crawl.postings import REOPENABLE, DiffPlan, close_postings, source_key, write_postings
from outreach.crawl.row_clock import repost_key
from outreach.crawl.sweep import Gate, gate_state, load_gates
from outreach.net import FetchError, HttpClient, Response
from outreach.pipeline.source_health import cause, covered
from outreach.ranking.common import canonical_ids
from outreach.rules import RulesetNotCurrent
from outreach.sources.freehire import CONFIG_PATH, FreehireError
from outreach.store import atomic
from outreach.store.timefmt import ISO_FMT, iso_utc

__all__ = ["STATE_KEY", "FillConfig", "FillReport", "Lead", "load_fill_config", "waiting_boards", "read_lead",
           "search_pages", "fill"]

STATE_KEY = "freehire_jobs"  # pipeline_meta: when the last pass and the last full pass ended well
HOST = "freehire.me"
PAGE = 100  # the API's cap
_DAY = 86400
_RETRY_S = 30  # one page that got no answer or a server error is asked once more after this long
_WORKDAY = ".myworkdayjobs.com"


@dataclass(frozen=True)
class FillConfig:
    enabled: bool
    search_url: str
    job_url: str
    window_days: int
    full_every_days: int
    overlap_days: int
    interval_s: float
    max_pages: int
    confirm_after_days: int
    confirm_per_run: int
    short_text: int
    countries: tuple[str, ...]
    categories: tuple[str, ...]
    sources: dict[str, str] = field(hash=False)  # freehire source name -> board.ats

    def __post_init__(self):
        for url in (self.search_url, self.job_url):
            if urllib.parse.urlsplit(url).hostname != HOST:
                raise ValueError(f"{url} is not on {HOST}")
        if not 1 <= self.max_pages <= 34:
            raise ValueError(f"max_pages {self.max_pages} is outside 1 to 34: past 3,400 jobs the order breaks")
        if min(self.window_days, self.full_every_days, self.confirm_after_days) < 1 or self.interval_s < 1:
            raise ValueError("window_days, full_every_days, confirm_after_days and interval_s are at least 1")


def load_fill_config(path: Path = CONFIG_PATH) -> FillConfig:
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    jobs = dict(data["jobs"])
    return FillConfig(countries=tuple(data["countries"]), categories=tuple(data["categories"]),
                      sources=dict(jobs.pop("sources")), **jobs)


@dataclass
class FillReport:
    boards: int = 0  # boards waiting
    pages: int = 0
    full: bool = False  # a full pass of `window_days`
    listed: int = 0  # jobs freehire listed for the waiting boards
    known: int = 0  # of them, already in Knock on their board
    elsewhere: int = 0  # already in Knock on another board
    new: int = 0
    reopened: int = 0
    stubs: int = 0  # new, with no usable description
    asked: int = 0  # jobs asked about by themselves
    closed: int = 0  # of them, taken down by the employer
    companies: dict[str, int] = field(default_factory=dict)  # company -> new postings


@dataclass(frozen=True)
class Lead:
    """One freehire job on a board Knock has."""
    board_id: int
    job: JobRef
    slug: str
    seen_at: str | None  # when freehire last saw it on the employer's board


# --- the boards -------------------------------------------------------------------------------------------------------

def _aware(now: str) -> datetime:
    return datetime.strptime(now, ISO_FMT).replace(tzinfo=timezone.utc)


def waiting_boards(conn: sqlite3.Connection, now: str, cfg: CrawlConfig,
                   ats: Iterable[str] = ("workday", "icims")) -> dict[tuple[str, str], int]:
    """`(ats, token in lower case) -> board_id` for each board that waits (module docstring). Reads only."""
    at, gate = _aware(now), cfg.workday_gate
    gates = load_gates(conn)
    out: dict[tuple[str, str], int] = {}
    for board_id, kind, token, last_read, error, last_read_at in conn.execute(
            "SELECT b.board_id, b.ats, b.token, b.last_read, b.last_error, b.last_read_at FROM board b "
            "JOIN company c ON c.company_id = b.company_id WHERE b.active = 1 AND c.merged_into IS NULL "
            "AND c.status NOT IN ('closed', 'removed') AND b.ats IN (SELECT value FROM json_each(?)) "
            "ORDER BY b.board_id DESC", (json.dumps(sorted(set(ats))),)):
        failed = last_read == "error"
        if kind == "workday":
            host = f"{token.split('/')[0].lower()}{_WORKDAY}"
            dc = cfg.gated_dc(host)
            g = gates.get(dc, Gate()) if dc else None
            shut = g is not None and (gate_state(g, gate, now)[0] != "open"
                                      or last_read_at is None or last_read_at < (g.opened_at or ""))
            waits = shut or cfg.quiet_host(host, at) is not None or (failed and cause(error) == "refused")
        else:
            waits = failed or not cfg.reads(kind)
        if waits:
            out[(kind, token.lower())] = board_id
    elsewhere = covered(conn, out.values(), now)
    return {key: board_id for key, board_id in out.items() if board_id not in elsewhere}


# --- one freehire job ---------------------------------------------------------------------------------------------------

_ICIMS_ID = re.compile(r"[A-Za-z0-9_-]+")


def _text(value: object) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _time(value: object) -> str | None:
    try:
        return iso_utc(value) if isinstance(value, str) else None
    except ValueError:
        return None


def read_lead(row: dict, boards: dict[tuple[str, str], int], cfg: FillConfig) -> Lead | None:
    """The lead a freehire row is, or None when it is closed, has no title or names no waiting board."""
    ats = cfg.sources.get(row.get("source"))
    address, colon, native = (row.get("external_id") if isinstance(row.get("external_id"), str) else "").partition(":")
    title, slug = _text(row.get("title")), _text(row.get("public_slug"))
    if ats is None or not colon or not title or not slug or row.get("closed_at"):
        return None
    token = address.replace(_WORKDAY, "", 1) if ats == "workday" else address
    board_id = boards.get((ats, token.lower()))
    if board_id is None or not (native.startswith("/job/") if ats == "workday" else _ICIMS_ID.fullmatch(native)):
        return None
    # The older of the two: some boards restate their date on every crawl, and freehire says when it first saw the job.
    dates = [t for t in (_time(row.get("posted_at")), _time(row.get("created_at"))) if t]
    posted = min(dates, default=None)
    countries = row.get("countries") if isinstance(row.get("countries"), list) else []
    body = row.get("description").strip() if isinstance(row.get("description"), str) else ""
    url = f"https://{address}{native}" if ats == "workday" else f"https://{address}/jobs/{native}?icims=1&lang=en-us"
    return Lead(board_id=board_id, slug=slug, seen_at=_time(row.get("last_seen_at")), job=JobRef(
        native_id=native, title=title, url=url, location=_text(row.get("location")),
        country="US" if countries == ["us"] else None, posted_on=posted[:10] if posted else None,
        # Workday gives a day only, as its own reader stores it; an iCIMS date sorts the list only as a time.
        posted_at=None if ats == "workday" else posted, body=body if len(body) >= cfg.short_text else None))


# --- the requests -----------------------------------------------------------------------------------------------------------

class _Api:
    """GETs to freehire.me, `interval_s` apart. One retry for no answer or a server error; a refusal ends the pass."""

    def __init__(self, client: HttpClient, cfg: FillConfig, sleep: Callable[[float], None]):
        self.client, self.cfg, self.sleep, self.sent = client, cfg, sleep, 0

    def get(self, url: str) -> Response:
        if urllib.parse.urlsplit(url).hostname != HOST:
            raise ValueError(f"{url} is not on {HOST}")
        for last in (False, True):
            if self.sent:
                self.sleep(self.cfg.interval_s)
            self.sent += 1
            try:
                resp = self.client.get(url)
                if resp.status < 500:
                    return resp
                why = f"HTTP {resp.status}"
            except FetchError as e:
                why = str(e)
            if last:
                raise FreehireError(f"{url}: {why}")
            self.sleep(_RETRY_S)
        raise AssertionError("unreachable")

    def body(self, url: str) -> dict:
        resp = self.get(url)
        if resp.status != 200:
            raise FreehireError(f"{url}: HTTP {resp.status}")
        try:
            got = resp.json()
        except ValueError as e:
            raise FreehireError(f"{url}: {e}") from e
        if not isinstance(got, dict):
            raise FreehireError(f"{url}: not an object")
        return got


def search_pages(api: _Api, cfg: FillConfig, source: str, category: str, days: int) -> Iterable[list[dict]]:
    """Each page of one source's US jobs in one category that freehire first recorded in the last `days` days, newest
    first. One category at a time keeps each list short: past about 3,400 jobs freehire's order breaks and its pages
    repeat some jobs and leave others out (seen 2026-12-26). A page can hold a few rows under the cap with more pages
    after it, so only the total, or an empty page, ends the list; a list longer than `max_pages` ends the pass."""
    for number in range(cfg.max_pages):
        url = cfg.search_url + "?" + urllib.parse.urlencode({
            "countries": ",".join(cfg.countries), "category": category, "source": source,
            "open_within_days": days, "sort": "created_at", "order": "desc", "limit": PAGE, "offset": number * PAGE,
            "description_format": "text"})
        got = api.body(url)
        data, meta = got.get("data"), got.get("meta") if isinstance(got.get("meta"), dict) else {}
        if not isinstance(data, list):
            raise FreehireError(f"{url}: no data list in the answer")
        if meta.get("ignored_params") or meta.get("ignored_values"):  # a dropped filter would read as a broad result
            raise FreehireError(f"{url}: a filter was ignored: {meta.get('ignored_params') or meta['ignored_values']}")
        yield [row for row in data if isinstance(row, dict)]
        total = meta.get("total")
        if not data or (isinstance(total, int) and (number + 1) * PAGE >= total):
            return
    raise FreehireError(f"{source} {category}: over {cfg.max_pages} pages")


# --- is it in Knock already ---------------------------------------------------------------------------------------------

_REPEAT = re.compile(r"(?<=\d{5})-\d{1,2}$")  # Workday's "_JR20481-2": the same requisition posted again


def _req(native_id: str) -> str:
    """The job's requisition id ("jr2028481"), the last part of a Workday path; an iCIMS id is its own. '' for one
    under 5 characters: too short to tell two jobs apart."""
    req = _REPEAT.sub("", native_id.rsplit("/", 1)[-1].rsplit("_", 1)[-1]).lower()
    return req if len(req) >= 5 else ""


def _kind(req: str) -> str:
    """What a requisition number looks like: "jr2028481" and "jr2031177" are the same kind."""
    return re.sub(r"\d", "9", req)


def _place(location: str) -> str:
    """The city a location starts with, '' when it names none ("3 Locations")."""
    if re.fullmatch(r"\s*(\d+\s+locations?)?\s*", location, re.IGNORECASE):
        return ""
    return repost_key(re.split(r"[,;|(]", location)[0])


class _Have:
    """The open postings that could be one of these leads, by title. Built once a pass from one read of the store."""

    def __init__(self, conn: sqlite3.Connection, leads: list[Lead]):
        wanted = {repost_key(lead.job.title) for lead in leads}
        # title -> (company, board, place, address)
        self.by_title: dict[str, list[tuple[int, int | None, str, str]]] = {}
        for company, board, title, location, key, url in conn.execute(
                "SELECT company_id, board_id, title, location, source_key, url FROM posting WHERE closed_at IS NULL"):
            if (name := repost_key(title)) in wanted:
                self.by_title.setdefault(name, []).append((company, board, _place(location), f"{key} {url}".lower()))
        self.canon = canonical_ids(conn)

    def add(self, company: int, board: int, job: JobRef) -> None:
        self.by_title.setdefault(repost_key(job.title), []).append(
            (company, board, _place(job.location), f"{job.native_id} {job.url}".lower()))

    def has(self, company: int, board: int, job: JobRef) -> bool:
        same, place, req = self.canon.get(company, company), _place(job.location), _req(job.native_id)
        for other, on, where, address in self.by_title.get(repost_key(job.title), ()):
            if req and re.search(rf"(?<![a-z0-9]){re.escape(req)}(?![a-z0-9])", address):
                return True
            if on == board or (req and _kind(_req(address)) == _kind(req)):
                continue
            if self.canon.get(other, other) == same and (where == place or not where or not place):
                return True
        return False


# --- the pass ----------------------------------------------------------------------------------------------------------------

def _state(conn: sqlite3.Connection) -> dict:
    row = conn.execute("SELECT value FROM pipeline_meta WHERE key = ?", (STATE_KEY,)).fetchone()
    try:
        got = json.loads(row[0]) if row else {}
    except ValueError:
        got = {}
    return got if isinstance(got, dict) else {}


def _days(state: dict, now: str, cfg: FillConfig) -> int:
    """How far back this pass reads: a full window at first and every `full_every_days`, else since the last pass."""
    full, last = state.get("full_at"), state.get("ok_at")
    if not full or not last or full <= add_seconds(now, -cfg.full_every_days * _DAY):
        return cfg.window_days
    since = (_aware(now) - _aware(last)).total_seconds()
    return min(cfg.window_days, max(1, int(-(-since // _DAY))) + cfg.overlap_days)


def fill(conn: sqlite3.Connection, client: HttpClient, *, now_fn: Callable[[], str], cfg: FillConfig | None = None,
         crawl: CrawlConfig | None = None, combiner=None, sleep: Callable[[float], None] = time.sleep) -> FillReport:
    """One pass (module docstring): read freehire, store the jobs Knock lacks, then ask about the ones gone quiet."""
    if conn.in_transaction:
        raise ValueError("the freehire pass sends requests, so it must start with no transaction open")
    cfg = load_fill_config() if cfg is None else cfg
    crawl = live_config(conn, load_crawl_config() if crawl is None else crawl)
    now, report, api = now_fn(), FillReport(), _Api(client, cfg, sleep)
    boards = waiting_boards(conn, now, crawl, cfg.sources.values())
    report.boards = len(boards)
    state = _state(conn)
    days = _days(state, now, cfg)
    report.full = days == cfg.window_days
    leads: dict[str, Lead] = {}
    kinds = {ats for ats, _ in boards}
    for source, ats in cfg.sources.items():
        if ats not in kinds:
            continue
        for category in cfg.categories:
            for rows in search_pages(api, cfg, source, category, days):
                report.pages += 1
                for row in rows:
                    lead = read_lead(row, boards, cfg)
                    if lead is not None:
                        leads.setdefault(lead.slug, lead)
    report.listed = len(leads)
    _decide(conn, _store(conn, list(leads.values()), now_fn(), crawl, report), crawl, combiner)
    _confirm(conn, api, set(boards.values()), now_fn(), cfg, crawl, report)
    state.update({"ok_at": now}, **({"full_at": now} if report.full else {}))
    with atomic(conn, STATE_KEY):
        conn.execute("INSERT INTO pipeline_meta (key, value) VALUES (?, ?) "
                     "ON CONFLICT (key) DO UPDATE SET value = excluded.value", (STATE_KEY, json.dumps(state)))
    return report


def _store(conn: sqlite3.Connection, leads: list[Lead], now: str, crawl: CrawlConfig, report: FillReport) -> list[int]:
    """Store the jobs Knock lacks, a batch of one board's at a time, and return their posting ids, to be decided."""
    stored: list[int] = []
    have = _Have(conn, leads)
    names = dict(conn.execute("SELECT company_id, name FROM company"))
    by_board: dict[int, list[Lead]] = {}
    for lead in leads:
        by_board.setdefault(lead.board_id, []).append(lead)
    for board_id, mine in by_board.items():
        board = load_board(conn, board_id)
        rows = conn.execute("SELECT source_key, posting_id, closed_at, close_reason FROM posting WHERE board_id = ?",
                            (board_id,)).fetchall()
        by_key = {r[0].lower(): r for r in rows}
        prefix = len(source_key(board.ats, board.token, ""))
        reqs = {_req(r[0][prefix:]) for r in rows} - {""}
        shown: list[tuple[str | None, str, int]] = []
        take: list[tuple[Lead, int | None]] = []  # each job to store, with the closed posting it reopens
        for lead in mine:
            job = lead.job
            row = by_key.get(source_key(board.ats, board.token, job.native_id).lower())
            reopen = row is not None and row[2] is not None and row[3] in REOPENABLE and (lead.seen_at or "") > row[2]
            if (row is not None or _req(job.native_id) in reqs) and not reopen:
                report.known += 1
                if row is not None:
                    shown.append((lead.seen_at, now, row[1]))
                continue
            if have.has(board.company_id, board_id, job):
                report.elsewhere += 1
                continue
            take.append((lead, row[1] if reopen else None))
            reqs.update({_req(job.native_id)} - {""})
            have.add(board.company_id, board_id, job)
            report.reopened += reopen
            report.new += not reopen
            report.stubs += job.body is None
            name = names.get(board.company_id, "")
            report.companies[name] = report.companies.get(name, 0) + 1
        for start in range(0, len(take), crawl.batch_rows):  # a posting is never stored without its freehire row
            part = take[start:start + crawl.batch_rows]
            back = tuple(pid for _, pid in part if pid is not None)
            plan = DiffPlan(tuple(lead.job for lead, pid in part if pid is None), (), back, back, ())
            with atomic(conn, "freehire_job"):
                ids = write_postings(conn, board, plan, now, batch_rows=crawl.batch_rows, seen_gap_s=seen_gap_s(board, now))
                for lead, pid in part:
                    pid = ids[lead.job.native_id] if pid is None else pid
                    stored.append(pid)
                    if lead.job.body:
                        save_body(conn, pid, lead.job.body)
                    conn.execute("INSERT INTO freehire_job(posting_id, slug, added_at, seen_at, checked_at) "
                                 "VALUES (?, ?, ?, ?, ?) ON CONFLICT (posting_id) DO UPDATE SET slug = excluded.slug, "
                                 "added_at = excluded.added_at, seen_at = excluded.seen_at, "
                                 "checked_at = excluded.checked_at", (pid, lead.slug, now, lead.seen_at, now))
        with atomic(conn, "freehire_job"):  # the jobs this pass showed again
            conn.executemany("UPDATE freehire_job SET seen_at = COALESCE(?, seen_at), checked_at = ? "
                             "WHERE posting_id = ?", shown)
    return stored


def _confirm(conn: sqlite3.Connection, api: _Api, boards: set[int], now: str, cfg: FillConfig, crawl: CrawlConfig,
             report: FillReport) -> None:
    """Ask freehire about its open jobs no pass has shown for `confirm_after_days`, the longest unasked first."""
    rows = conn.execute(
        "SELECT f.posting_id, f.slug FROM freehire_job f JOIN posting p ON p.posting_id = f.posting_id "
        "WHERE p.closed_at IS NULL AND p.last_seen_at <= f.added_at AND f.checked_at <= ? "
        "AND p.board_id IN (SELECT value FROM json_each(?)) ORDER BY f.checked_at, f.posting_id LIMIT ?",
        (add_seconds(now, -cfg.confirm_after_days * _DAY), json.dumps(sorted(boards)), cfg.confirm_per_run)).fetchall()
    for posting_id, slug in rows:
        resp = api.get(cfg.job_url + urllib.parse.quote(slug, safe=""))
        if resp.status not in (200, 404):  # a refusal: stop asking, the rest keep their place
            raise FreehireError(f"{cfg.job_url}{slug}: HTTP {resp.status}")
        report.asked += 1
        data = {}
        if resp.status == 200:
            try:
                got = resp.json()
            except ValueError as e:
                raise FreehireError(f"{cfg.job_url}{slug}: {e}") from e
            data = got.get("data") if isinstance(got, dict) and isinstance(got.get("data"), dict) else {}
        with atomic(conn, "freehire_job"):
            conn.execute("UPDATE freehire_job SET seen_at = COALESCE(?, seen_at), checked_at = ? WHERE posting_id = ?",
                         (_time(data.get("last_seen_at")), now, posting_id))
        if _time(data.get("closed_at")):
            report.closed += close_postings(conn, [posting_id], "gone_from_board", now, batch_rows=crawl.batch_rows)


def _decide(conn: sqlite3.Connection, stored: list[int], crawl: CrawlConfig, combiner) -> None:
    """Decide the postings just stored, and freehire's open ones with no current decision (a pass that stopped, or a
    ruleset change, left them)."""
    left = [r[0] for r in conn.execute(
        "SELECT f.posting_id FROM freehire_job f JOIN posting p ON p.posting_id = f.posting_id "
        "LEFT JOIN decision d ON d.posting_id = p.posting_id "
        "AND d.ruleset_version = (SELECT ruleset_version FROM ruleset WHERE is_current = 1) "
        "WHERE p.closed_at IS NULL AND d.posting_id IS NULL ORDER BY f.posting_id")]
    try:
        if stored or left:
            decide_postings(conn, [*stored, *left], batch=crawl.decide_batch, combiner=combiner)
    except RulesetNotCurrent:
        pass  # the crawler rebuilds first, and the next pass decides what is left
