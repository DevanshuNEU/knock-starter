"""People he emailed by hand outside Knock (#354, knock-link plan Task 3.2): one grouped question on Jobs.

His own sent mail (`own_sent`, #351) names people Knock does not know (`unknown`), and people Knock knows but never
emailed (`known_person`, matched by address, with no touch). Knock could still cold-email either one. `open_groups`
(read only) puts them in groups: by the company Knock holds for them (the person's company, else a company that owns
the address's domain), else by the domain. A group is left out when Knock could not email anyone in it anyway (a
closed, removed or no-go company; a no-go person or one who said no; a dead address) or when he dismissed that group
before: a dismissed group never comes back, new mail to it included.

Mail that is probably not a job contact (free mail, a job board's or payroll host, a school address, a known inbound
mailbox host, or only no-reply or test addresses) is marked `likely_not_job` so the page can fold it away. It is
still a question: nothing is added or dropped without his click.

`answer` is his click, inside the caller's one transaction:
- Add: each address becomes a person through Knock's own person rules (`add_person`, the MCP `record_people` rules
  with actor `owner`: matched by address first, no-go and said-no refused), at the group's company. A domain
  with no company in Knock gets one through `add_by_hand` (his add, the domain as its name and its locked domain)
  without pursuing it: work tier 3 and no promotion, and the company is held by his own hand thread (the hold every
  picker, drafter and the sender already respect), so Knock never looks for or drafts to anyone else there until he
  releases it. A company Knock already had is left as it was.
  A person with no touch gets one as imported history (`origin='import'`, open, his earliest email as the first
  message, `sent`, its real Message-ID, no Gmail id), so no first email or follow-up is ever drafted or sent to them
  and a reply to his thread is still matched. Free mail and school addresses have no company to add to, so their
  groups can only be dismissed.
- Dismiss: every row of the group becomes `dismissed`.
The rows become `confirmed` or `dismissed`; the event says how many, never an address.
"""
from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date

from outreach.drafts.followups import company_map, no_go_sets, resolve_company
from outreach.sources.byhand import add_by_hand
from outreach.sources.keys import classify_domain, registrable_domain
from outreach.store.writes import append_event

__all__ = ["OwnGroup", "AnswerResult", "OwnSentError", "open_groups", "answer", "add_person", "name_from_address",
           "ADD_REASON", "HAND_BODY"]

ADD_REASON = "He emailed people here by hand, outside Knock"
HAND_BODY = "Sent by hand outside Knock. Knock keeps no text of it."
NOTE = "He emailed them by hand outside Knock. The name comes from the address."
# Inbound mailboxes of hiring tools: a reply there reaches a form, not a person.
NOT_JOB_HOSTS = frozenset({"workablemail.com"})
_NOT_JOB_LOCAL = re.compile(r"^(no-?reply|do-?not-?reply|mailer-daemon|postmaster|bounces?|test)([-+._].*)?$")
_ASKED = ("unknown", "known_person")


class OwnSentError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code  # not_allowed
        self.message = message


@dataclass(frozen=True)
class OwnGroup:
    key: str                     # what an answer names: company:<id> or domain:<domain>
    name: str                    # the company's name, or the domain
    company_id: int | None       # the surviving company, when Knock has one
    domain: str
    addresses: tuple[str, ...]   # sorted, one per person
    emails: int
    first_sent: str              # UTC, his oldest email in the group
    last_sent: str               # UTC, his newest email in the group
    can_add: bool
    likely_not_job: bool
    own_ids: tuple[int, ...] = field(repr=False, default=())


@dataclass(frozen=True)
class AnswerResult:
    added: list[str]   # the groups his Add took in, by name
    dismissed: int     # how many groups his Dismiss put away


def _domain(address: str) -> str:
    host = address.rpartition("@")[2].strip().lower()
    return registrable_domain(host) or host


def _addable_domain(domain: str) -> bool:
    """A domain a company can be added for: a company's own (not free mail, payroll or a platform), not a school."""
    return classify_domain(domain) == "company" and not domain.endswith(".edu") and domain not in NOT_JOB_HOSTS


