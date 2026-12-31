"""His interview outcomes file, read into the store (job plan step 2, record outcomes).

The file is TOML and lives outside every repo (`config.toml` `[interviews] outcomes`, or `--file`). It holds two
kinds of entry:

    [[merge]]                      # two closed companies that are one: the loser joins the keeper
    keep = "Acme"                  # a company name; keep_id = 12 pins the company when two share a name
    lose = "acme inc"              # lose_id pins it the same way

    [[interview]]                  # one per company he had a first call with
    company = "Acme"               # company_id pins it; with both, the id must carry that name
    channel = "inbound"            # inbound, note or referral, application, cold email
    stage = "first call"           # first call, past first call, offer, rejected, closed by him, ghosted
    outcome = "Next is the founders"   # optional, what came of it when known
    source = "prep folder brief"   # required, where the fact comes from
    first_call = 2026-12-14        # optional, the New York date of the first call
    new_company = true             # optional: no company in Knock has this name, so add it (not pursued)

`plan` reads the store and the file and says what would change, writing nothing. `apply` makes those changes in the
caller's one transaction, through Knock's own writers: `review.merge.merge_companies` for a merge,
`sources.byhand.add_by_hand` (not pursued) for a new company, and one `interview_record` row with an
`interview_recorded` event per new or changed record. A second run changes nothing. Any problem in the file stops the
whole run before a write. Nothing here closes a company, and nothing touches an email.
"""
from __future__ import annotations

import sqlite3
import tomllib
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from outreach.interviews.records import CHANNELS, STAGES, interview_companies, read_records, survivor_map
from outreach.review.merge import merge_companies
from outreach.sources.byhand import add_by_hand
from outreach.store.writes import append_event, name_key

__all__ = ["OutcomesError", "CompanyRef", "MergeEntry", "InterviewEntry", "OutcomesFile", "Plan", "read_file",
           "parse", "plan", "apply"]

CHANNEL_WORDS = {"inbound": "inbound", "note or referral": "note_or_referral", "application": "application",
                 "cold email": "cold_email"}
STAGE_WORDS = {"first call": "first_call", "past first call": "past_first_call", "offer": "offer",
               "rejected": "rejected", "closed by him": "closed_by_him", "ghosted": "ghosted"}
OUTCOME_MAX = 200
SOURCE_MAX = 200
ADD_REASON = "Interviewed here (his interview outcomes file)"
_MERGE_KEYS = {"keep", "keep_id", "lose", "lose_id"}
_INTERVIEW_KEYS = {"company", "company_id", "channel", "stage", "outcome", "source", "first_call", "new_company"}
_FIELDS = ("channel", "stage", "outcome", "source", "first_call_on")


class OutcomesError(Exception):
    """The file cannot be read, or one of its entries cannot be applied. `problems` lists every one."""

    def __init__(self, problems: list[str]):
        super().__init__("\n".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class CompanyRef:
    name: str | None
    company_id: int | None

    def __str__(self) -> str:
        return self.name if self.name else f"company {self.company_id}"


@dataclass(frozen=True)
class MergeEntry:
    keep: CompanyRef
    lose: CompanyRef


@dataclass(frozen=True)
class InterviewEntry:
    ref: CompanyRef
    channel: str  # stored code
    stage: str  # stored code
    outcome: str
    source: str
    first_call_on: str | None
    new_company: bool


@dataclass(frozen=True)
class OutcomesFile:
    merges: list[MergeEntry]
    interviews: list[InterviewEntry]


@dataclass
class Plan:
    """What `apply` would do, in order, and the lines that say it."""
    merges: list[tuple[int, int]] = field(default_factory=list)  # (keep, lose)
    adds: list[InterviewEntry] = field(default_factory=list)  # companies to add, then record
    writes: list[tuple[int, InterviewEntry]] = field(default_factory=list)  # (company id the row lives on, entry)
    lines: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    interviews_before: int = 0
    interviews_after: int = 0

    @property
    def changes(self) -> int:
        return len(self.merges) + len(self.adds) + len(self.writes)


# ------------------------------------------------------------------------------------------------- reading


def _text(entry: dict, key: str, where: str, problems: list[str], *, required: bool = False) -> str | None:
    value = entry.get(key)
    if value is None:
        if required:
            problems.append(f"{where}: {key} is missing.")
        return None
    if not isinstance(value, str) or not value.strip():
        problems.append(f"{where}: {key} must be words in quotes, got {value!r}.")
        return None
    return value.strip()


def _id(entry: dict, key: str, where: str, problems: list[str]) -> int | None:
    value = entry.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        problems.append(f"{where}: {key} must be a company number, got {value!r}.")
        return None
    return value


def _ref(entry: dict, name_key_: str, id_key: str, where: str, problems: list[str]) -> CompanyRef | None:
    name, cid = _text(entry, name_key_, where, problems), _id(entry, id_key, where, problems)
    if name is None and cid is None:
        if name_key_ not in entry and id_key not in entry:
            problems.append(f"{where}: give {name_key_} (a company name) or {id_key}.")
        return None
    return CompanyRef(name, cid)


def _first_call(value, where: str, problems: list[str]) -> str | None:
    if value is None:
        return None
    if isinstance(value, date) and not hasattr(value, "hour"):
        return value.isoformat()
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip()).isoformat()
        except ValueError:
            pass
    problems.append(f"{where}: first_call must be a date such as 2026-12-14, got {value!r}.")
    return None


