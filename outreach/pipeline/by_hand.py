"""Check by hand (2026-12-21, his rule: "we don't miss anything. If things come in late it's fine, but they should come
through"): the companies on the big employer list that Knock cannot read politely right now, each with its careers
page, why Knock is not reading it, and when a posting of it last came through.

A company is on the list when it has a `big_employer` row (`outreach.sources.big_list`, counted for the company it was
merged into), it is not closed or removed, it is not an active no-go, and no board of its merged family reads well: an
active board on a reader Knock runs (`outreach.crawl.ats.reading_ats`, so a reader switched off in `[ats_off]` or one
with no code yet does not count) with a good read in the last `FRESH_DAYS` days. A board that stopped reading today
keeps its company off the list for those days, since a late read still brings every posting in. When a new reader
starts reading a company, the company leaves the list on its own.

Reads only; the clock comes in as `now`.
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone

from outreach.crawl.ats import ADAPTERS, reading_ats
from outreach.crawl.base import plain_icims
from outreach.crawl.comeback import live_config
from outreach.crawl.config import CrawlConfig, load_crawl_config
from outreach.crawl.daily.config import daily_kinds
from outreach.ranking.common import canonical_ids
from outreach.store.timefmt import ISO_FMT, iso_utc

__all__ = ["FRESH_DAYS", "ByHandCompany", "by_hand", "ats_label"]

FRESH_DAYS = 7  # a board with a good read this recent counts as read
_LABELS = {
    "greenhouse": "Greenhouse", "lever": "Lever", "ashby": "Ashby", "workable": "Workable",
    "smartrecruiters": "SmartRecruiters", "rippling": "Rippling", "gem": "Gem", "recruitee": "Recruitee",
    "bamboohr": "BambooHR", "dover": "Dover", "breezy": "Breezy", "workday": "Workday", "eightfold": "Eightfold",
    "oracle_orc": "Oracle Recruiting", "amazon": "Amazon", "apple": "Apple", "google": "Google",
    "pinpoint": "Pinpoint", "teamtailor": "Teamtailor", "jazzhr": "JazzHR", "paycom": "Paycom", "icims": "iCIMS",
    "personio": "Personio", "join_com": "JOIN", "cornerstone": "Cornerstone", "successfactors": "SuccessFactors",
    "careers_site": "Careers site", "jobvite": "Jobvite",
}
_ERROR_CHARS = 120


def ats_label(ats: str) -> str:
    """The careers system's name as people write it."""
    return _LABELS.get(ats, ats.replace("_", " ").title())


@dataclass(frozen=True)
class ByHandCompany:
    company_id: int  # the survivor of any merge
    name: str
    careers_url: str | None  # None: the list has no careers page for it yet
    careers_system: str
    why: str  # one plain line: why Knock is not reading it now
    last_posting_at: str | None  # when Knock last first saw a posting of the company, None when never


_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _day(stamp: str | None) -> str:
    """"Oct 20": the day as he reads it (the screen never shows an ISO date); "" when there is none."""
    if not stamp or len(stamp) < 10:
        return ""
    return f"{_MONTHS[int(stamp[5:7]) - 1]} {int(stamp[8:10])}"


def _why(boards: list[sqlite3.Row], system: str, reading: frozenset[str], cfg: CrawlConfig) -> str:
    """Why no board reads, from the board that comes closest: one on a reader Knock runs, then one whose reader is
    switched off, then one with no reader yet; no board at all says which careers system has no reader."""
    live = [b for b in boards if b["ats"] in reading and not plain_icims(b["ats"], b["token"])]
    if live:
        b = max(live, key=lambda r: (r["last_good_read_at"] or "", r["board_id"]))
        label = ats_label(b["ats"])
        if b["last_read"] is None:
            return f"{label} board waiting for its first read"
        if b["last_read"] == "error":
            error = " ".join((b["last_error"] or "").split())
            error = error if len(error) <= _ERROR_CHARS else error[:_ERROR_CHARS - 3].rstrip() + "..."
            since = _day(b["streak_since"])
            said = f": {error}" if error else ""
            return f"{label} has not answered{f' since {since}' if since else ''}{said}"
        return f"{label} has not had a good read since {_day(b['last_good_read_at']) or 'it was added'}"
    off = [b for b in boards if b["ats"] in ADAPTERS and not cfg.reads(b["ats"])]
    if off:
        ats = off[0]["ats"]
        return f"{ats_label(ats)} reading is off: {cfg.ats_off.get(ats, 'switched off')}"
    if any(plain_icims(b["ats"], b["token"]) for b in boards):
        return "Knock reads iCIMS Jibe sites only, not this iCIMS site"
    if boards:
        return f"Knock has no {ats_label(boards[0]['ats'])} reader yet"
    if system.lower().startswith("own site"):
        return "Knock has no reader for the company's own careers site"
    if system.lower() in ("", "not identified"):
        return "Its careers system is not identified yet" if system else "No job board on record"
    return f"Knock has no reader for {system}"


