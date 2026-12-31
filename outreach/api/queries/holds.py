"""The hold zone (his ruling, Dec 21): approved emails held because someone at the company replied stay parked, off
his to-do list, and come back only when something new comes from that company.

An approved email is held when its company (the survivor of any merge) is held by an email reply
(`company.held_by_touch`), as the Outbox's held rows are. It is parked unless the company has something new from a
person, on any touch of the merged family:

- a reply waiting for him (`own_mail.WAITING_SQL`: replied, unsorted, not answered since the person last wrote), or
- a sorted thread with a message after he last handled it (its first reply, his answer, or his sorting of the reply,
  the newest `reply_kind_set` event on the touch) that he has not answered since.

So a fresh reply keeps its company's held emails on his list until he answers or sorts it; then they park; a new
message from anyone there brings them back. Reads only.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

from outreach.api.queries.company import merge_parents, survivor_of
from outreach.sending.own_mail import WAITING_SQL

__all__ = ["HeldCompany", "HoldZone", "hold_zone"]

# Touch `t` has news for him: a reply waiting, or a message in a sorted thread after he last handled it.
NEWS_SQL = (f"({WAITING_SQL} OR (t.state = 'replied' AND EXISTS (SELECT 1 FROM inbound_message i WHERE "
            "i.touch_id = t.touch_id AND i.kind = 'human' AND i.received_at > max(t.replied_at, "
            "coalesce(t.answered_at, ''), coalesce((SELECT max(e.at) FROM event e WHERE e.entity = 'touch' "
            "AND e.entity_id = t.touch_id AND e.kind = 'reply_kind_set'), '')))))")


@dataclass(frozen=True)
class HeldCompany:
    company_id: int
    name: str
    emails: int


@dataclass
class HoldZone:
    parked: list[HeldCompany] = field(default_factory=list)  # nothing new from these: off his list
    back: list[HeldCompany] = field(default_factory=list)  # someone there wrote: waiting on him

    @property
    def parked_emails(self) -> int:
        return sum(c.emails for c in self.parked)

    @property
    def back_emails(self) -> int:
        return sum(c.emails for c in self.back)


def hold_zone(conn: sqlite3.Connection) -> HoldZone:
    parents = merge_parents(conn)
    companies = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT company_id, name, held_by_touch FROM company")}
    held: dict[int, int] = {}
    for (company_id,) in conn.execute(
            "SELECT p.company_id FROM message m JOIN touch t ON t.touch_id = m.touch_id "
            "JOIN person p ON p.person_id = t.person_id WHERE m.state = 'approved'"):
        owner = survivor_of(parents, company_id)
        if companies.get(owner, ("", None))[1] is not None:
            held[owner] = held.get(owner, 0) + 1
    if not held:
        return HoldZone()
    news = {survivor_of(parents, r[0]) for r in conn.execute(
        f"SELECT DISTINCT p.company_id FROM touch t JOIN person p ON p.person_id = t.person_id WHERE {NEWS_SQL}")}
    zone = HoldZone()
    for owner, n in sorted(held.items(), key=lambda kv: (-kv[1], companies[kv[0]][0].lower(), kv[0])):
        (zone.back if owner in news else zone.parked).append(HeldCompany(owner, companies[owner][0], n))
    return zone