def _company_for_domain(conn: sqlite3.Connection, domain: str) -> int | None:
    """The company that owns a domain: a domain fact Knock holds (not a guess), else someone Knock knows there. A
    free-mail or school domain belongs to no company, whoever else uses it."""
    if not _addable_domain(domain):
        return None
    row = conn.execute("SELECT company_id FROM evidence WHERE fact = 'domain' AND value = ? AND confidence <> 'guess' "
                       "ORDER BY company_id LIMIT 1", (domain,)).fetchone()
    if row is None:
        row = conn.execute("SELECT company_id FROM person WHERE email LIKE ? ORDER BY person_id LIMIT 1",
                           (f"%@{domain}",)).fetchone()
    return row[0] if row is not None else None


@dataclass
class _Row:
    own_id: int
    address: str
    sent_at: str
    status: str
    key: str
    company_id: int | None
    domain: str


def _rows(conn: sqlite3.Connection) -> tuple[list[_Row], set[str]]:
    """Every row still to ask about, with its group key, and the keys of the groups he dismissed."""
    companies = company_map(conn)
    no_go_people, no_go_companies = no_go_sets(conn, companies)
    said_no = {r[0] for r in conn.execute(
        "SELECT person_id FROM touch WHERE reply_kind IN ('said_no', 'asked_to_stop') UNION "
        "SELECT person_id FROM outreach_touch WHERE person_id IS NOT NULL AND undone_at IS NULL "
        "AND reply_kind IN ('said_no', 'asked_to_stop')")}
    by_domain: dict[str, int | None] = {}

    def survivor(company_id: int | None) -> int | None:
        return resolve_company(companies, company_id)[-1] if company_id in companies else None

    asked: list[_Row] = []
    dismissed: set[str] = set()
    for r in conn.execute(
            "SELECT o.own_id, o.to_addr, o.sent_at, o.status, o.match, p.person_id, p.company_id, "
            "EXISTS (SELECT 1 FROM touch t WHERE t.person_id = p.person_id) AS has_touch, "
            "EXISTS (SELECT 1 FROM bounced_address b WHERE b.address = o.to_addr) AS bounced "
            "FROM own_sent o LEFT JOIN person p ON p.email = o.to_addr "
            "WHERE o.status IN ('unknown', 'known_person', 'dismissed') ORDER BY o.sent_at, o.own_id"):
        domain = _domain(r["to_addr"])
        if r["person_id"] is not None:
            company_id = survivor(r["company_id"])
        else:
            if domain not in by_domain:
                by_domain[domain] = survivor(_company_for_domain(conn, domain))
            company_id = by_domain[domain]
        key = f"company:{company_id}" if company_id is not None else f"domain:{domain}"
        if r["status"] == "dismissed":
            dismissed.add(key)
            continue
        if r["status"] == "known_person" and r["match"] != "address":
            continue  # tied to one of Knock's threads: Knock already writes to that person
        if r["has_touch"] or r["bounced"] or r["person_id"] in no_go_people or r["person_id"] in said_no:
            continue
        if company_id is not None and (companies[company_id]["status"] in ("closed", "removed")
                                       or company_id in no_go_companies):
            continue
        asked.append(_Row(r["own_id"], r["to_addr"], r["sent_at"], r["status"], key, company_id, domain))
    return asked, dismissed


def _likely_not_job(company_id: int | None, domain: str, addresses: Sequence[str]) -> bool:
    if company_id is not None:
        return False
    if not _addable_domain(domain):
        return True
    return all(_NOT_JOB_LOCAL.match(a.partition("@")[0]) for a in addresses)


