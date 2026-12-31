"""The `lead_post` table (migration 0021): one row per founder post, its verdict and his mark (#341)."""
from __future__ import annotations

import hashlib
import re
import sqlite3
import urllib.parse
from dataclasses import dataclass

from outreach.sources.keys import registrable_domain

__all__ = ["LeadIn", "STATUSES", "insert_lead", "match_company", "record_poll", "set_status", "text_hash"]

STATUSES = ("new", "dm_sent", "emailed", "skipped")
_MIN_HASH_CHARS = 40  # shorter texts ("We're hiring!") are too common to call a copy
_URL = re.compile(r"https?://\S+")
_HANDLE = re.compile(r"@\w+")
_SPACE = re.compile(r"\s+")


@dataclass(frozen=True)
class LeadIn:
    """One post as a source read it, before the verdict."""
    source: str  # dmtf or x_clip
    source_key: str
    url: str
    title: str
    text: str
    post_url: str | None = None
    author_handle: str | None = None
    author_name: str | None = None
    author_role: str | None = None
    company_name: str | None = None
    company_website: str | None = None
    location: str | None = None
    role_category: str | None = None
    posted_at: str | None = None
    expires_at: str | None = None


def text_hash(text: str) -> str | None:
    """The same post text gives the same hash, whatever its links, @handles, case and spacing. None when the text is
    too short to call a copy."""
    plain = _SPACE.sub(" ", _HANDLE.sub(" ", _URL.sub(" ", text or ""))).strip().lower()
    if len(plain) < _MIN_HASH_CHARS:
        return None
    return hashlib.sha256(plain.encode("utf-8")).hexdigest()


def match_company(conn: sqlite3.Connection, website: str | None) -> int | None:
    """The live company whose domain evidence matches the website's registrable domain. Read only."""
    if not website:
        return None
    host = urllib.parse.urlsplit(website if "//" in website else f"https://{website}").hostname
    domain = registrable_domain(host)
    if domain is None:
        return None
    row = conn.execute(
        "SELECT e.company_id FROM evidence e JOIN company c ON c.company_id = e.company_id "
        "WHERE e.fact = 'domain' AND e.value = ? AND c.merged_into IS NULL ORDER BY e.company_id LIMIT 1",
        (domain,)).fetchone()
    return row[0] if row else None


def insert_lead(conn: sqlite3.Connection, lead: LeadIn, *, verdict: str, why: str, warning: str, now: str) -> int | None:
    """Store a new post and return its id; None when this source already has it. A word-for-word copy of an earlier
    post by another author gets `copy_of` and a warning that names the first author."""
    if conn.execute("SELECT 1 FROM lead_post WHERE source = ? AND source_key = ?",
                    (lead.source, lead.source_key)).fetchone():
        return None
    digest = text_hash(lead.text)
    copy_of = None
    if digest is not None:
        first = conn.execute(
            "SELECT id, author_handle FROM lead_post WHERE text_hash = ? AND coalesce(author_handle, '') <> ? "
            "ORDER BY coalesce(posted_at, first_seen_at), id LIMIT 1", (digest, lead.author_handle or "")).fetchone()
        if first is not None:
            copy_of = first[0]
            who = f"@{first[1]}'s" if first[1] else "another"
            warning = " ".join(part for part in (warning, f"Copy of {who} post.") if part)
    cur = conn.execute(
        "INSERT INTO lead_post(source, source_key, url, post_url, title, text, author_handle, author_name, "
        "author_role, company_name, company_website, location, role_category, posted_at, expires_at, first_seen_at, "
        "verdict, why, warning, text_hash, copy_of, company_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (lead.source, lead.source_key, lead.url, lead.post_url, lead.title, lead.text, lead.author_handle,
         lead.author_name, lead.author_role, lead.company_name, lead.company_website, lead.location,
         lead.role_category, lead.posted_at, lead.expires_at, now, verdict, why, warning, digest, copy_of,
         match_company(conn, lead.company_website)))
    return cur.lastrowid


def set_status(conn: sqlite3.Connection, lead_id: int, status: str, now: str) -> bool:
    """His mark on a post; `new` clears it. False when there is no such post."""
    if status not in STATUSES:
        raise ValueError(f"unknown status {status!r}")
    cur = conn.execute("UPDATE lead_post SET status = ?, status_at = ? WHERE id = ?",
                       (status, None if status == "new" else now, lead_id))
    return cur.rowcount == 1


def record_poll(conn: sqlite3.Connection, source: str, *, at: str, ok: bool, line: str) -> None:
    """Replace the source's last-poll row."""
    conn.execute("INSERT INTO lead_poll(source, at, ok, line) VALUES (?, ?, ?, ?) "
                 "ON CONFLICT(source) DO UPDATE SET at = excluded.at, ok = excluded.ok, line = excluded.line",
                 (source, at, int(ok), line))
