"""What one E-Verify search says about one company, read the way the October lookups read it (refresh/work/everify).

`query_for(name)` is the one name Knock searches: the company's name without a legal suffix, a "(formerly ...)" part
or a .ai, .com or .io ending. The search is a substring match, so "Moonlake" also finds "Moonlake AI Inc".

`judge(name, rows)` decides from the records the search returned. A record matches when its legal name or DBA is the
company's name followed only by legal or generic words ("Inc", "LLC", "Technologies", "AI", "Labs"); "Moonlake
Immunotherapeutics" does not match "Moonlake AI".

- `enrolled`: the matching records with an Open account all belong to one employer.
- `not_enrolled`: records match, and none of them is Open (every account was terminated).
- `unclear`, and no fact is stored: no record matches (its legal name may differ), open records of more than one
  employer match, or the search found too many records to read. The row keeps its Check E-Verify link.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from outreach.everify.search import TOO_MANY

__all__ = ["Verdict", "query_for", "judge"]

SUFFIX = {"inc", "incorporated", "llc", "l l c", "corp", "corporation", "co", "ltd", "limited", "pbc", "lp", "llp",
          "company", "plc", "pc", "the"}
GENERIC = {"ai", "labs", "lab", "inc", "technologies", "technology", "computing", "the", "co", "hq"}
TAIL = GENERIC | {"tech", "systems", "software", "robotics", "health", "intelligence", "data", "research", "security",
                  "io", "app", "platform", "studios", "holdings", "group", "us", "usa", "america", "international",
                  "global", "services", "solutions", "dba"}

Result = Literal["enrolled", "not_enrolled", "unclear"]


@dataclass(frozen=True)
class Verdict:
    result: Result
    detail: str  # in plain words: the record it matched, or why it is unclear
    record: dict | None = None  # the matching record, for `enrolled` and `not_enrolled`


def _norm(s: str | None) -> str:
    s = (s or "").lower().replace("&", " and ")
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", s).split())


def _words(s: str | None) -> list[str]:
    w = _norm(s).split()
    while w and w[-1] in SUFFIX:
        w.pop()
    while w and w[0] == "the":
        w.pop(0)
    return w


def query_for(name: str) -> str:
    """The one name to search for a company."""
    n = re.sub(r"\s*\((?:formerly\s+)?[^)]*\)\s*$", "", name or "").strip()
    n = re.sub(r",?\s+(?:inc|incorporated|llc|corp|corporation|ltd|pbc)\.?$", "", n, flags=re.I).strip()
    if not n.lower().endswith("study.com"):
        n = re.sub(r"\.(ai|com|io)$", "", n, flags=re.I)
    return n.strip() or (name or "").strip()


def _brands(name: str) -> list[list[str]]:
    w = _words(query_for(name))
    core = [x for x in w if x not in GENERIC] or w
    return [b for i, b in enumerate((w, core)) if b and b not in (w, core)[:i]]


def _matches(row: dict, brands: list[list[str]]) -> bool:
    """The legal name or DBA is the brand (spaces ignored: ElevenLabs is Eleven Labs) plus only legal or generic words."""
    for field in ("Employer", "Doing Business As"):
        w = _words(row.get(field))
        for b in brands:
            joined = "".join(b)
            k = next((k for k in range(1, len(w) + 1) if "".join(w[:k]) == joined), None)
            if k is not None and all(x in TAIL or x in SUFFIX for x in w[k:]):
                return True
    return False


def _sites(row: dict) -> int:
    n = row.get("SUM(Number of Hiring Sites)")
    return n if isinstance(n, int) else 0


def describe(row: dict) -> str:
    """One record in plain words: "Moonlake AI Inc, enrolled 1/21/2026, hiring in CA"."""
    parts = [str(row.get("Employer") or "").strip()]
    if row.get("Account Status") == "Open":
        parts.append(f"enrolled {row.get('Date Enrolled')}")
    else:
        ended = row.get("Date Terminated") or ""
        parts.append(f"account closed {ended}".strip())
    states = row.get("Hiring Site Locations")
    if isinstance(states, str) and states and states != "%null%":
        parts.append(f"hiring in {states}")
    return ", ".join(p for p in parts if p)


def judge(name: str, rows: list[dict] | str) -> Verdict:
    if rows == TOO_MANY or not isinstance(rows, list):
        return Verdict("unclear", "Too many records hold that name to read.")
    brands = _brands(name)
    hits = [r for r in rows if _matches(r, brands)]
    if not hits:
        return Verdict("unclear", "No record under that name. Its legal name may differ.")
    open_ = [r for r in hits if r.get("Account Status") == "Open"]
    if not open_:
        best = hits[0]
        return Verdict("not_enrolled", "Only closed accounts: " + describe(best), best)
    employers = {" ".join(_words(r.get("Employer"))) for r in open_}
    if len(employers) > 1:
        names = sorted({str(r.get("Employer")).rstrip(". ") for r in open_})
        shown = "; ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
        return Verdict("unclear", f"Open records of {len(names)} employers match: {shown}.")
    best = sorted(open_, key=lambda r: -_sites(r))[0]
    return Verdict("enrolled", describe(best), best)