def _words(value, table: dict[str, str], key: str, where: str, problems: list[str]) -> str | None:
    if value is None:
        problems.append(f"{where}: {key} is missing.")
        return None
    code = table.get(value.strip().lower()) if isinstance(value, str) else None
    if code is None:
        problems.append(f"{where}: {key} {value!r} is not one of: {', '.join(table)}.")
    return code


def parse(text: str) -> OutcomesFile:
    """The file's entries. `OutcomesError` lists every problem: bad TOML, an unknown key, a missing or bad value."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as err:
        raise OutcomesError([f"The outcomes file is not valid TOML: {err}."]) from None
    problems: list[str] = []
    for key in sorted(set(data) - {"merge", "interview"}):
        problems.append(f"Unknown section {key!r}: the file holds only [[merge]] and [[interview]] entries.")
    merges: list[MergeEntry] = []
    for n, entry in enumerate(data.get("merge", []), start=1):
        where = f"merge {n}"
        if not isinstance(entry, dict):
            problems.append(f"{where}: write it as a [[merge]] table.")
            continue
        for key in sorted(set(entry) - _MERGE_KEYS):
            problems.append(f"{where}: unknown key {key!r}.")
        keep, lose = _ref(entry, "keep", "keep_id", where, problems), _ref(entry, "lose", "lose_id", where, problems)
        if keep and lose:
            merges.append(MergeEntry(keep, lose))
    interviews: list[InterviewEntry] = []
    for n, entry in enumerate(data.get("interview", []), start=1):
        if not isinstance(entry, dict):
            problems.append(f"interview {n}: write it as an [[interview]] table.")
            continue
        label = entry.get("company") if isinstance(entry.get("company"), str) else entry.get("company_id")
        where = f"interview {n} ({label})" if label else f"interview {n}"
        for key in sorted(set(entry) - _INTERVIEW_KEYS):
            problems.append(f"{where}: unknown key {key!r}.")
        ref = _ref(entry, "company", "company_id", where, problems)
        channel = _words(entry.get("channel"), CHANNEL_WORDS, "channel", where, problems)
        stage = _words(entry.get("stage"), STAGE_WORDS, "stage", where, problems)
        outcome = entry.get("outcome", "")
        if not isinstance(outcome, str) or len(outcome.strip()) > OUTCOME_MAX:
            problems.append(f"{where}: outcome must be words in quotes, {OUTCOME_MAX} characters or fewer.")
            outcome = ""
        source = _text(entry, "source", where, problems, required=True)
        if source is not None and len(source) > SOURCE_MAX:
            problems.append(f"{where}: source must be {SOURCE_MAX} characters or fewer.")
        first = _first_call(entry.get("first_call"), where, problems)
        new = entry.get("new_company", False)
        if not isinstance(new, bool):
            problems.append(f"{where}: new_company must be true or false.")
            new = False
        if new and ref is not None and ref.name is None:
            problems.append(f"{where}: new_company needs the company's name.")
        if ref and channel and stage and source and len(source) <= SOURCE_MAX:
            interviews.append(InterviewEntry(ref, channel, stage, outcome.strip(), source, first, new))
    if problems:
        raise OutcomesError(problems)
    return OutcomesFile(merges, interviews)


def read_file(path: Path) -> OutcomesFile:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as err:
        raise OutcomesError([f"Could not read the outcomes file at {path}: {err.strerror or err}."]) from None
    return parse(text)


# ------------------------------------------------------------------------------------------------- planning


class _Companies:
    """The companies as the plan sees them: the store's, with the plan's own merges applied in memory."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self.rows = {r[0]: r for r in conn.execute("SELECT company_id, name, status, close_reason FROM company")}
        self.store_survivor = survivor_map(conn)
        self.merged: dict[int, int] = {}  # the plan's merges: loser survivor to keeper survivor
        self.by_key: dict[str, set[int]] = {}
        for cid, row in self.rows.items():
            self.by_key.setdefault(name_key(row[1]), set()).add(cid)

    def survivor(self, company_id: int) -> int:
        cid = self.store_survivor(company_id)
        while cid in self.merged:
            cid = self.merged[cid]
        return cid

    def label(self, company_id: int) -> str:
        return f"{self.rows[company_id][1]} (#{company_id})"

    def family_keys(self, survivor: int) -> set[str]:
        return {name_key(row[1]) for cid, row in self.rows.items() if self.survivor(cid) == survivor}

    def resolve(self, ref: CompanyRef, where: str, problems: list[str], *, may_add: bool = False) -> int | None:
        """The surviving company `ref` names; None with a problem added, or None alone when `may_add` and no
        company has the name."""
        if ref.company_id is not None:
            if ref.company_id not in self.rows:
                problems.append(f"{where}: there is no company {ref.company_id} in Knock.")
                return None
            found = self.survivor(ref.company_id)
            if ref.name is not None and name_key(ref.name) not in self.family_keys(found):
                problems.append(f"{where}: company {ref.company_id} is {self.label(found)}, not {ref.name}.")
                return None
            return found
        key = name_key(ref.name)
        if not key:
            problems.append(f"{where}: the name {ref.name!r} has no letters or digits to match.")
            return None
        found = sorted({self.survivor(cid) for cid in self.by_key.get(key, ())})
        if len(found) == 1:
            return found[0]
        if not found:
            if not may_add:
                problems.append(f"{where}: no company in Knock is named {ref.name}. Give its company_id, or add "
                                f"new_company = true to add it.")
            return None
        problems.append(f"{where}: {len(found)} companies in Knock are named {ref.name} "
                        f"({', '.join(self.label(c) for c in found)}). Give the company_id of the one you mean.")
        return None