def open_groups(conn: sqlite3.Connection) -> list[OwnGroup]:
    """The groups to ask about, newest email first. Read only."""
    asked, dismissed = _rows(conn)
    grouped: dict[str, list[_Row]] = {}
    for row in asked:
        if row.key not in dismissed:
            grouped.setdefault(row.key, []).append(row)
    names = dict(conn.execute("SELECT company_id, name FROM company").fetchall())
    groups = []
    for key, rows in grouped.items():
        first = rows[0]
        addresses = tuple(sorted({r.address for r in rows}))
        groups.append(OwnGroup(
            key=key, name=names[first.company_id] if first.company_id is not None else first.domain,
            company_id=first.company_id, domain=first.domain, addresses=addresses, emails=len(rows),
            first_sent=min(r.sent_at for r in rows), last_sent=max(r.sent_at for r in rows),
            can_add=first.company_id is not None or _addable_domain(first.domain),
            likely_not_job=_likely_not_job(first.company_id, first.domain, addresses),
            own_ids=tuple(r.own_id for r in rows)))
    groups.sort(key=lambda g: (g.last_sent, g.key), reverse=True)
    return groups


def name_from_address(address: str) -> str:
    """A person's name from their address, the only thing his Sent folder gives: `jane.doe` is "Jane Doe". Digits
    are dropped unless nothing else is left."""
    local = address.partition("@")[0]
    words = [w for w in re.split(r"[._+\-\s]+", re.sub(r"\d+", " ", local)) if w]
    return " ".join(w.capitalize() for w in words) or local


def add_person(conn: sqlite3.Connection, company_id: int, address: str, now: str) -> int | None:
    """One person at the company through Knock's own person rules (`record_people`, actor `owner`): someone known
    by this address is reused, never added again. Returns the person id, or None when the rules refused them (a
    no-go person, or one who said no: Knock writes to them anyway never). A refusal for the whole company (removed,
    no-go, a dead address) is an OwnSentError."""
    from outreach.mcp.tools import Ctx, ToolError
    from outreach.mcp.tools.people import PersonIn, clean_people, record_people
    want = clean_people([PersonIn(name=name_from_address(address), role_kind="other", email=address, notes=NOTE)])
    try:
        out = record_people(Ctx(conn=conn, now=now, today=date.fromisoformat(now[:10])), company_id, want,
                            actor="owner")
    except ToolError as err:
        raise OwnSentError("not_allowed", f"{err.message} Nothing was saved.") from None
    result = out["results"][0]
    return result["person_id"] if not result["refused"] else None


def _placeholder(own_id: int) -> str:
    return f"<own-{own_id}@outreach.invalid>"


def _touch(conn: sqlite3.Connection, person_id: int, first: sqlite3.Row, now: str) -> int:
    """The person's touch: theirs when they have one, else a new one as imported history of his first hand email."""
    row = conn.execute("SELECT touch_id FROM touch WHERE person_id = ?", (person_id,)).fetchone()
    if row is not None:
        return row[0]
    rfc = first["rfc_message_id"]
    if not rfc or conn.execute("SELECT 1 FROM message WHERE rfc_message_id = ?", (rfc,)).fetchone():
        rfc = _placeholder(first["own_id"])
    touch_id = conn.execute(
        "INSERT INTO touch(person_id, origin, state, gmail_thread_id, first_rfc_id, first_sent_at, account_id, "
        "created_at, updated_at) VALUES (?, 'import', 'open', ?, ?, ?, ?, ?, ?)",
        (person_id, first["thread_id"], rfc, first["sent_at"], first["account_id"], now, now)).lastrowid
    conn.execute(
        "INSERT INTO message(touch_id, seq, state, subject, body, saved_by, rfc_message_id, sent_at, created_at, "
        "updated_at) VALUES (?, 0, 'sent', ?, ?, 'owner', ?, ?, ?, ?)",
        (touch_id, first["subject"] or "(no subject)", HAND_BODY, rfc, first["sent_at"], now, now))
    company = conn.execute("SELECT company_id FROM person WHERE person_id = ?", (person_id,)).fetchone()[0]
    append_event(conn, entity="touch", entity_id=touch_id, company_id=company, kind="hand_sent_added",
                 actor="owner", at=now, idempotency_key=f"hand_sent_added:{touch_id}",
                 detail={"first_sent_at": first["sent_at"], "account_id": first["account_id"]})
    return touch_id


