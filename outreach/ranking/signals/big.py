"""big: a big company hires through a steady process, so it ranks first (2026-12-21, his ranking rule).

One way: 1.0 for a big company (`outreach.ranking.big.big_why`: his big employer list, a size over 300, the giants
list, or many open roles or H-1B filings with no size on file), else 0.0. Its weight is larger than every other
weight but the staffing bottom push added together (the config loader checks it), and it counts in full whatever its
confidence, so a big company always ranks above one that is not big. `params` is the `[hide]` section, which holds the
size line and the likely-big bars.
"""
from __future__ import annotations

from outreach.ranking.big import big_why
from outreach.ranking.confidence import Assessment
from outreach.ranking.facts import RankFacts


class Big:
    name = "big"

    def __init__(self, params: dict):
        self.params = params

    def score(self, facts: RankFacts) -> Assessment:
        grade = facts.grade(self.name)
        why = big_why(size_low=facts.size_low, size_high=facts.size_high, size_confidence=facts.size_confidence,
                      size_locked=facts.size_locked, giant=facts.giant, band=facts.big_band,
                      open_roles=facts.open_postings, lca_software=facts.lca_software_most, hide=self.params)
        if why is not None:
            return Assessment(1.0, why.reason, grade)
        if facts.size_low is None and facts.size_high is None:
            return Assessment(0.0, "Size unknown", grade)
        return Assessment(0.0, "Not a big company", grade)