def _day(on: str | None) -> str:
    return date.fromisoformat(on).strftime("%b %-d, %Y") if on else "no date"


def _describe(e: InterviewEntry) -> str:
    when = f"first call {_day(e.first_call_on)}" if e.first_call_on else "no first call date"
    text = f"{CHANNELS[e.channel].lower()}, {STAGES[e.stage].lower()}, {when}"
    return f"{text}, outcome: {e.outcome}" if e.outcome else text


def _diff(old, e: InterviewEntry) -> list[str]:
    words = {"channel": lambda v: CHANNELS[v].lower(), "stage": lambda v: STAGES[v].lower(),
             "first_call_on": _day, "outcome": lambda v: repr(v), "source": lambda v: repr(v)}
    names = {"first_call_on": "first call"}
    out = []
    for f in _FIELDS:
        was, now = getattr(old, f), getattr(e, f)
        if (was or "") != (now or ""):
            out.append(f"{names.get(f, f)} {words[f](was)} to {words[f](now)}")
    return out


def plan(conn: sqlite3.Connection, outcomes: OutcomesFile) -> Plan:
    """What applying `outcomes` would change, read only. `problems` is empty when it can be applied."""
    p = Plan()
    p.interviews_before = len(interview_companies(conn))
    co = _Companies(conn)
    for n, m in enumerate(outcomes.merges, start=1):
        where = f"merge {n} ({m.lose} into {m.keep})"
        keep, lose = co.resolve(m.keep, where, p.problems), co.resolve(m.lose, where, p.problems)
        if keep is None or lose is None:
            continue
        if keep == lose:
            p.lines.append(f"No change: {m.lose} is already part of {co.label(keep)}.")
            continue
        stopped = [co.label(c) + f" is {co.rows[c][2]}" for c in (keep, lose) if co.rows[c][2] != "closed"]
        if stopped:
            p.problems.append(f"{where}: this file merges only two closed companies, and {'; '.join(stopped)}. "
                              f"Merge them from Needs you instead.")
            continue
        co.merged[lose] = keep
        p.merges.append((keep, lose))
        p.lines.append(f"Merge {co.label(lose)} into {co.label(keep)}.")
    records = read_records(conn, co.survivor)
    targets: dict[int, str] = {}
    added: set[str] = set()
    for n, e in enumerate(outcomes.interviews, start=1):
        where = f"interview {n} ({e.ref})"
        before = len(p.problems)
        cid = co.resolve(e.ref, where, p.problems, may_add=e.new_company)
        if cid is None:
            if len(p.problems) == before:  # no company has the name, and new_company says add it
                key = name_key(e.ref.name)
                if key in added:
                    p.problems.append(f"{where}: {e.ref.name} is in the file twice.")
                    continue
                added.add(key)
                p.adds.append(e)
                p.lines.append(f"Add {e.ref.name} to Knock as a company it does not pursue, and record it: "
                               f"{_describe(e)}.")
            continue
        if cid in targets:
            p.problems.append(f"{where}: {co.label(cid)} is in the file twice ({targets[cid]} and {e.ref}). Keep one "
                              f"entry per company.")
            continue
        targets[cid] = str(e.ref)
        old = records.get(cid)
        if old is None:
            p.writes.append((cid, e))
            p.lines.append(f"Record {co.label(cid)}: {_describe(e)}.")
            continue
        changes = _diff(old, e)
        if changes:
            p.writes.append((old.company_id, e))
            p.lines.append(f"Update {co.label(cid)}: {'; '.join(changes)}.")
        else:
            p.lines.append(f"No change: {co.label(cid)}.")
    closed = {co.survivor(cid) for cid, row in co.rows.items() if row[2] == "closed" and row[3] == "interview"}
    p.interviews_after = len(closed | set(targets) | set(records)) + len(p.adds)
    return p


