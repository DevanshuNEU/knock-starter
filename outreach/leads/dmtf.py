"""DMtheFounder's free sample as a source of founder posts (#341, #9 founder posts ruling 2026-11-30).

One keyless GET of `/api/v1/sample` gives the 10 newest roles, "refreshed every 5 minutes", with the company site, the
founder's X handle and where the post came from (X, Hacker News or a founder's form). At about 50 new roles a week a
read every 30 minutes misses none. The post link itself needs a key and stays empty (`post_url: null`); the row links
to the role's DMtheFounder page and the founder's X profile instead. Its terms allow the API "in your own tools" and
forbid combining it with other sources to find founders' contact details, so nothing here looks anyone up.

Error is not empty: an HTTP error, a body that is not JSON or a body without a `data` list raises `DmtfError`. A read
with nothing new is a real answer.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from outreach.leads.rules import LeadsConfig, dmtf_verdict
from outreach.leads.store import LeadIn, insert_lead
from outreach.net import HttpClient
from outreach.store import iso_utc

__all__ = ["DmtfError", "PollReport", "parse_sample", "poll"]


class DmtfError(Exception):
    """DMtheFounder did not give a usable answer."""


@dataclass
class PollReport:
    read: int = 0
    added: int = 0
    fit: int = 0
    skipped: int = 0  # rows without an id or a link

    def line(self) -> str:
        skipped = f", {self.skipped} unreadable" if self.skipped else ""
        return f"leads: read {self.read}, added {self.added} ({self.fit} fit){skipped}"


@dataclass(frozen=True)
class _Role:
    lead: LeadIn
    functions: tuple[str, ...]
    salary: str | None


def _iso(value: object) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return iso_utc(value)
    except ValueError:
        return None


def _text(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def parse_sample(body: object) -> tuple[list[_Role], int]:
    """The roles in a sample answer and the count of rows it could not read."""
    if not isinstance(body, dict) or not isinstance(body.get("data"), list):
        raise DmtfError("the sample answer has no data list")
    roles, skipped = [], 0
    for row in body["data"]:
        if not isinstance(row, dict) or not _text(row.get("id")) or not str(row.get("url", "")).startswith("https://"):
            skipped += 1
            continue
        company = row.get("company") if isinstance(row.get("company"), dict) else {}
        author = row.get("author") if isinstance(row.get("author"), dict) else {}
        post_url = _text(row.get("post_url"))
        lead = LeadIn(
            source="dmtf", source_key=row["id"], url=row["url"], title=_text(row.get("title")) or "Untitled role",
            text=_text(row.get("why_worth_it")) or "",
            post_url=post_url if post_url and post_url.startswith("https://") else None,
            author_handle=_text(author.get("handle")), author_name=_text(author.get("name")),
            author_role=_text(author.get("role")), company_name=_text(company.get("name")),
            company_website=_text(company.get("website")), location=_text(row.get("location")),
            role_category=_text(row.get("role_category")), posted_at=_iso(row.get("published_at")),
            expires_at=_iso(row.get("expires_at")))
        functions = tuple(f for f in row.get("functions") or () if isinstance(f, str))
        roles.append(_Role(lead, functions, _text(row.get("salary"))))
    return roles, skipped


def poll(conn: sqlite3.Connection, client: HttpClient, now: str, cfg: LeadsConfig) -> PollReport:
    """Read the sample once and store each role not seen before, with its verdict."""
    try:
        reply = client.get(cfg.sample_url, {"accept": "application/json"})
    except Exception as err:  # net.FetchError and anything else the client raises
        raise DmtfError(f"could not reach DMtheFounder: {err}") from err
    if reply.status != 200:
        raise DmtfError(f"DMtheFounder answered HTTP {reply.status}")
    try:
        body = reply.json()
    except ValueError as err:
        raise DmtfError(f"DMtheFounder's answer is {err}") from err
    roles, skipped = parse_sample(body)
    report = PollReport(read=len(roles), skipped=skipped)
    for role in roles:
        lead = role.lead
        verdict, why = dmtf_verdict(lead.title, role.functions, lead.role_category, lead.location, salary=role.salary)
        if insert_lead(conn, lead, verdict=verdict, why=why, warning="", now=now) is not None:
            report.added += 1
            report.fit += verdict == "fit"
    return report
