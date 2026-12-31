"""Which Knock companies a mock folder may mean (#349).

A folder is matched by the exact name key (`store.writes.name_key`) of its name: the brief's company name, else the
folder name. The folder name alone is the wrong guess when the brief names the company ("aarhus" is "Aarhus AI"). A
key under 4 letters never matches ("gm"). The key is looked up in every company's own name, its stored name keys and
its name aliases, and each hit is followed through `merged_into` to its survivor; a removed company is out.

Only a survivor with at least one person, on it or on a duplicate merged into it, counts: a company with no people
has nothing to stop, and a name hit on an empty record is the likeliest wrong match (the "stanhope" folder hits an
unrelated Stanhope with nobody on it). One such company is `one`, two or more are `many`, none is `none`.
"""
from __future__ import annotations

import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Literal

from outreach.interviews.folders import MockCompany
from outreach.store.writes import name_key

__all__ = ["Match", "NameIndex", "match_mock", "MIN_KEY"]

MIN_KEY = 4
# The company_alias sources that are a name (the others are ATS tokens, FEINs and profile links).
NAME_SOURCES = ("name", "hand", "import", "merge", "dba", "legal_name")


@dataclass(frozen=True)
class Match:
    kind: Literal["one", "many", "none"]
    candidates: list[int] = field(default_factory=list)  # surviving company ids with people, lowest id first


class NameIndex:
    """Every company's name keys, survivors and people counts, read once for a whole pass over the folders."""

    def __init__(self, conn: sqlite3.Connection):
        rows = conn.execute("SELECT company_id, name, status, merged_into FROM company").fetchall()
        self.merged = {r["company_id"]: r["merged_into"] for r in rows}
        self.status = {r["company_id"]: r["status"] for r in rows}
        self.keys: dict[str, set[int]] = defaultdict(set)
        for r in rows:
            self.keys[name_key(r["name"])].add(r["company_id"])
        for key, cid in conn.execute("SELECT name_key, company_id FROM company_name_key"):
            self.keys[key].add(cid)
        marks = ",".join("?" * len(NAME_SOURCES))
        for key, cid in conn.execute(f"SELECT alias_key, company_id FROM company_alias WHERE source IN ({marks})",
                                     NAME_SOURCES):
            self.keys[key].add(cid)
        self.people: Counter = Counter()
        for cid, n in conn.execute("SELECT company_id, count(*) FROM person GROUP BY company_id"):
            self.people[self.survivor(cid)] += n
        self.emailed = {self.survivor(cid) for (cid,) in conn.execute(
            "SELECT DISTINCT p.company_id FROM touch t JOIN person p ON p.person_id = t.person_id "
            "WHERE t.first_sent_at IS NOT NULL")}

    def survivor(self, company_id: int) -> int:
        seen = {company_id}
        current = company_id
        while self.merged.get(current) is not None:
            current = self.merged[current]
            if current in seen:
                raise RuntimeError(f"company {company_id} is in a merge cycle at {current}")
            seen.add(current)
        return current

    def hits(self, key: str) -> list[int]:
        if len(key) < MIN_KEY:
            return []
        found = {self.survivor(cid) for cid in self.keys.get(key, ())}
        return sorted(cid for cid in found if self.status.get(cid) != "removed" and self.people[cid] > 0)


def match_mock(conn: sqlite3.Connection, mock: MockCompany, index: NameIndex | None = None) -> Match:
    index = index or NameIndex(conn)
    candidates = index.hits(name_key(mock.name))
    if not candidates:
        return Match("none")
    return Match("one" if len(candidates) == 1 else "many", candidates)
