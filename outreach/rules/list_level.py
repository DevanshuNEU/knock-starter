"""Whether a title reads above his level, for the job list only (2026-12-21, big companies seen): a posting that states
no level at a big company counts as his level unless its title reads senior or lead.

It decides no posting: the decision stays in `decide.py`, and nothing here is stored. So this file is in
`version.NOT_RULES` and a change to it never needs a rules rebuild.
"""
import re

from .title import _MTS

_READS_SENIOR = re.compile(r"\b(senior|sr|staff|principal|lead|leader|manager|director|head|architect|distinguished|"
                           r"fellow|vp|vice president|chief|supervisor)\b", re.IGNORECASE)


def reads_senior(title: str | None) -> bool:
    """True when a title reads above his level: senior, staff, principal, lead, manager and the like. "Member of
    technical staff" is MTS first, so its "staff" never counts."""
    return bool(title) and _READS_SENIOR.search(_MTS.sub("MTS", title)) is not None