_ISO_DAY = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_FROM_URL = re.compile(r"\s+from\s+https?://\S+")


def _plain(why: str) -> str:
    """The line as he reads it: no address after an HTTP status, and a day as "Oct 23", never an ISO date."""
    return _ISO_DAY.sub(lambda m: _day(m.group(0)), _FROM_URL.sub("", why))


def by_hand(conn: sqlite3.Connection, now: str, cfg: CrawlConfig | None = None) -> list[ByHandCompany]:
    """The list, by company name. A store from before migration 0028 has no big employer list: the list is empty."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'big_employer'").fetchone() is None:
        return []
    cfg = live_config(conn, load_crawl_config() if cfg is None else cfg)
    reading = reading_ats(cfg) | daily_kinds()
    stamp = iso_utc(now)
    if stamp is None:
        raise ValueError("the check by hand list needs a time")
    fresh = (datetime.strptime(stamp, ISO_FMT).replace(tzinfo=timezone.utc)
             - timedelta(days=FRESH_DAYS)).strftime(ISO_FMT)
    canon = canonical_ids(conn)

    def owner(cid: int) -> int:
        return canon.get(cid, cid)

    listed: dict[int, sqlite3.Row] = {}
    for r in conn.execute("SELECT company_id, careers_system, careers_url FROM big_employer ORDER BY company_id"):
        cid = owner(r["company_id"])
        if cid not in listed or r["company_id"] == cid:  # the survivor's own row wins over a merged one's
            listed[cid] = r
    if not listed:
        return []
    held = {owner(r[0]) for r in conn.execute(
        "SELECT company_id FROM no_go WHERE company_id IS NOT NULL AND lifted_at IS NULL")}
    boards: dict[int, list[sqlite3.Row]] = {}
    for b in conn.execute("SELECT board_id, company_id, ats, token, last_read, last_good_read_at, streak_since, "
                          "last_error FROM board WHERE active = 1"):
        boards.setdefault(owner(b["company_id"]), []).append(b)
    out = []
    for cid, row in listed.items():
        company = conn.execute("SELECT name, status FROM company WHERE company_id = ?", (cid,)).fetchone()
        if company is None or company["status"] in ("closed", "removed") or cid in held:
            continue
        mine = boards.get(cid, [])
        if any(b["ats"] in reading and not plain_icims(b["ats"], b["token"])
               and (b["last_good_read_at"] or "") >= fresh for b in mine):
            continue
        out.append(ByHandCompany(company_id=cid, name=company["name"], careers_url=row["careers_url"],
                                 careers_system=row["careers_system"],
                                 why=_plain(_why(mine, row["careers_system"], reading, cfg)), last_posting_at=None))
    # The last posting, for the listed companies only (a read of every posting took seconds on the live store); each
    # company counts its merged family, read through the company index.
    family: dict[int, list[int]] = {}
    for src, dst in canon.items():
        family.setdefault(dst, []).append(src)
    for i, c in enumerate(out):
        ids = sorted({c.company_id, *family.get(c.company_id, [])})
        out[i] = replace(c, last_posting_at=conn.execute(
            f"SELECT MAX(first_seen_at) FROM posting WHERE company_id IN ({','.join('?' * len(ids))})", ids).fetchone()[0])
    out.sort(key=lambda c: (c.name.casefold(), c.company_id))
    return out
