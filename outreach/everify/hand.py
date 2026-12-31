"""His own E-Verify answer, from the Check E-Verify link on Apply today (job plan step 7).

He opens the public search, looks at what it shows, and clicks Enrolled or Not enrolled. That stores one locked hand
`everify` fact (confirmed, source the public search page, observed today in New York): `company_fact` picks it over any
lookup, the lookup job never asks for that company again, and Apply today re-ranks the row on its next read. A second
click with the same answer stores nothing; a different answer stores a new hand row, and the newest hand row wins.
"""
from __future__ import annotations

import sqlite3
from typing import Literal

from outreach.everify.search import PAGE
from outreach.outcomes.windows import ny_day
from outreach.review.hand import write_hand_fact
from outreach.rules.facts import EvidenceDraft

__all__ = ["QUOTE", "record_hand"]

QUOTE = "He checked the public E-Verify Employer Search."


def record_hand(conn: sqlite3.Connection, company_id: int, value: Literal["enrolled", "not_enrolled"], now: str) -> bool:
    """Store his answer for `company_id` (already the survivor of any merge). Returns False when the same answer is the
    company's E-Verify fact already, by his hand, and nothing was written."""
    row = conn.execute("SELECT value, locked FROM company_fact WHERE company_id = ? AND fact = 'everify'",
                       (company_id,)).fetchone()
    if row is not None and row[0] == value and row[1] == 1:
        return False
    write_hand_fact(conn, company_id, EvidenceDraft("everify", value, "confirmed", "hand", source_ref=PAGE, quote=QUOTE,
                                                    observed_on=ny_day(now)), now=now)
    return True
