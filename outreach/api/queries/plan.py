"""Stored daily rows for Progress and draft notes for the note routes."""
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import date
from urllib.parse import urlsplit

from outreach.api.models.checks import Check
from outreach.api.models.plan import FindSomeone, NoteDraft, NoteFact, PlanCompany, PlanPerson, PlanRow, PlanStep
from outreach.api.models.watch import SourceLink
from outreach.api.queries.company import company_holds, merge_parents, person_ref
from outreach.api.queries.outcomes import by_ids, people_by_ids
from outreach.api.queries.queue import queue_facts
from outreach.api.queries.today import LANE_WORDS, build_entries
from outreach.outcomes.windows import day_bounds_utc
from outreach.plan.config import PlanConfig
from outreach.plan.fresh import as_utc
from outreach.plan.outbound import load_outbound
from outreach.plan.people import people_search_url
from outreach.plan.prospects import HANDOFF
from outreach.ranking.common import canonical_ids

EMAIL_DONE = ("approved", "sending", "send_unknown", "sent")  # the first email left drafted
SEARCH_PREFIX = "https://www.linkedin.com/search/results/people/"
ENTRY_SQL = "SELECT rowid, * FROM daily_list_entry"


def plan_entry_id(row: sqlite3.Row) -> int:
    """`PlanRow.entryId`: the entry's rowid. Change this one function if the table gains its own id."""
    return row["rowid"]


# ---------------------------------------------------------------------------------------------- the why

@dataclass(frozen=True)
class PlanWhy:
    """The parts of `daily_list_entry.why` the page needs, each None or empty when the stored value is missing or
    not of the stored type."""

    reason: str | None = None
    reason_sources: list[SourceLink] = field(default_factory=list)
    role_url: str | None = None
    role_title: str | None = None
    found_on: SourceLink | None = None
    find_someone: FindSomeone | None = None
    carried_from: str | None = None