def _hold(conn: sqlite3.Connection, company_id: int, touch_id: int, now: str) -> None:
    """Hold a company he made from the question by his own hand thread, as a reply's hold does: the first drafter, the
    follow-up drafter, the sender and every people picker leave a held company alone. He releases it on its page."""
    conn.execute("UPDATE company SET held_by_touch = ?, held_at = ?, revision = revision + 1 "
                 "WHERE company_id = ? AND held_by_touch IS NULL", (touch_id, now, company_id))
    append_event(conn, entity="company", entity_id=company_id, company_id=company_id, kind="held", actor="owner",
                 at=now, idempotency_key=f"held:{company_id}:{touch_id}:hand",
                 detail={"touch_id": touch_id, "why": "his own email thread, sent by hand outside Knock"})


def _add(conn: sqlite3.Connection, group: OwnGroup, now: str,
         add_person: Callable[[sqlite3.Connection, int, str, str], int | None]) -> None:
    company_id, created = group.company_id, False
    if company_id is None:
        made = add_by_hand(conn, name=group.domain, reason=ADD_REASON, domain=group.domain, actor="owner",
                           pursue=False)
        if made.status == "removed":
            raise OwnSentError("not_allowed", f"{group.name} was removed from Knock. Nothing was saved.")
        company_id, created = made.company_id, made.created
    marks = ",".join("?" * len(group.own_ids))
    rows = conn.execute(f"SELECT * FROM own_sent WHERE own_id IN ({marks}) ORDER BY sent_at, own_id",
                        group.own_ids).fetchall()
    first_touch = None
    for address in group.addresses:
        mine = [r for r in rows if r["to_addr"] == address]
        person_id = add_person(conn, company_id, address, now)
        touch_id = _touch(conn, person_id, mine[0], now) if person_id is not None else None
        first_touch = first_touch or touch_id
        conn.executemany("UPDATE own_sent SET status = 'confirmed', person_id = ?, touch_id = ? WHERE own_id = ?",
                         [(person_id, touch_id, r["own_id"]) for r in mine])
    if created and first_touch is not None:
        _hold(conn, company_id, first_touch, now)
    append_event(conn, entity="company", entity_id=company_id, company_id=company_id, kind="hand_sent_confirmed",
                 actor="owner", at=now, detail={"people": len(group.addresses), "emails": group.emails,
                                                   "text": f"Added {len(group.addresses)} people he emailed by hand"})


def answer(conn: sqlite3.Connection, keys: Sequence[str], *, add: bool, now: str,
           add_person: Callable[[sqlite3.Connection, int, str, str], int | None] = add_person) -> AnswerResult:
    """His Add (`add=True`) or Dismiss for the groups `keys` names, in the caller's transaction. Every key must be a
    group waiting now, and an Add needs a group that can be added; otherwise nothing is saved."""
    waiting = {g.key: g for g in open_groups(conn)}
    picked = []
    for key in dict.fromkeys(keys):
        group = waiting.get(key)
        if group is None:
            raise OwnSentError("not_allowed", "That group is not waiting for an answer now. Nothing was saved.")
        if add and not group.can_add:
            raise OwnSentError("not_allowed", f"{group.name} is not a company Knock can add people to. Dismiss it "
                                              "instead. Nothing was saved.")
        picked.append(group)
    if add:
        for group in picked:
            _add(conn, group, now, add_person)
        return AnswerResult(added=[g.name for g in picked], dismissed=0)
    for group in picked:
        conn.executemany("UPDATE own_sent SET status = 'dismissed' WHERE own_id = ?", [(i,) for i in group.own_ids])
        append_event(conn, entity="sender", company_id=group.company_id, kind="hand_sent_dismissed",
                     actor="owner", at=now, detail={"group": group.name, "emails": group.emails})
    return AnswerResult(added=[], dismissed=len(picked))
