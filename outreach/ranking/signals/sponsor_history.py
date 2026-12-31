"""sponsor_history: an employer that has used E-Verify or sponsored H-1B before knows the paperwork (2026-12-21, his
ranking rule: after big companies, E-Verify or H-1B history comes next).

One way: 1.0 when the company is enrolled in E-Verify, the H-1B list holds USCIS approvals for its name, or it has
DOL LCA evidence with software filings; else 0.0. With no H-1B list built that part is unknown and adds nothing. Its
weight is larger than every weight below it added together (the config loader checks it), and it counts in full
whatever its confidence, so among companies equal on `big` the one with this history ranks first.
"""
from __future__ import annotations

from outreach.ranking.confidence import Assessment
from outreach.ranking.facts import RankFacts


def history(facts: RankFacts) -> list[str]:
    """The history the company has, in words; empty when none is on record."""
    found = []
    if facts.everify == "enrolled":
        found.append("E-Verify enrolled")
    if facts.h1b_approvals:
        found.append(f"{facts.h1b_approvals:,} H-1B approvals on the H-1B list")
    if facts.lca_software_most > 0:
        found.append("software H-1B filings (LCA) on record")
    return found


class SponsorHistory:
    name = "sponsor_history"

    def __init__(self, params: dict | None = None):
        self.params = params or {}

    def score(self, facts: RankFacts) -> Assessment:
        grade = facts.grade(self.name)
        found = history(facts)
        if found:
            return Assessment(1.0, "Sponsor history: " + "; ".join(found), grade)
        return Assessment(0.0, "No E-Verify, H-1B or LCA record", grade)