def _url(value) -> str | None:
    """A plain http(s) link with a host, else None (the page opens it in a new tab)."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parts = urlsplit(value.strip())
    except ValueError:
        return None
    return value.strip() if parts.scheme in ("http", "https") and parts.hostname else None


def _text(value) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _link(value) -> SourceLink | None:
    if not isinstance(value, dict):
        return None
    label, url = _text(value.get("label")), _url(value.get("url"))
    return SourceLink(label=label, url=url) if label and url else None


def _iso_date(value) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value).isoformat() if len(value) == 10 else None
    except ValueError:
        return None


def parse_plan_why(text: str | None) -> PlanWhy:
    """Read exactly #15's `why` keys (`reason`, `reason_sources`, `role.url`, `role.title`, `person.found_on`,
    `find_someone.search_url` and `.handoff`, `carried_from`). Never raises: bad JSON or a wrong type is a missing
    value."""
    try:
        data = json.loads(text or "{}")
    except (TypeError, ValueError):
        data = {}
    if not isinstance(data, dict):
        return PlanWhy()
    sources = data.get("reason_sources")
    role = data.get("role") if isinstance(data.get("role"), dict) else {}
    person = data.get("person") if isinstance(data.get("person"), dict) else {}
    find = data.get("find_someone") if isinstance(data.get("find_someone"), dict) else {}
    search = _url(find.get("search_url"))
    handoff = _text(find.get("handoff"))
    return PlanWhy(
        reason=_text(data.get("reason")),
        reason_sources=[link for link in (_link(x) for x in sources) if link] if isinstance(sources, list) else [],
        role_url=_url(role.get("url")),
        role_title=_text(role.get("title")),
        found_on=_link(person.get("found_on")),
        find_someone=FindSomeone(search_url=search, handoff=handoff)
        if search and search.startswith(SEARCH_PREFIX) and handoff else None,
        carried_from=_iso_date(data.get("carried_from")),
    )


# ---------------------------------------------------------------------------------------------- notes

def stored_note_checks(raw) -> list[Check]:
    """The checks #15 stored with a note. Anything that does not read as a list of checks (not JSON, not a list, one
    element that is not a check) is one `block` check saying so, never an empty list: a note that had a block check
    must never show as clean."""
    try:
        data = json.loads(raw) if isinstance(raw, str) else None
    except ValueError:
        data = None
    if isinstance(data, list):
        try:
            return [Check.model_validate(c) for c in data]
        except (ValueError, TypeError):
            pass
    return [Check(code="checks_unreadable", severity="block", title="The stored checks could not be read",
                  detail="Save the note again to check it before you send it.", fix=None, spans=[])]


def note_draft(row: sqlite3.Row, cfg: PlanConfig) -> NoteDraft:
    """A `linkedin_draft` row as the page shows it. The checks are the stored ones (#15's `check_note`)."""
    try:
        facts = json.loads(row["facts"])
    except ValueError:
        facts = []
    shown = []
    for f in facts if isinstance(facts, list) else []:
        if not isinstance(f, dict) or not isinstance(f.get("text"), str):
            continue
        shown.append(NoteFact(text=f["text"], source=SourceLink(label=str(f.get("label") or ""),
                                                                url=str(f.get("url") or "")),
                              in_note=bool(f.get("in_note"))))
    return NoteDraft(
        note_id=row["draft_id"], text=row["body"], chars=len(row["body"]), max_chars=cfg.get("note", "max_chars"),
        reason_line=row["reason_line"], reason_state=row["reason_state"],
        # His own note is his reason (#9, 2026-10-26): only Claude's untouched text asks him to confirm its line.
        needs_your_line=row["reason_state"] == "proposed" and row["saved_by"] == "claude", facts=shown, checks=stored_note_checks(row["checks"]),
        saved_by=row["saved_by"],
        saved_at=row["updated_at"], revision=row["revision"])


def stored_facts(row: sqlite3.Row) -> list[dict]:
    """A draft's stored facts as #15 wrote them (`text`, `label`, `url`, `in_note`), for a save that keeps them."""
    try:
        facts = json.loads(row["facts"])
    except ValueError:
        return []
    return [f for f in facts if isinstance(f, dict) and isinstance(f.get("text"), str)] \
        if isinstance(facts, list) else []


def note_by_id(conn: sqlite3.Connection, note_id: int, cfg: PlanConfig) -> NoteDraft | None:
    row = conn.execute("SELECT * FROM linkedin_draft WHERE draft_id = ?", (note_id,)).fetchone()
    return note_draft(row, cfg) if row is not None else None


# ---------------------------------------------------------------------------------------------- rows

def entries_of(conn: sqlite3.Connection, list_date: str) -> list[sqlite3.Row]:
    """The plan's rows of one date, best rank first. A removed row ("not a fit") is not on the plan."""
    return conn.execute(f"{ENTRY_SQL} WHERE list_date = ? AND state <> 'removed' ORDER BY rank",
                        (list_date,)).fetchall()


def _first(rows, key: str) -> dict:
    """The oldest row for each value of `key` (the rows come oldest first)."""
    found: dict = {}
    for r in rows:
        found.setdefault(r[key], r)
    return found


def _company_asked(conn: sqlite3.Connection, entries: list[sqlite3.Row], cfg: PlanConfig) -> dict[int, PlanStep]:
    """The request step of each find-someone row (no person), by entry id: #15's company rule (`load_carried`), so the
    plan, the carry and the counts agree. The row is asked once anyone at its company (through merges) has a
    LinkedIn request or an email on or after the list date in #15's outbound read (`load_outbound`: touches, legacy
    email threads, the LinkedIn log). The step names the first such live touch; a contact with no touch behind it
    (an imported log entry, a first email still in the Outbox) gives no touch id and the New York start of its day."""
    if not entries:
        return {}
    canon = canonical_ids(conn)
    survivors = {canon.get(e["company_id"], e["company_id"]) for e in entries}
    days: dict[int, list[date]] = {}
    for o in load_outbound(conn, canon, tz=cfg.get("plan", "timezone"), company_ids=survivors):
        if o.channel in ("linkedin_request", "email"):
            days.setdefault(o.company_id, []).append(o.sent_on)
    family = survivors | {c for c, s in canon.items() if s in survivors}
    touches: dict[int, list[sqlite3.Row]] = {}
    for r in by_ids(conn, "SELECT company_id, touch_id, sent_at FROM outreach_touch WHERE undone_at IS NULL AND "
                          "channel IN ('linkedin_request', 'email') AND company_id IN ({ids}) "
                          "ORDER BY sent_at, touch_id", family):
        touches.setdefault(canon.get(r["company_id"], r["company_id"]), []).append(r)
    out = {}
    for e in entries:
        survivor = canon.get(e["company_id"], e["company_id"])
        listed = date.fromisoformat(e["list_date"])
        first = min((d for d in days.get(survivor, ()) if d >= listed), default=None)
        if first is None:
            continue
        start = day_bounds_utc(e["list_date"])[0]
        sent = next((r for r in touches.get(survivor, ()) if r["sent_at"] >= start), None)
        out[plan_entry_id(e)] = PlanStep(kind="request", touch_id=sent["touch_id"] if sent else None,
                                         at=sent["sent_at"] if sent else day_bounds_utc(first.isoformat())[0])
    return out


def build_rows(conn: sqlite3.Connection, entries: list[sqlite3.Row], cfg: PlanConfig,
               now: str | None = None) -> list[PlanRow]:
    """A `PlanRow` for each entry, in the entries' order, positions 1 up. One query per table, however many rows.
    `now` is the moment a company row's opening is aged at (default: the plan's moment for the list date)."""
    if not entries:
        return []
    parents = merge_parents(conn)
    daily = build_entries(conn, entries, parents, company_holds(conn))  # company, its facts and the open role
    person_ids = {e["person_id"] for e in entries if e["person_id"] is not None}
    people = people_by_ids(conn, person_ids)
    drafts = {r["person_id"]: r for r in by_ids(conn, "SELECT * FROM linkedin_draft WHERE person_id IN ({ids})",
                                                 person_ids)}
    requests: dict[int, list[sqlite3.Row]] = {}
    for t in by_ids(conn, "SELECT person_id, touch_id, sent_at FROM outreach_touch WHERE channel = 'linkedin_request' "
                          "AND undone_at IS NULL AND person_id IN ({ids}) ORDER BY sent_at, touch_id", person_ids):
        requests.setdefault(t["person_id"], []).append(t)
    posting_ids = {e["posting_id"] for e in entries if e["posting_id"] is not None}
    applied = _first(by_ids(conn, "SELECT posting_id, touch_id, sent_at FROM outreach_touch WHERE channel = "
                                  "'application' AND undone_at IS NULL AND posting_id IN ({ids}) "
                                  "ORDER BY sent_at, touch_id", posting_ids), "posting_id")
    email_people = {e["person_id"] for e in entries if e["channel"] == "email" and e["person_id"] is not None}
    threads: dict[int, sqlite3.Row] = {}
    for t in by_ids(conn, "SELECT touch_id, person_id FROM touch WHERE person_id IN ({ids}) ORDER BY touch_id",
                    email_people):
        threads[t["person_id"]] = t  # the newest thread is the Outbox item
    states = ",".join(f"'{s}'" for s in EMAIL_DONE)
    gone = {r["touch_id"]: r["at"] for r in by_ids(
        conn, f"SELECT touch_id, min(coalesce(approved_at, sent_at)) AS at FROM message WHERE seq = 0 "
              f"AND state IN ({states}) AND touch_id IN ({{ids}}) GROUP BY touch_id",
        {t["touch_id"] for t in threads.values()})}
    asked = _company_asked(conn, [e for e in entries if e["person_id"] is None and e["channel"] != "email"], cfg)
    parsed_all = [parse_plan_why(e["why"]) for e in entries]
    reasons = {plan_entry_id(e): p.reason or f"Ranked for {LANE_WORDS[e['list_group']]}."
               for e, p in zip(entries, parsed_all)}
    # Company first (#9): a company row's lines, as of the list's own date (every entry here shares it).
    facts = queue_facts(conn, entries, daily, canonical_ids(conn), cfg, date.fromisoformat(entries[0]["list_date"]),
                        reasons, now=as_utc(now) if now else None)
    rows = []
    for position, (e, d, parsed) in enumerate(zip(entries, daily, parsed_all), 1):
        person = people.get(e["person_id"]) if e["person_id"] is not None else None
        channel = "email" if e["channel"] == "email" else "linkedin_request"
        role = d.role
        email_touch = None
        steps: list[PlanStep] = []
        if channel == "email":
            thread = threads.get(e["person_id"])
            email_touch = thread["touch_id"] if thread is not None else None
            left = gone.get(email_touch)
            done = left is not None and left >= day_bounds_utc(e["list_date"])[0]
        else:
            start = day_bounds_utc(e["list_date"])[0]
            if person is not None:
                sent = next((t for t in requests.get(e["person_id"], []) if t["sent_at"] >= start), None)
                steps.append(PlanStep(kind="request", touch_id=sent["touch_id"] if sent else None,
                                      at=sent["sent_at"] if sent else None))
            else:
                steps.append(asked.get(plan_entry_id(e)) or PlanStep(kind="request", touch_id=None, at=None))
            app = applied.get(e["posting_id"]) if e["posting_id"] is not None else None
            if role is not None or app is not None:
                steps.append(PlanStep(kind="apply", touch_id=app["touch_id"] if app else None,
                                      at=app["sent_at"] if app else None))
            done = all(st.at is not None for st in steps)
        state = "done" if done else "skipped" if e["state"] == "backlog" else "todo"
        draft = drafts.get(e["person_id"]) if person is not None and channel == "linkedin_request" else None
        find = None
        queue = facts.get(plan_entry_id(e))
        if person is None:
            find = parsed.find_someone or FindSomeone(
                search_url=people_search_url(d.company.name), handoff=HANDOFF)
            if queue is not None:  # his saved search or the stored LinkedIn id, read now
                find = FindSomeone(search_url=queue.people_search_url, handoff=find.handoff)
        rows.append(PlanRow(
            entry_id=plan_entry_id(e), position=position, channel=channel, lane=e["list_group"],
            company=PlanCompany(**d.company.model_dump(), revision=d.revision),
            person=PlanPerson(person=person_ref(person), found_on=parsed.found_on) if person is not None else None,
            role=role, apply_url=(parsed.role_url or role.url or None) if role is not None else None,
            reason=reasons[plan_entry_id(e)],
            reason_sources=parsed.reason_sources, note=note_draft(draft, cfg) if draft is not None else None,
            find_someone=find, email_touch_id=email_touch, steps=steps, state=state,
            carried_from=parsed.carried_from, revision=e["revision"], queue=queue))
    return rows


def _desc(ts: str) -> str:
    """A canonical timestamp as a key that sorts newest first."""
    return "".join(chr(0x7f - ord(c)) for c in ts)


def in_pick_order(rows: list[PlanRow]) -> list[PlanRow]:
    """Top picks: rows with a new opening first (early career fits, then the others), each newest opening first,
    then the plan's own order; positions numbered again from 1."""
    def key(r: PlanRow) -> tuple:
        o = r.queue.opening if r.queue is not None else None
        if o is None or not o.fresh:
            return (2, "")
        return (0 if o.early_fit else 1, _desc(o.opened_at))
    ordered = sorted(rows, key=key)  # stable: the plan's own order after that
    return [r if r.position == i else r.model_copy(update={"position": i}) for i, r in enumerate(ordered, 1)]


def from_plan_job(conn: sqlite3.Connection, day: str) -> bool:
    """Whether the date's list is #15's people plan. The lean Today also stores lists (with `[today] lean_build` on,
    or from before the switch): its rows never name a channel, and no `plan` job built that date. Such a list is not
    the plan and is never repaired or rebuilt (its rowids may already key touches)."""
    if conn.execute("SELECT 1 FROM daily_list_entry WHERE list_date = ? AND channel IS NOT NULL LIMIT 1",
                    (day,)).fetchone() is not None:
        return True
    return conn.execute(
        "SELECT 1 FROM job_run WHERE job = 'plan' AND status = 'ok' AND json_valid(summary) "
        "AND json_extract(summary, '$.date') = ? AND ifnull(json_extract(summary, '$.status'), '') <> 'already_built' "
        "LIMIT 1", (day,)).fetchone() is not None


def plan_rows(conn: sqlite3.Connection, day: str, cfg: PlanConfig, now: str | None = None) -> list[PlanRow] | None:
    """The rows of the day's people plan, or None when there is none (no list, or a list the lean Today stored). Progress counts these rows."""
    if conn.execute("SELECT 1 FROM daily_list WHERE list_date = ?", (day,)).fetchone() is None \
            or not from_plan_job(conn, day):
        return None
    return in_pick_order(build_rows(conn, entries_of(conn, day), cfg, now))
