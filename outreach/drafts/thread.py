"""What code knows about a follow-up's thread beside the brief. Reads only.

`named_roles` finds the posting the first email named (its link, whether it is still open, the day he applied to it):
readers of his follow-ups asked for exactly those, and the store had them while the drafter did not. `recent_lines`
gives the first and last sentence of his latest follow-ups, so a night of separate calls does not land on one wording.
"""
from __future__ import annotations

import re
import sqlite3

from outreach.drafting.sameness import ENDS, URL, core

__all__ = ["named_roles", "role_ground", "recent_lines"]

MAX_ROLES = 3    # one title in more cities than this says nothing about which one he meant
RECENT = 12
JOB_NUMBER = re.compile(r"\b(?=[a-z-]*\d{5})[a-z]{0,4}-?\d{5,}\b", re.I)
FOLLOWUP_STATES = ("drafted", "approved", "sending", "send_unknown", "sent")


def _words(text: str) -> str:
    return " " + " ".join(re.findall(r"[a-z0-9]+", text.lower())) + " "


def _marks(values) -> str:
    return ",".join("?" for _ in values)


def named_roles(conn: sqlite3.Connection, company_ids: list[int], first_email: str) -> list[dict]:
    """The postings `first_email` (subject and body) names, open ones first, at most `MAX_ROLES`; [] when it names none
    or too many to tell apart. A job number found in a posting's link wins; else the longest titles written out in the
    email. `applied_on` is his latest application to that role that has not ended, else None."""
    rows = conn.execute(f"SELECT posting_id, title, url, location, closed_at FROM posting "
                        f"WHERE company_id IN ({_marks(company_ids)})", company_ids).fetchall()
    numbers = {n.lower() for n in JOB_NUMBER.findall(URL.sub(" ", first_email))}
    found = [r for r in rows if numbers & {n.lower() for n in JOB_NUMBER.findall(r["url"].replace("_", " "))}]
    if not found:
        said = _words(first_email)
        named = {t for t in {_words(r["title"]) for r in rows} if len(t.split()) >= 2 and t in said}
        longest = {t for t in named if not any(t != other and t in other for other in named)}
        found = [r for r in rows if _words(r["title"]) in longest]
    live = [r for r in found if r["closed_at"] is None]
    found = live or found
    if not found or len(found) > MAX_ROLES:
        return []
    by_id, by_title = {}, {}  # oldest first, so the latest day stays
    for a in conn.execute(
            f"SELECT a.posting_id, a.applied_on, p.title FROM application a LEFT JOIN posting p USING (posting_id) "
            f"WHERE a.company_id IN ({_marks(company_ids)}) AND a.outcome = 'open' ORDER BY a.applied_on", company_ids):
        by_id[a["posting_id"]] = a["applied_on"]
        by_title[_words(a["title"] or "")] = a["applied_on"]
    # The same title on another posting (one job on two sites) counts only when this one has no application itself.
    return [{"title": r["title"], "url": r["url"], "location": r["location"], "open": r["closed_at"] is None,
             "applied_on": by_id.get(r["posting_id"]) or by_title.get(_words(r["title"]))} for r in found]


def role_ground(roles: list[dict]) -> str:
    """The numbers a follow-up may take from its named role: the job number in the link, and the day he applied."""
    return "\n".join(f"{r['title']} {r['location']} {r['url'].replace('_', ' ')} "
                     + (f"{r['applied_on']} {int(r['applied_on'][-2:])}" if r["applied_on"] else "") for r in roles)


def recent_lines(conn: sqlite3.Connection, message_id: int) -> list[list[str]]:
    """[first sentence, last sentence] of his `RECENT` newest follow-ups, newest first, greeting, links, sign-off and
    signature left out. `message_id` is the follow-up being written, left out."""
    out = []
    for row in conn.execute(
            f"SELECT body FROM message WHERE seq >= 1 AND state IN ({_marks(FOLLOWUP_STATES)}) AND message_id <> ? "
            "ORDER BY updated_at DESC, message_id DESC LIMIT ?", (*FOLLOWUP_STATES, message_id, RECENT)):
        parts = [p.strip() for p in ENDS.split(URL.sub(" ", core(row["body"]))) if p.strip()]
        if parts:
            out.append([parts[0], parts[-1]])
    return out
