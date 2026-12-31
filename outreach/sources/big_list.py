"""The big employer list (2026-12-21, his ranking rule: big companies first, they hire through a steady process).

`python -m outreach.sources import-big --csv PATH [--dry-run]` reads a CSV he keeps outside the repo, one big employer a
line, and makes Knock know each one: the company (found, or made), its board when the careers system is one Knock has
a reader for, and its `big_employer` row (the headcount band, the careers system, the careers page and, when the list
gives one, the company's own careers site). A company with no polite way to read still gets its row, so the Jobs page
lists it to check by hand (`outreach.pipeline.by_hand`).

The CSV has a header with these columns, any order, others ignored:

- `company`: the name, as people write it.
- `careers system`: as the list names it ("Greenhouse", "Workday wd5", "Oracle Recruiting", "own site", "Phenom").
- `board URL`: the careers page or board address; blank when the list has none yet.
- `headcount band (estimate)` (or `headcount band`): "300 to 1,000", "1,000 to 10,000" or "10,000+".
- `careers site` (optional): the company's own careers site when it sits in front of a system Knock cannot read.

Which company: the one this list linked before (`company_source`, source `big_list`), else the one that already holds
the board, else the one known by the name's key (its name, a name alias or a name key; followed through merges). A
removed company is left alone. Two live companies with the name are both reported, the one with the most active boards
is used, and one `merge_candidate` item is raised for the pair (a re-run raises none). No match makes a new company.

What is written, every line one unit (a failure undoes that line only and is reported):

- a board, through `outreach.sources.boards.add_board` (found_by `import`), for a careers system Knock has a reader
  family for (Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Rippling, Gem, Workday, Oracle Recruiting,
  Eightfold, iCIMS Jibe, Pinpoint). A board another company holds is never moved (a `merge_candidate` item instead);
- a `careers_site` board for the company's careers site (the `careers site` column, or the board URL of a Phenom,
  Radancy or SuccessFactors line) and a `jobvite` board for a Jobvite line, read once a day by `outreach.crawl.daily`
  (#7B);
- the `big_employer` row, added or brought up to date;
- a size estimate from the band (source kind `other`, source ref `big employer list`), only when the company has no
  size or headcount evidence at all, so a real figure is never covered.

A second run with the same file changes nothing. `--dry-run` runs every line inside one transaction and rolls it back,
so the counts are exact and nothing is kept (it holds the store's write lock for those seconds).
"""
from __future__ import annotations

import contextlib
import csv
import io
import re
import sqlite3
import urllib.parse
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from outreach.crawl.ats.eightfold import TENANTS, TENANTS_V2
from outreach.identity import follow_merged, link_source, raise_merge_candidate, resolve_candidate
from outreach.rules.facts import EvidenceDraft
from outreach.rules.rebuild import record_evidence
from outreach.sources.ats_detect import detect_all
from outreach.sources.base import Candidate
from outreach.sources.boards import BoardRef, add_board
from outreach.store import atomic, transaction, utcnow
from outreach.store.writes import NAME_ALIAS_SOURCES, name_key

__all__ = ["SOURCE_NAME", "VERSION", "BANDS", "BigRow", "LineResult", "BigImport", "read_rows", "board_for",
           "import_big"]

SOURCE_NAME = "big_list"
VERSION = "big-list-1"
SIZE_REF = "big employer list"
# The band as the list writes it -> (the low end, the high end or None, the size value as Knock writes it).
BANDS = {"300 to 1,000": (300, 1000, "300-1000"), "1,000 to 10,000": (1000, 10000, "1000-10000"),
         "10,000+": (10000, None, "10000+")}
_COLUMNS = {"company": "company", "careers system": "careers_system", "board url": "board_url",
            "headcount band (estimate)": "band", "headcount band": "band", "careers site": "site_url"}
_REQUIRED = ("company", "careers_system", "board_url", "band")
# A careers system names a reader family by these words (case blind) -> the board ATS it may give.
_FAMILIES = (("greenhouse", "greenhouse"), ("lever", "lever"), ("ashby", "ashby"), ("workable", "workable"),
             ("smartrecruiters", "smartrecruiters"), ("rippling", "rippling"), ("gem", "gem"), ("workday", "workday"),
             ("oracle", "oracle_orc"), ("eightfold", "eightfold"), ("icims", "icims"), ("pinpoint", "pinpoint"))
_EIGHTFOLD_HOSTS = {host: token for token, (host, _) in {**TENANTS, **TENANTS_V2}.items()}
_EIGHTFOLD_SUB = re.compile(r"([a-z0-9]+(?:-[a-z0-9]+)*)\.eightfold\.ai")


