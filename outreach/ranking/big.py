"""Whether a company is big, and why (2026-12-21, his ranking rule: big companies first, they hire through a steady
process). Pure: the facts loader grades by it and the `big` signal scores by it, so the two never disagree.

A company is big, in this order:

1. on his big employer list (`big_employer`, written by `python -m outreach.sources import-big`), at its headcount
   band;
2. a size on record over `hide.size_over` (300) people: the high end of the range the facts loader picked, else its
   low end;
3. on the giants list (`giants.toml`), unless he set its size by hand at or under `hide.size_over`;
4. with no size on file, more open roles than `hide.likely_large_open_roles` or more software H-1B filings in one
   fiscal year than `hide.likely_large_lca_software`.

Nothing here hides a company.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from outreach.ranking.giants import Giant

__all__ = ["BIG_KINDS", "BAND_TEXT", "BigWhy", "big_why"]

BIG_KINDS = ("list", "size", "giant", "likely")
# The big employer list's headcount bands, by their low end.
BAND_TEXT = {300: "300 to 1,000 people", 1000: "1,000 to 10,000 people", 10000: "10,000+ people"}


@dataclass(frozen=True)
class BigWhy:
    kind: str    # one of BIG_KINDS
    reason: str  # plain words, for the signal's reason


def _span(low: int | None, high: int | None) -> str:
    if low is None:
        return f"{high:,}"
    if high is None or high == low:
        return f"{low:,}"
    return f"{low:,} to {high:,}"


def big_why(*, size_low: int | None, size_high: int | None, size_confidence: str | None, size_locked: bool,
            giant: Giant | None, band: int | None, open_roles: int, lca_software: int,
            hide: Mapping) -> BigWhy | None:
    """Why the company is big, or None when nothing says so. `hide` is the ranker config's `[hide]` section."""
    over = hide["size_over"]
    if band is not None:
        return BigWhy("list", f"On the big employer list, {BAND_TEXT.get(band, f'{band:,} or more people')}")
    people = size_high if size_high is not None else size_low
    if people is not None and people > over:
        how = size_confidence or "guess"
        return BigWhy("size", f"Over {over} people: {_span(size_low, size_high)} ({how})")
    if giant is not None and not (size_locked and people is not None and people <= over):
        return BigWhy("giant", giant.reason())
    if people is None:
        signs = []
        if open_roles > hide["likely_large_open_roles"]:
            signs.append(f"{open_roles:,} open roles")
        if lca_software > hide["likely_large_lca_software"]:
            signs.append(f"{lca_software:,} software H-1B filings in one fiscal year")
        if signs:
            return BigWhy("likely", "Likely big, size not on file: " + "; ".join(signs))
    return None