# ------------------------------------------------------------------------------------------------- applying


def _write(conn: sqlite3.Connection, company_id: int, e: InterviewEntry, now: str) -> None:
    old = conn.execute("SELECT revision FROM interview_record WHERE company_id = ?", (company_id,)).fetchone()
    if old is None:
        revision = 1
        conn.execute("INSERT INTO interview_record(company_id, channel, stage, outcome, source, first_call_on, "
                     "recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (company_id, e.channel, e.stage, e.outcome, e.source, e.first_call_on, now))
    else:
        revision = old[0] + 1
        conn.execute("UPDATE interview_record SET channel = ?, stage = ?, outcome = ?, source = ?, first_call_on = ?, "
                     "recorded_at = ?, revision = ? WHERE company_id = ? AND revision = ?",
                     (e.channel, e.stage, e.outcome, e.source, e.first_call_on, now, revision, company_id, old[0]))
    append_event(conn, entity="company", entity_id=company_id, company_id=company_id, kind="interview_recorded",
                 actor="owner", at=now, idempotency_key=f"interview-record:{company_id}:{revision}", detail={
                     "channel": e.channel, "stage": e.stage, "outcome": e.outcome, "source": e.source,
                     "first_call_on": e.first_call_on, "revision": revision,
                     "text": f"Interview recorded: {CHANNELS[e.channel].lower()}, {STAGES[e.stage].lower()}"})


def apply(conn: sqlite3.Connection, outcomes: OutcomesFile, *, now: str) -> Plan:
    """Plan again inside the caller's transaction, then make every change. `OutcomesError` before any write when
    the plan has a problem; a writer's refusal raises too, and the caller's rollback undoes the run."""
    if not conn.in_transaction:
        raise ValueError("apply runs inside the caller's transaction")
    p = plan(conn, outcomes)
    if p.problems:
        raise OutcomesError(p.problems)
    for keep, lose in p.merges:
        merge_companies(conn, keep_id=keep, lose_id=lose, now=now, actor="owner")
    for e in p.adds:
        got = add_by_hand(conn, name=e.ref.name, reason=ADD_REASON, actor="owner", pursue=False)
        if got.status == "removed":
            raise OutcomesError([f"{e.ref.name} resolves to a company you removed (#{got.company_id}). Restore it "
                                 f"first, or give another company_id."])
        if conn.execute("SELECT 1 FROM interview_record WHERE company_id = ?", (got.company_id,)).fetchone():
            raise OutcomesError([f"{e.ref.name} resolves to #{got.company_id}, which already has a record. Give its "
                                 f"company_id instead of new_company."])
        _write(conn, got.company_id, e, now)
    for company_id, e in p.writes:
        _write(conn, company_id, e, now)
    return p