class _DryRun(Exception):
    """Raised at the end of a dry run so the transaction rolls back."""


@dataclass(frozen=True)
class BigRow:
    """One line. `ValueError` on construction for a blank name or system, a URL that is not http(s), or an unknown
    band."""
    name: str
    careers_system: str
    board_url: str | None  # None: the list has no careers page for it yet
    band: str
    site_url: str | None = None

    def __post_init__(self):
        for label, value in (("company", self.name), ("careers system", self.careers_system)):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"a line needs a {label}")
        for label, value in (("board URL", self.board_url), ("careers site", self.site_url)):
            if value is not None and not re.match(r"https?://[^\s/]+", value or ""):
                raise ValueError(f"{self.name}: the {label} {value!r} is not an http(s) address")
        if self.band not in BANDS:
            raise ValueError(f"{self.name}: headcount band {self.band!r} is not one of {sorted(BANDS)}")

    @property
    def headcount_low(self) -> int:
        return BANDS[self.band][0]

    @property
    def part_of(self) -> bool:
        """A company read through its parent ("part of Capital One (Workday wd12)")."""
        return self.careers_system.strip().lower().startswith("part of")


def read_rows(path: Path) -> list[BigRow]:
    """Every line of the CSV as a `BigRow`. `ValueError` naming the line for a missing column or a bad line."""
    text = Path(path).read_text(encoding="utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    header = {(h or "").strip().lower(): h for h in reader.fieldnames or []}
    names = {key: header[col] for col, key in _COLUMNS.items() if col in header}
    missing = [k for k in _REQUIRED if k not in names]
    if missing:
        raise ValueError(f"{Path(path).name}: missing column(s) {missing}; the header needs company, careers system, "
                         "board URL and headcount band")
    rows = []
    for n, line in enumerate(reader, 2):
        site = (line.get(names["site_url"]) or "").strip() if "site_url" in names else ""
        try:
            rows.append(BigRow(name=(line[names["company"]] or "").strip(),
                               careers_system=(line[names["careers_system"]] or "").strip(),
                               board_url=(line[names["board_url"]] or "").strip() or None,
                               band=(line[names["band"]] or "").strip(), site_url=site or None))
        except ValueError as err:
            raise ValueError(f"{Path(path).name} line {n}: {err}") from None
    return rows


def _family(system: str) -> str | None:
    words = system.lower()
    for word, ats in _FAMILIES:
        if word in words:
            return ats
    return None


def board_for(row: BigRow) -> BoardRef | None:
    """The board the line names, when its careers system is a reader family Knock has and the URL is that system's
    address; None for every other line (an own site, Phenom, Radancy, SuccessFactors, Avature and the like, or a part
    of another company)."""
    family = _family(row.careers_system)
    if family is None or row.part_of or row.board_url is None:
        return None
    host = (urllib.parse.urlsplit(row.board_url).hostname or "").lower()
    if family == "eightfold":
        token = _EIGHTFOLD_HOSTS.get(host)
        if token is None and (m := _EIGHTFOLD_SUB.fullmatch(host)):
            token = m.group(1)
        return BoardRef("eightfold", token) if token else None
    if family == "icims" and "jibe" in row.careers_system.lower():
        try:
            return BoardRef("icims", host)
        except ValueError:
            return None
    for ref in detect_all(row.board_url):
        if ref.ats == family:
            return ref
    return None



# Careers systems that are a company careers site with a sitemap the careers_site reader knows (#7B).
_SITE_SYSTEMS = ("phenom", "radancy", "talentbrew", "successfactors")
_JOBVITE = re.compile(r"jobs\.jobvite\.com/([a-z0-9][a-z0-9-]*)", re.I)


def site_boards(row: BigRow) -> list[BoardRef]:
    """The boards a once-a-day reader reads for the line (#7B): `jobvite` for a Jobvite list page, and `careers_site`
    for the company's careers site, from the `careers site` column, or from the board URL when the careers system is
    Phenom, Radancy (TalentBrew) or SuccessFactors. None for a part of another company, an own site with no such
    column, or an address that is not a valid token."""
    if row.part_of:
        return []
    system = row.careers_system.lower()
    out: list[BoardRef] = []
    if "jobvite" in system and row.board_url and (m := _JOBVITE.search(row.board_url)):
        with contextlib.suppress(ValueError):
            out.append(BoardRef("jobvite", m.group(1)))
    site = row.site_url
    if site is None and any(word in system for word in _SITE_SYSTEMS):
        site = row.board_url
    if site:
        with contextlib.suppress(ValueError):
            out.append(BoardRef("careers_site", (urllib.parse.urlsplit(site).hostname or "").lower()))
    return out

@dataclass
class LineResult:
    name: str
    company_id: int | None
    company: str  # matched_before, matched_board, matched_name, created, ambiguous, removed, failed
    board: str  # added, exists, conflict, none (no reader family for it), skipped
    row: str  # added, updated, same, skipped
    size: str  # added, kept (evidence on file), skipped
    note: str = ""
    site: str = "none"  # the once-a-day reader boards (#7B): added, exists, conflict, none


@dataclass
class BigImport:
    dry_run: bool
    lines: list[LineResult] = field(default_factory=list)

    def counts(self) -> dict[str, dict[str, int]]:
        return {key: dict(sorted(Counter(getattr(line, key) for line in self.lines).items()))
                for key in ("company", "board", "row", "size", "site")}

    def to_json(self) -> dict:
        notes = [{"company": line.name, "company_id": line.company_id, "note": line.note}
                 for line in self.lines if line.note]
        return {"job": "import-big", "status": "failed" if any(l.company == "failed" for l in self.lines) else "ok",
                "dry_run": self.dry_run, "lines": len(self.lines), **self.counts(), "notes": notes}


def _name_index(conn: sqlite3.Connection) -> dict[str, set[int]]:
    """Every name key -> the companies known by it (names, name aliases and name keys), not followed yet."""
    index: dict[str, set[int]] = {}
    for cid, name in conn.execute("SELECT company_id, name FROM company"):
        index.setdefault(name_key(name), set()).add(cid)
    marks = ", ".join("?" for _ in NAME_ALIAS_SOURCES)
    for cid, alias in conn.execute(f"SELECT company_id, alias FROM company_alias WHERE source IN ({marks})",
                                   NAME_ALIAS_SOURCES):
        index.setdefault(name_key(alias), set()).add(cid)
    for key, cid in conn.execute("SELECT name_key, company_id FROM company_name_key"):
        index.setdefault(key, set()).add(cid)
    index.pop("", None)
    return index


def _status(conn: sqlite3.Connection, cid: int) -> str:
    return conn.execute("SELECT status FROM company WHERE company_id = ?", (cid,)).fetchone()[0]


def _source_ref(row: BigRow) -> str:
    return f"{SOURCE_NAME}:{name_key(row.name) or row.name.strip().lower()}"


def _find(conn: sqlite3.Connection, row: BigRow, ref: BoardRef | None,
          index: dict[str, set[int]]) -> tuple[int | None, str, list[int]]:
    """(company id or None, how it was found, other live companies with the name)."""
    linked = conn.execute("SELECT company_id FROM company_source WHERE source_name = ? AND source_ref = ? "
                          "ORDER BY company_id LIMIT 1", (SOURCE_NAME, _source_ref(row))).fetchone()
    if linked:
        return follow_merged(conn, linked[0]), "matched_before", []
    if ref is not None:
        owner = conn.execute("SELECT company_id FROM board WHERE ats = ? AND token = ?",
                             (ref.ats, ref.token)).fetchone()
        if owner:
            return follow_merged(conn, owner[0]), "matched_board", []
    found = sorted({follow_merged(conn, cid) for cid in index.get(name_key(row.name), ())})
    live = [cid for cid in found if _status(conn, cid) != "removed"]
    if not live:
        return (found[0], "removed", []) if found else (None, "created", [])
    if len(live) == 1:
        return live[0], "matched_name", []
    boards = dict(conn.execute(
        f"SELECT company_id, COUNT(*) FROM board WHERE active = 1 AND company_id IN ({','.join('?' * len(live))}) "
        "GROUP BY company_id", live).fetchall())
    best = min(live, key=lambda cid: (-boards.get(cid, 0), cid))
    return best, "ambiguous", [cid for cid in live if cid != best]


def _upsert_row(conn: sqlite3.Connection, cid: int, row: BigRow, now: str) -> str:
    have = conn.execute("SELECT headcount_low, careers_system, careers_url, site_url FROM big_employer "
                        "WHERE company_id = ?", (cid,)).fetchone()
    want = (row.headcount_low, row.careers_system, row.board_url, row.site_url)
    if have is None:
        conn.execute("INSERT INTO big_employer(company_id, headcount_low, careers_system, careers_url, site_url, "
                     "added_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)", (cid, *want, now, now))
        return "added"
    if tuple(have) == want:
        return "same"
    conn.execute("UPDATE big_employer SET headcount_low = ?, careers_system = ?, careers_url = ?, site_url = ?, "
                 "updated_at = ? WHERE company_id = ?", (*want, now, cid))
    return "updated"


def _size(conn: sqlite3.Connection, cid: int, row: BigRow) -> str:
    family = [r[0] for r in conn.execute(
        "WITH RECURSIVE f(id) AS (SELECT ? UNION SELECT c.company_id FROM company c JOIN f ON c.merged_into = f.id) "
        "SELECT id FROM f", (cid,))]
    marks = ",".join("?" * len(family))
    if conn.execute(f"SELECT 1 FROM evidence WHERE fact IN ('size', 'headcount') AND company_id IN ({marks}) LIMIT 1",
                    family).fetchone():
        return "kept"
    low, high, value = BANDS[row.band]
    draft = EvidenceDraft("size", value, "estimate", "other", SIZE_REF,
                          f"{row.band} people (big employer list, an estimate from public figures)",
                          num_low=low, num_high=high)
    return "added" if record_evidence(conn, cid, [draft], actor="source") else "kept"


def _stored(conn: sqlite3.Connection, ref: BoardRef | None) -> BoardRef | None:
    """The board as Knock already stores it when only the case of its token differs (a Workday site written
    `Careers` on record and `careers` in the list), so the line matches that board and never adds a second row."""
    if ref is None:
        return None
    have = conn.execute("SELECT token FROM board WHERE ats = ? AND lower(token) = lower(?) ORDER BY board_id LIMIT 1",
                        (ref.ats, ref.token)).fetchone()
    return BoardRef(ref.ats, have[0]) if have and have[0] != ref.token else ref


def _line(conn: sqlite3.Connection, row: BigRow, index: dict[str, set[int]], now: str) -> LineResult:
    ref = _stored(conn, board_for(row))
    cid, how, others = _find(conn, row, ref, index)
    if how == "removed":
        return LineResult(row.name, cid, "removed", "skipped", "skipped", "skipped",
                          "a removed company has the name: left alone")
    note = ""
    with atomic(conn, "big_list_line"):
        if cid is None:
            res = resolve_candidate(conn, Candidate(name=row.name, domain=None, keys={}, source_ref=_source_ref(row)),
                                    source_name=SOURCE_NAME, actor="system")
            cid = res.company_id
            for key in {name_key(row.name)} - {""}:
                index.setdefault(key, set()).add(cid)
        else:
            link_source(conn, cid, SOURCE_NAME, _source_ref(row))
        for other in others:
            raise_merge_candidate(conn, cid, other, "name",
                                  f"the big employer list names {row.name}, and both companies have that name")
        if others:
            note = f"also named {row.name}: #{', #'.join(map(str, others))} (a merge item asks which is right)"
        if row.part_of:
            board = "skipped"
        elif ref is None:
            board = "none"
        else:
            board = add_board(conn, cid, ref, via="big_list", matched_on=f"big employer list: {row.board_url}",
                              found_by="import", actor="system", now=now)
            if board == "conflict":
                note = (note + "; " if note else "") + f"another company holds the board {ref.ats}:{ref.token}"
        site = "none"
        for extra in site_boards(row):
            got = add_board(conn, cid, _stored(conn, extra), via="big_list",
                            matched_on=f"big employer list: {row.site_url or row.board_url}", found_by="import",
                            actor="system", now=now)
            site = max(site, got, key=("none", "exists", "added", "conflict").index)
            if got == "conflict":
                note = (note + "; " if note else "") + f"another company holds the board {extra.ats}:{extra.token}"
        line_row = _upsert_row(conn, cid, row, now)
        size = _size(conn, cid, row)
    return LineResult(row.name, cid, how, board, line_row, size, note, site)


def import_big(conn: sqlite3.Connection, rows: list[BigRow], *, dry_run: bool = False,
               now: str | None = None) -> BigImport:
    """Run every line. See the module docstring for what is written; `dry_run` keeps nothing."""
    now = now or utcnow()
    report = BigImport(dry_run=dry_run)

    def run() -> None:
        conn.execute("INSERT INTO source(source_name, version) VALUES (?, ?) "
                     "ON CONFLICT(source_name) DO UPDATE SET version = excluded.version", (SOURCE_NAME, VERSION))
        index = _name_index(conn)
        for row in rows:
            try:
                report.lines.append(_line(conn, row, index, now))
            except (ValueError, LookupError, sqlite3.Error) as err:
                report.lines.append(LineResult(row.name, None, "failed", "skipped", "skipped", "skipped",
                                               f"{type(err).__name__}: {err}"))

    if dry_run:
        try:
            with transaction(conn):
                run()
                raise _DryRun
        except _DryRun:
            pass
    else:
        run()
    return report
